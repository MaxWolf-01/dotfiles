# Boots a host with pc's sudo and the laptop in two throwaway VMs, and checks when
# a `job` on the laptop waits for max while its `ssh -t` works and asks sudo there:
# from the ask to the password or the touch, and at no other time. With several
# logins open at once, the job that waits is the one whose login sudo asked.
# Run it by hand when nix/nixos/sudo-touch*, nix/home/sudo-touch.nix,
# nix/home/ssh-sk-askpass.sh or mx's `job` change, from the checkout to test, with an agents checkout that
# has the `job`:
#
#   nix build --impure -L --no-link -f tests/sudo-touch-vm.nix --argstr agents ~/repos/github/MaxWolf-01/agents
#
# It needs KVM (/dev/kvm writable) and takes about a minute. It belongs to no
# test tier: make's tiers run *.test files only. The build fails unless every
# check passes; -L prints them.
#
# The laptop has its real ssh config, the host's address aside, and its real
# YubiKey agent unit. No key is plugged in at first, so ssh-agent's own helper
# finds none; then OpenSSH's software security key (tests/sudo-touch/rig.nix)
# stands in for a YubiKey: it signs once /run/touch exists.
{ agents }:
let
  flake = builtins.getFlake "git+file://${toString ./..}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;
  rig = import ./sudo-touch/rig.nix { inherit pkgs; };
  mx = builtins.path { path = agents + "/mx"; name = "mx"; };
  home = flake.homeConfigurations.zephyrus.config;
  unit = home.systemd.user.services.ssh-sk-agent.Service;
  pcAddress = home.programs.ssh.settings.pc.data.HostName;

  # Keys of the test's own, so that the host's config can name them.
  keys = pkgs.runCommand "sudo-touch-keys" { nativeBuildInputs = [ pkgs.openssh ]; } ''
    mkdir $out
    for name in keychain backup; do ssh-keygen -q -t ed25519-sk -w ${rig}/lib/sk-dummy.so -N "" -C $name -f $out/$name; done
    ssh-keygen -q -t ed25519 -N "" -C laptop -f $out/laptop
  '';
