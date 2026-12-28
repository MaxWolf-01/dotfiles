# A stand-in for the rsync.net account, sourced by the tests that log in to it: an sshd of this user's own, whose home is
# a scratch directory and whose logins are that directory's .ssh/authorized_keys, reached through the ssh config the
# laptop gets. OpenSSH's software security key stands in for the YubiKeys (tests/sudo-touch/rig.nix): it signs once
# $SK_DUMMY_TOUCH exists, and gives up after 2 s without.
#
# account_start sets:
#   $account   the account's home, for a test to look into and to put things in
#   $HOME      a scratch home, whose .ssh the aliases' keys are looked for in
#   $PATH      with an `ssh` and a `restic` that go through all this
#   $sshd_pid  what to kill to take the account away

account_start() {  # <scratch directory under /tmp>
    local work="$1" repo real_ssh real_restic sshd rig port config
    repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
    sshd=$(command -v sshd || echo /usr/sbin/sshd)
    [ -x "$sshd" ] || skip "no sshd on this host"
    rig=$(nix build --no-link --print-out-paths --impure --expr "
      import $repo/tests/sudo-touch/rig.nix { pkgs = (builtins.getFlake \"git+file://$repo\").inputs.nixpkgs.legacyPackages.\${builtins.currentSystem}; }" \
        2>"$work/nix.err") || { fail "the software security key builds" "$(tail -20 "$work/nix.err")"; finish; }
    config=$(nix eval --raw "git+file://$repo#homeConfigurations.zephyrus.config.home.file.\".ssh/config\".text" \
        2>"$work/nix.err") || { fail "the laptop's ssh config evaluates" "$(tail -20 "$work/nix.err")"; finish; }

    account="$work/account"
    export HOME="$work/home" SK_DUMMY_TOUCH="$work/touched"
    # What ssh asks a program for, a terminal's absence included, is a touch nobody confirms.
    export SSH_ASKPASS_REQUIRE=never
    mkdir -p "$account/.ssh" "$HOME/.ssh" "$work/stub"
    port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')

    ssh-keygen -q -t ed25519 -N "" -f "$work/hostkey"
    cat >"$work/sshd_config" <<EOF
ListenAddress 127.0.0.1:$port
HostKey $work/hostkey
AuthorizedKeysFile .ssh/authorized_keys
StrictModes no
PidFile none
PasswordAuthentication yes
KbdInteractiveAuthentication no
PerSourcePenalties no
SetEnv PATH=$PATH
EOF
    cat >"$work/ssh_config" <<EOF
Match originalhost rsyncnet,rsyncnet-*,jarvis-repo
  HostName 127.0.0.1
  Port $port
  User $(id -un)
  UserKnownHostsFile $work/known_hosts
  SecurityKeyProvider $rig/lib/sk-dummy.so
  IdentityAgent none
Match originalhost rsyncnet
  IdentityFile $HOME/.ssh/id_ed25519_sk_rsyncnet_keychain
  IdentityFile $HOME/.ssh/id_ed25519
Match originalhost jarvis-repo
  IdentityFile $HOME/.ssh/jarvis-repo
Match originalhost rsyncnet-*
  IdentityFile $HOME/.ssh/%n
  IdentityFile $HOME/.ssh/id_ed25519
$config
EOF
    real_ssh=$(command -v ssh)
    printf '#!/usr/bin/env bash\nexec "%s" -F "%s" "$@"\n' "$real_ssh" "$work/ssh_config" >"$work/stub/ssh"
    # nixpkgs' restic is a wrapper that puts an openssh of its own ahead of PATH; what it wraps sits beside it.
    real_restic=$(readlink -f "$(command -v restic)")
    [ ! -x "$(dirname "$real_restic")/.restic-wrapped" ] || real_restic="$(dirname "$real_restic")/.restic-wrapped"
    printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$real_restic" >"$work/stub/restic"
    chmod +x "$work/stub/ssh" "$work/stub/restic"
    export PATH="$work/stub:$PATH"

    # sshd starts a login in the home and the shell the passwd entry names, so sshd alone gets an /etc/passwd whose entry
    # names the account and a shell every host has. NixOS answers for that file through nscd, which is out of its sight.
    printf '%s:x:%s:%s::%s:/bin/sh\n' "$(id -un)" "$(id -u)" "$(id -g)" "$account" >"$work/passwd"
    local -a no_nscd=()
    [ ! -d /run/nscd ] || no_nscd=(--tmpfs /run/nscd)
    # Its first line on stderr says it listens.
    exec {sshd_log}< <(exec bwrap --die-with-parent --dev-bind / / --ro-bind "$work/passwd" /etc/passwd "${no_nscd[@]}" \
        "$sshd" -D -e -f "$work/sshd_config" 2>&1)
    sshd_pid=$!
    local line
    read -r -t 20 -u "$sshd_log" line && [[ $line == *"listening on"* ]] ||
        { fail "the scratch sshd starts" "$line"; finish; }
    cat <&"$sshd_log" >"$work/sshd.log" &
}

# A software security key where the alias `rsyncnet` looks for a YubiKey's.
make_security_key() {  # <file>
    local provider
    provider=$(sed -n 's/^ *SecurityKeyProvider //p' "$(dirname "$HOME")/ssh_config")
    ssh-keygen -q -t ed25519-sk -w "$provider" -N "" -C "" -f "$1" </dev/null
}
