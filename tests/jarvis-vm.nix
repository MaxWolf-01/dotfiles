# Installs jarvis's real config (nix/nixos/jarvis/) onto a blank disk in a
# throwaway VM, boots it, and checks what max relies on: before
# `hosts unlock jarvis` nothing private can be read off the disk and Jarvis is
# down, and after it he comes up by himself. Run it by hand when that config,
# or the jarvis repo's nix/module.nix, changes, from the checkout to test:
#
#   nix build --impure -L --no-link -f tests/jarvis-vm.nix --argstr jarvis <a checkout of the jarvis repo>
#
# It needs KVM (/dev/kvm writable) and takes about 3 minutes. It belongs to no
# test tier: make's tiers run *.test files only. The build fails unless every
# check passes; -L prints them.
#
# The VM gets both checkouts' committed and staged files and the nixpkgs this
# flake.lock pins. Jarvis's own container is a stand-in, since building his
# image takes the network; the volumes, files and settings around it are the
# ones docker-compose.yml gives him.
{ jarvis }:
let
  flake = builtins.getFlake "git+file://${toString ./..}";
  jarvisRepo = builtins.fetchGit "file://${jarvis}";
  inherit (flake.inputs) nixpkgs disko agents;
  pkgs = nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;

  standIn = pkgs.dockerTools.buildImage {
    name = "jarvis-stand-in";
    tag = "latest";
    copyToRoot = [ pkgs.busybox ];
    # What it reads of his data goes to its output, so into Docker's log.
    config.Cmd = [ "/bin/sh" "-c" "cat /workspace/memory /workspace/documents/letter /etc/jarvis/auth.json; echo $SECRET; exec sleep infinity" ];
  };
  # The jarvis repo as its module sees it, the containers it cannot build or pull here left out.
  jarvisSelf = {
    outPath = pkgs.runCommand "jarvis-stand-in-repo" { nativeBuildInputs = [ pkgs.yq-go ]; } ''
      cp -r ${jarvisRepo} $out && chmod -R u+w $out
      yq -i 'del(.services.defuddle, .services.smokescreen, .services.jarvis.build)
        | .services.jarvis.image = "jarvis-stand-in:latest" | .services.jarvis.stop_grace_period = "1s"' $out/docker-compose.yml
    '';
    shortRev = "standin";
  };

  key = "the-volumes-key";
  # What `hosts unlock jarvis` runs on him, the key on its stdin.
  receive = lib.escapeShellArgs (lib.concatMap (step: step.run)
    (lib.findFirst (m: m.name == "jarvis") null flake.homeConfigurations.zephyrus.config.machines).unlock);
  host = nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    specialArgs = { self = flake; inherit agents; };
    modules = [
      disko.nixosModules.disko
      (import "${jarvisRepo}/nix/module.nix" jarvisSelf)
      ../nix/nixos/jarvis/configuration.nix
      {
        # The installer's stand-in disk is 4 GB, and the store is the build host's.
        disko.devices.disk.main.content.partitions = {
          root.size = lib.mkForce "1500M";
          swap.size = lib.mkForce "256M";
          data.content.passwordFile = lib.mkForce (toString (pkgs.writeText "key" key));
        };
        disko.tests.extraChecks = checks;
        # The laptop's key, which the cutover makes.
        jarvisSync.key = "ssh-ed25519 none";
        # The internet's interface, by the name QEMU's card gets here.
        networking.useDHCP = lib.mkForce false;
      }
    ];
  };

  checks = ''
    markers = {name: f"private-{name}-7f3a" for name in ("memory", "letter", "auth", "env", "tmp", "journal")}
    unlock = "printf %s ${key} | ${receive}"
    up = "docker exec jarvis-jarvis-1 cat /workspace/memory"

    def on_disk(*texts):
        """Which of the texts the machine's disk holds, read from outside it as Hetzner's rescue system would."""
        found, tail = set(), b""
        with open(f"{disk_dir}/empty0.qcow2", "rb") as disk:
            while chunk := disk.read(1 << 24):
                for text in texts:
                    if text.encode() in tail + chunk:
                        found.add(text)
                tail = chunk[-64:]
        return found

    def reboot():
        machine.succeed("sync")
        machine.shutdown()
        machine.start()
        machine.wait_for_unit("multi-user.target")

    def locked_and_down():
        for unit in ("data.mount", "docker.service", "docker.socket", "jarvis.service", "jarvis-data.target", "jarvis.target"):
            machine.fail(f"systemctl is-active {unit}")
        machine.fail("test -e /dev/mapper/data")
        assert machine.succeed("ls -A /data /var/lib/docker /var/lib/jarvis /opt/jarvis-data /var/log/journal 2>/dev/null | grep -v ':$' | grep . || true") == ""

    disk_dir = driver.machines_qemu[0].state_dir
    machine.wait_for_unit("multi-user.target")

    with subtest("a first boot is up, reachable over ssh, and has Jarvis down"):
        machine.wait_for_unit("sshd.service")
        machine.succeed("systemctl is-active tailscaled.service")
        locked_and_down()

    with subtest("a wrong key opens nothing"):
        machine.fail("printf %s wrong | host-unlock-receive")
        locked_and_down()

    with subtest("--mount-only opens the volume for a restore and leaves Jarvis down"):
        machine.succeed(f"{unlock} --mount-only")
        for path in ("/data", "/var/lib/docker", "/var/lib/jarvis", "/opt/jarvis-data", "/var/log/journal"):
            machine.succeed(f"mountpoint {path}")
        for unit in ("docker.service", "docker.socket", "jarvis.service", "docker-prune.timer", "docker-builder-prune.timer", "jarvis-backup.timer"):
            machine.fail(f"systemctl is-active {unit}")
        workspace = "/var/lib/docker/volumes/jarvis_jarvis-workspace/_data"
        machine.succeed(
            f"echo SECRET={markers['env']} > /var/lib/jarvis/.env",
            f"echo {markers['auth']} > /var/lib/jarvis/auth.json",
            f"echo {markers['letter']} > /opt/jarvis-data/documents/letter",
            f"mkdir -p {workspace} && echo {markers['memory']} > {workspace}/memory",
            f"echo {markers['tmp']} > /tmp/scratch",
            f"systemd-cat echo {markers['journal']}",
        )

    with subtest("Jarvis runs on what was restored"):
        machine.succeed(unlock)
        machine.wait_for_unit("docker.service")
        machine.succeed("docker load < ${standIn}", "systemctl restart jarvis")
        machine.wait_until_succeeds(up, timeout=60)
        assert markers["memory"] in machine.succeed(up)
        machine.wait_until_succeeds(f"docker logs jarvis-jarvis-1 | grep {markers['env']}", timeout=60)

    with subtest("before the unlock, no private file can be read from the disk and Jarvis is down"):
        machine.succeed("echo readable-control-7f3a > /root/control")
        reboot()
        locked_and_down()
        # Asked for by hand, he still does not start.
        machine.fail("systemctl start jarvis.service")
        status, said = machine.execute("timeout 20 docker ps 2>&1")
        assert status not in (0, 124), (status, said)
        locked_and_down()
        machine.succeed("sync")
        assert on_disk("readable-control-7f3a", *markers.values()) == {"readable-control-7f3a"}, on_disk(*markers.values())

    with subtest("swap is encrypted"):
        machine.succeed("swapon --show=NAME --noheadings | grep -q /dev/dm-")

    with subtest("after the unlock he comes up by himself, with what he had"):
        machine.succeed(unlock)
        machine.wait_until_succeeds(up, timeout=120)
        assert markers["memory"] in machine.succeed(up)
        machine.wait_until_succeeds(f"journalctl -b -1 | grep {markers['journal']}", timeout=60)

        machine.succeed("systemctl is-active jarvis-backup.timer docker-prune.timer docker-builder-prune.timer")

    with subtest("a second unlock changes nothing"):
        started = machine.succeed("docker inspect -f '{{.State.StartedAt}}' jarvis-jarvis-1")
        machine.succeed(unlock)
        assert machine.succeed("docker inspect -f '{{.State.StartedAt}}' jarvis-jarvis-1") == started
  '';
in
host.config.system.build.installTest