in
pkgs.testers.runNixOSTest {
  name = "sudo-touch";
  # Documentation is no part of what runs here, and Python's fails to build in nixpkgs of 2026-12-26.
  defaults.documentation.enable = false;

  nodes.pc = {
    imports = [ ../nix/nixos/sudo-touch.nix ];
    services.openssh.enable = true;
    programs.zsh.enable = true;
    environment.systemPackages = [ pkgs.tmux ];
    # What a tmux of max's on pc hands on to a new pane.
    environment.etc."tmux.conf".text = lib.concatLines (lib.filter (lib.hasInfix "update-environment")
      (lib.splitString "\n" flake.nixosConfigurations.pc.config.home-manager.users.max.programs.tmux.extraConfig));
    users.users.max = {
      isNormalUser = true;
      uid = 1000;
      shell = pkgs.zsh;
      extraGroups = [ "wheel" ];
      password = "pw";
      openssh.authorizedKeys.keyFiles = [ "${keys}/laptop.pub" ];
    };
    environment.etc."ssh/sudo-touch/max".source = lib.mkForce (pkgs.runCommand "sk-keys" { } "cat ${keys}/keychain.pub ${keys}/backup.pub > $out");
  };

  nodes.laptop = {
    users.users.max = { isNormalUser = true; uid = 1000; linger = true; };
    environment.systemPackages = with pkgs; [ tmux perl procps util-linux gawk jq python3 ];
    systemd.user.services.ssh-sk-agent = {
      wantedBy = [ "default.target" ];
      environment = { SK_DUMMY_TOUCH = "/run/touch"; SSH_SK_HIDRAW = "/run/hidraw"; };
      serviceConfig = {
        inherit (unit) ExecStartPre Environment;
        # The software key is one the agent takes from where it is; it matches its allowlist against the resolved path.
        ExecStart = "${lib.head (lib.toList unit.ExecStart)} -P ${rig.skDummy}/lib/sk-dummy.so";
        ExecStartPost = unit.ExecStartPost;
      };
    };
  };

  testScript = { nodes, ... }: let
    config = pkgs.writeText "ssh-config" (lib.replaceStrings [ pcAddress ] [ nodes.pc.networking.primaryIPAddress ]
      (assert lib.hasInfix pcAddress home.home.file.".ssh/config".text; home.home.file.".ssh/config".text));
  in ''
    import shlex
    import time

    ENV = "export XDG_RUNTIME_DIR=/run/user/1000 SSH_SK_FORWARD=/run/user/1000/ssh-sk-agent SSH_AUTH_SOCK=/run/user/1000/everyday PATH=$HOME/repos/github/MaxWolf-01/agents/mx/bin:$PATH; "

    def on_laptop(command):
        return f"su - max -c {shlex.quote(ENV + command)}"

    def waits(job):
        meta = laptop.succeed(f"cat /home/max/.local/state/jobs/{job}/meta")
        fields = dict(line.partition("=")[::2] for line in meta.splitlines())
        return fields["asks"] if fields["waits"] else ""

    def logged(job, text, times=1):
        laptop.wait_until_succeeds(f"[ $(grep -c {shlex.quote(text)} /home/max/.local/state/jobs/{job}/log) -ge {times} ]", timeout=60)

    def until_waits(job, what):
        for _ in range(100):
            if (seen := waits(job)) == what:
                return
            time.sleep(0.1)
        raise AssertionError(f"{job} waits for {seen!r}, not {what!r}: " + laptop.succeed(f"cat /home/max/.local/state/jobs/{job}/log"))

    def never_waits(job, seconds):
        for _ in range(seconds * 5):
            assert waits(job) == "", waits(job)
            time.sleep(0.2)

    def types(text):
        for key in [*text, "Enter"]:
            laptop.succeed(on_laptop(f"tmux send-keys -t =seat: {key}"))
            time.sleep(0.05)

    def run(job, remote):
        """The job's session is open in a client in the pane of `seat`, where max types."""
        laptop.succeed(on_laptop(f"job run {job} --tty -- ssh -t pc {shlex.quote(remote)}"))
        laptop.succeed(on_laptop(f"tmux switch-client -c $(tmux display-message -p -t =seat: '#{{pane_tty}}') -t =job-{job}"))

    start_all()
    pc.wait_for_unit("sshd.service")
    pc.succeed("install -d -m 700 -o max -g users /home/max/.ssh")
    laptop.succeed(
        "mkdir -p /run/hidraw",
        "install -d -m 700 -o max -g users /home/max/.ssh",
        "install -m 600 -o max -g users ${config} /home/max/.ssh/config",
        "install -m 600 -o max -g users ${keys}/laptop /home/max/.ssh/id_ed25519",
        "install -m 600 -o max -g users ${keys}/keychain /home/max/.ssh/id_ed25519_sk_keychain",
        "install -m 600 -o max -g users ${keys}/backup /home/max/.ssh/id_ed25519_sk_backup",
        "su - max -c 'mkdir -p repos/github/MaxWolf-01/agents && ln -s ${mx} repos/github/MaxWolf-01/agents/mx'",
        "su - max -c 'ssh-keyscan ${nodes.pc.networking.primaryIPAddress} > ~/.ssh/known_hosts'",
    )
    laptop.wait_for_unit("user@1000.service")
    laptop.succeed(on_laptop("systemctl --user restart ssh-sk-agent"))
    # ssh forwards an agent only while the one it logs in with answers.
    laptop.succeed(on_laptop("ssh-agent -a $SSH_AUTH_SOCK"))
    laptop.succeed(on_laptop("tmux new-session -d -s home; tmux new-session -d -s seat -x 120 -y 30 'env -u TMUX tmux attach -t home'"))
    works = "echo compiling; sleep 4; sudo -k; sudo sh -c 'echo switching; sleep 4; echo switched'; sleep 60"

    with subtest("with no key in, a job waits from sudo's ask to each password"):
        run("typed", works)
        logged("typed", "compiling")
        never_waits("typed", 2)
        until_waits("typed", "typed")
        logged("typed", "password for max")
        types("wrong")
        until_waits("typed", "")
        until_waits("typed", "typed")
        logged("typed", "password for max", 2)
        types("pw")
        logged("typed", "switching")
        never_waits("typed", 6)
        logged("typed", "switched")

    with subtest("with a key in, it waits from sudo's ask to the touch"):
        laptop.succeed(on_laptop(
            "export SSH_AUTH_SOCK=$SSH_SK_FORWARD; ssh-add -D; ssh-add -S ${rig.skDummy}/lib/sk-dummy.so ~/.ssh/id_ed25519_sk_keychain"))
        laptop.succeed("mkdir -p /run/hidraw/hidraw0/device", "printf '\\x06\\xd0\\xf1' > /run/hidraw/hidraw0/device/report_descriptor")
        run("touched", works)
        logged("touched", "compiling")
        never_waits("touched", 2)
        until_waits("touched", "touch")
        laptop.succeed("touch /run/touch")
        logged("touched", "switching")
        until_waits("touched", "")
        never_waits("touched", 6)
        logged("touched", "switched")

    def login(job, then="sleep infinity"):
        """A login to pc that stays open, begun once this returns."""
        laptop.succeed(on_laptop(f"job run {job} --tty -- ssh -t pc {shlex.quote('echo open; ' + then)}"))
        logged(job, "open")

    def ends(*jobs, still_open):
        """The logins of these jobs have ended, which leaves pc with the agent sockets of `still_open` others."""
        for job in jobs:
            laptop.succeed(on_laptop(f"job stop {job}"))
        pc.wait_until_succeeds(f"[ $(ls /home/max/.ssh/agent | wc -l) = {still_open} ]", timeout=30)

    def sudo_once(name):
        """A sudo that starts once /tmp/{name} is there and leaves /tmp/{name}.through."""
        return f"until [ -e /tmp/{name} ]; do sleep 0.2; done; sudo -k; sudo touch /tmp/{name}.through"

    def asks_only(name, asked, *others):
        """The sudo asks through the login of the job `asked`, and a touch there lets it through."""
        laptop.succeed("rm -f /run/touch")
        pc.succeed(f"touch /tmp/{name}")
        until_waits(asked, "touch")
        for other in others:
            assert waits(other) == "", f"{other} waits too"
        pc.fail(f"test -e /tmp/{name}.through")
        laptop.succeed("touch /run/touch")
        pc.wait_until_succeeds(f"test -e /tmp/{name}.through", timeout=30)
        until_waits(asked, "")

    ends("typed", "touched", still_open=0)

    with subtest("a sudo asks its own login's agent, though others began and ended since"):
        login("early", f"{sudo_once('own')}; sleep infinity")
        login("late")
        laptop.succeed(on_laptop("ssh pc true"))
        asks_only("own", "early", "late")

    with subtest("a sudo in a tmux asks the agent of the login that started it, while that is open"):
        login("starter", f"tmux new-session -d -s kept {shlex.quote(sudo_once('kept') + '; ' + sudo_once('left') + '; sleep infinity')}; sleep infinity")
        login("latest")
        asks_only("kept", "starter", "early", "late", "latest")

    with subtest("a sudo in a new session of that tmux asks the login that opened the session"):
        login("visitor", f"tmux new-session -d -s visit {shlex.quote(sudo_once('visit') + '; sleep infinity')}; sleep infinity")
        asks_only("visit", "visitor", "starter", "early", "late", "latest")

    with subtest("once the login that started a tmux has ended, a sudo in it asks the newest one still open"):
        ends("starter", "latest", "visitor", still_open=2)
        asks_only("left", "late", "early")

    with subtest("with no login open, sudo goes on to the password at once"):
        ends("early", "late", still_open=0)
        pc.succeed("su - max -c 'tmux new-session -d -s alone \"sudo -k; sudo true\"'")
        pc.wait_until_succeeds("su - max -c 'tmux capture-pane -p -t alone' | grep 'password for max'", timeout=5)
  '';
}
