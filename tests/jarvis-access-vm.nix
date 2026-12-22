# Boots Jarvis's server and the laptop in two throwaway VMs, and checks who gets
# in over ssh: root by a touch and by nothing else, a deploy only behind that
# touch, and each unattended job without one and only for its job. Run it by hand
# when nix/nixos/jarvis/access.nix or jobs.nix, the laptop's ssh config, bin/ssh-held or
# bin/jarvis-deploy change, from the checkout to test:
#
#   nix build --impure -L --no-link -f tests/jarvis-access-vm.nix
#
# It needs KVM (/dev/kvm writable) and takes about a minute. It belongs to no
# test tier: make's tiers run *.test files only. The build fails unless every
# check passes; -L prints them.
#
# The server has nix/nixos/hetzner-vps.nix's sshd and nix/nixos/jarvis/access.nix
# and jobs.nix, with a directory in place of the encrypted volume (tests/jarvis-vm.nix has
# that). The laptop has its real ssh config, the server's address aside, and
# OpenSSH's software security key for a YubiKey (tests/sudo-touch/rig.nix): it
# signs once /run/touch exists.
let
  flake = builtins.getFlake "git+file://${toString ./..}";
  inherit (flake.inputs) nixpkgs disko;
  pkgs = nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;
  rig = import ./sudo-touch/rig.nix { inherit pkgs; };

  # Keys of the test's own, so that the server's config can name them.
  keys = pkgs.runCommand "jarvis-access-keys" { nativeBuildInputs = [ pkgs.openssh ]; } ''
    mkdir $out
    ssh-keygen -q -t ed25519-sk -w ${rig}/lib/sk-dummy.so -N "" -C yubikey -f $out/yubikey
    for name in laptop sync backup; do ssh-keygen -q -t ed25519 -N "" -C $name -f $out/$name; done
  '';
  public = name: lib.removeSuffix "\n" (builtins.readFile "${keys}/${name}.pub");
  laptopSsh = flake.homeConfigurations.zephyrus.config.home.file.".ssh/config".text;

  # An interface by this name is what the servers' firewall lets ssh in on.
  tailnet = { virtualisation.vlans = [ ]; virtualisation.interfaces.tailscale0 = { vlan = 1; assignIP = true; }; };
in
pkgs.testers.runNixOSTest {
  name = "jarvis-access";
  node.specialArgs = { self = flake; };

  nodes.server = { config, ... }: {
    imports = [ tailnet disko.nixosModules.disko ../nix/nixos/hetzner-vps.nix ../nix/nixos/jarvis/access.nix ../nix/nixos/jarvis/jobs.nix ];
    jarvisJobs = { sync = lib.mkForce [ (public "sync") ]; backup = lib.mkForce [ (public "backup") ]; };
    disko.enableConfig = false;
    boot.loader.grub.enable = lib.mkForce false;
    networking.useDHCP = lib.mkForce false;
    services.tailscale.enable = lib.mkForce false;
    system.switch.enable = true;
    users.users.root.openssh.authorizedKeys.keys = [ (public "yubikey") ];
  };

  nodes.laptop = { nodes, ... }: {
    imports = [ tailnet ];
    users.users.max = { isNormalUser = true; uid = 1000; linger = true; };
    programs.fuse.enable = true;
    environment.systemPackages = with pkgs; [ git jq rsync sshfs nixos-rebuild-ng ];
    virtualisation.additionalPaths = [ nodes.server.system.build.toplevel ];
    nix.settings.substituters = lib.mkForce [ ];
  };

  testScript = { nodes, ... }: let
    address = (builtins.head nodes.server.networking.interfaces.tailscale0.ipv4.addresses).address;
    ssh = pkgs.writeText "ssh-config" (lib.replaceStrings [ "100.124.185.86" ] [ address ]
      (assert lib.hasInfix "100.124.185.86" laptopSsh; laptopSsh));
    # The agent matches its allowlist against the provider's resolved path.
    skProvider = "${rig.skDummy}/lib/sk-dummy.so";
    system = nodes.server.system.build.toplevel;
  in ''
    import shlex

    def on_laptop(command):
        return f"su - max -c {shlex.quote('export XDG_RUNTIME_DIR=/run/user/1000 PATH=$HOME/.dotfiles/bin:$PATH; ' + command)}"

    def touching(yes):
        laptop.succeed("touch /run/touch" if yes else "rm -f /run/touch")

    start_all()
    server.wait_for_unit("sshd.service")
    laptop.wait_for_unit("multi-user.target")
    laptop.wait_for_unit("user@1000.service")
    laptop.succeed(
        "install -d -m 700 -o max -g users /home/max/.ssh",
        "install -m 600 -o max -g users ${ssh} /home/max/.ssh/config",
        "install -m 600 -o max -g users ${keys}/yubikey /home/max/.ssh/id_ed25519_sk_keychain",
        "install -m 600 -o max -g users ${keys}/laptop /home/max/.ssh/id_ed25519",
        "install -m 600 -o max -g users ${keys}/sync /home/max/.ssh/jarvis-sync",
        "install -m 600 -o max -g users ${keys}/backup /home/max/.ssh/jarvis-backup",
        "su - max -c 'ssh-keyscan ${address} > ~/.ssh/known_hosts'",
        "systemd-run --uid=max --setenv=SK_DUMMY_TOUCH=/run/touch --unit=sk-agent "
        "${pkgs.openssh}/bin/ssh-agent -D -P '${skProvider}' -a /run/user/1000/ssh-sk-agent",
    )
    laptop.wait_for_file("/run/user/1000/ssh-sk-agent")
    laptop.succeed(on_laptop("SSH_AUTH_SOCK=/run/user/1000/ssh-sk-agent ssh-add -S ${skProvider} ~/.ssh/id_ed25519_sk_keychain"))
    # max's checkout, with an origin to push to and no nix input that could be fetched.
    laptop.succeed(on_laptop(
        "git config --global user.name max; git config --global user.email max@laptop; git config --global init.defaultBranch master; "
        "git init -q --bare origin.git && mkdir .dotfiles && cp -r --no-preserve=mode ${../bin} .dotfiles/bin && chmod -R +x .dotfiles/bin && "
        "cd .dotfiles && echo '{}' > flake.lock && git init -q && git add -A && git commit -qm base && "
        "git remote add origin ~/origin.git && git push -q -u origin master"
    ))
    why = "it needs max at his YubiKey"

    with subtest("without a touch, root's login is refused and says why"):
        touching(False)
        status, said = laptop.execute(on_laptop("ssh -o BatchMode=yes jarvis true 2>&1"))
        assert status == 255 and why in said and "Permission denied" in said, said

    with subtest("the laptop's everyday key is no way in as root"):
        status, said = laptop.execute(on_laptop("ssh -o BatchMode=yes -o IdentityAgent=none -i ~/.ssh/id_ed25519 -F none root@${address} true 2>&1"))
        assert status == 255 and "Permission denied" in said, said

    def state():
        return (laptop.succeed(on_laptop("cd .dotfiles; git rev-parse HEAD origin/master; git -C ~/origin.git rev-parse master; git status --porcelain")),
                server.succeed("readlink /run/current-system /nix/var/nix/profiles/system || true"))

    with subtest("without a touch, make deploy's command stops before it changes anything, and says why"):
        before = state()
        status, said = laptop.execute(on_laptop("jarvis-deploy 2>&1"))
        assert status == 255 and why in said and "nothing was run" in said, (status, said)
        assert state() == before, (before, state())

    with subtest("with a touch, root gets in"):
        touching(True)
        assert laptop.succeed(on_laptop("ssh jarvis id -un")).strip() == "root"

    with subtest("one touch carries every connection of a deploy, a switch by nixos-rebuild among them"):
        laptop.succeed(on_laptop(
            "ssh-held jarvis bash -ec 'mv /run/user/1000/ssh-sk-agent /run/user/1000/away; "
            "trap \"mv /run/user/1000/away /run/user/1000/ssh-sk-agent\" EXIT; "
            "ssh jarvis true; nixos-rebuild switch --store-path ${system} --target-host jarvis' 2>&1"), timeout=100)
        assert server.succeed("readlink /run/current-system").strip() == "${system}"

    logged_in = "ss -tnH state established 'sport = :22' | grep -q ."
    with subtest("the held login ends with its command, even one killed outright"):
        server.wait_until_fails(logged_in, timeout=20)
        laptop.succeed(on_laptop("(ssh-held jarvis sleep 1000 >/dev/null 2>&1 & echo $! > held)"))
        server.wait_until_succeeds(logged_in, timeout=20)
        laptop.succeed("kill -KILL $(cat /home/max/held)")
        server.wait_until_fails(logged_in, timeout=20)
        laptop.execute("pkill -x sleep")

    # --- the unattended jobs, with nobody there to touch a key
    touching(False)
    workspace = "/var/lib/docker/volumes/jarvis_jarvis-workspace/_data"
    server.succeed(
        "systemctl start --wait jarvis-data-dirs",
        "mkdir -p /opt/jarvis-data && mount --bind /data/documents-mirror /opt/jarvis-data",
        f"install -d -o 1000 -g 1000 {workspace}/vault && echo remembered > {workspace}/vault/note && chmod 600 {workspace}/vault/note",
        f"chown -R 1000:1000 {workspace} && ln -s /workspace/elsewhere {workspace}/link",
    )

    with subtest("jarvis-sync writes the documents, with the options its pushes use"):
        laptop.succeed(on_laptop(
            "mkdir -p d/keep d/skip && echo letter > d/keep/letter && chmod 600 d/keep/letter && echo no > d/skip/x && "
            "rsync -az --delete --mkpath --exclude=skip/ d/ jarvis-sync:/finance/deep/ && "
            "rsync -az --delete --delete-excluded --mkpath --include='/keep/***' --exclude='*' d/ jarvis-sync:/package/ && "
            "rsync -az --mkpath d/keep/letter jarvis-sync:/claude-code/personal/ && "
            "rsync -aI d/keep/letter jarvis-sync:/.last-sync && "
            "rm d/keep/letter && rsync -az --delete --mkpath d/ jarvis-sync:/package/"))
        assert server.succeed("stat -c '%u %g %a' /opt/jarvis-data/documents/finance/deep/keep/letter").strip() == "1000 1000 600"
        server.succeed("test -e /opt/jarvis-data/documents/.last-sync")
        server.fail("test -e /opt/jarvis-data/documents/package/keep/letter")

    with subtest("its key does nothing else: no command, no reading back, no path outside, no tunnel"):
        for attempt in ("ssh jarvis-sync id", "ssh jarvis-sync", "rsync -a jarvis-sync:/finance/ back/",
                        "rsync -a d/ jarvis-sync:/../../../tmp/out/", "sftp jarvis-sync:/etc/passwd back",
                        "ssh -i ~/.ssh/jarvis-sync -o IdentityAgent=none root@${address} id"):
            laptop.fail(on_laptop(attempt + " </dev/null"))
        server.fail("test -e /tmp/out")
        laptop.fail(on_laptop("ssh -o ExitOnForwardFailure=yes -N -R 9999:localhost:22 jarvis-sync </dev/null"))

    with subtest("the backup reads the whole workspace over sshfs, a private file and a symlink's target among it"):
        laptop.succeed(on_laptop("mkdir mnt && sshfs -o ro,no_contain_symlinks jarvis-backup:/workspace mnt"))
        assert laptop.succeed(on_laptop("cat mnt/vault/note; readlink mnt/link; stat -c %u mnt/vault/note")).split() == ["remembered", "/workspace/elsewhere", "1000"]
        laptop.succeed(on_laptop("fusermount -u mnt || fusermount3 -u mnt"))

    with subtest("its key does nothing else: no command, no writing, no other file of the server"):
        status, said = laptop.execute(on_laptop("ssh jarvis-backup 'touch /tmp/ran' </dev/null 2>&1"))
        server.fail("test -e /tmp/ran")
        for request in ("put .ssh/config /workspace/planted", "rm /workspace/vault/note", "chmod 644 /workspace/vault/note",
                        "get /etc/ssh/ssh_host_ed25519_key", "get /opt/jarvis-data/documents/.last-sync", "ls /proc/1/root/etc/ssh"):
            laptop.fail(on_laptop(f"echo '{request}' | sftp -b - jarvis-backup"))
        laptop.succeed(on_laptop("echo 'get /workspace/vault/note back' | sftp -b - jarvis-backup"))
        assert server.succeed(f"cat {workspace}/vault/note; stat -c %a {workspace}/vault/note").split() == ["remembered", "600"]
  '';
}
