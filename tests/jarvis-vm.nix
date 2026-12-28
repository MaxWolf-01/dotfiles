# Builds the disk image of Jarvis's machine from his real config
# (nix/nixos/jarvis/), and runs it on a stand-in for pc that has pc's real VM
# module (nix/nixos/pc/jarvis-vm.nix) and unlock. It checks what max relies on:
# before `hosts unlock pc` Jarvis is down and nothing of his can be read, after it
# he comes up by himself, a root shell in his VM reaches the internet and neither
# pc nor the home network, and pc's other users get at neither his disk nor KVM
# (max aside where he is in the docker group, which is as good as root).
# Run it by hand when one of those configs, or the jarvis repo's nix/module.nix,
# changes, from the checkout to test:
#
#   nix build --impure -L --no-link -f tests/jarvis-vm.nix --argstr jarvis <a checkout of the jarvis repo>
#
# It needs KVM with nested virtualization, which a worker has on xmg19 and not on
# pc, 6 GB of memory and 25 GB of disk, and takes about 8 minutes. It belongs to
# no test tier: make's tiers run *.test files only. The build fails unless every
# check passes; -L prints them.
#
# The VMs get both checkouts' committed and staged files and the nixpkgs this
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
    # What it reads of his data stays in its memory and goes to its output, so into Docker's log.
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
  jarvisHost = nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    specialArgs = { self = flake; inherit agents; };
    modules = [
      disko.nixosModules.disko
      (import "${jarvisRepo}/nix/module.nix" jarvisSelf)
      ../nix/nixos/jarvis/configuration.nix
      {
        # The laptop's key, which the move makes.
        jarvisSync.key = "ssh-ed25519 none";
        # A smaller image to write, and what the checks below use inside it.
        disko.devices.disk.main.imageSize = lib.mkForce "7G";
        environment.etc."stand-in".source = standIn;
        environment.systemPackages = [ pkgs.netcat-openbsd pkgs.curl ];
      }
    ];
  };

  key = "the-disks-key";
  # What `hosts unlock pc` runs on pc for him, as max, the key on its stdin.
  unlockStep = lib.last (lib.findFirst (m: m.name == "pc") null flake.homeConfigurations.zephyrus.config.machines).unlock;

  # The internet's address and its name, and what stands for the addresses behind the wall.
  site = "198.41.0.4";
  siteName = "site.example";
  homeDevice = "192.168.0.9";
  homeDevice6 = "2001:db8::9";
  pc6 = "2001:db8::5";
  pcAddresses = { home = "192.168.0.133"; tailnet = "100.122.146.47"; containers = "10.88.0.1"; };

  # Answers each datagram with the port it came from, as a STUN server would.
  answerPort = pkgs.writers.writePython3 "answer-port" { doCheck = false; } ''
    import socket, sys
    port = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    port.bind(("0.0.0.0", int(sys.argv[1])))
    while True:
        _, sender = port.recvfrom(100)
        port.sendto(str(sender[1]).encode(), sender)
  '';

  # Runs a command as root in Jarvis's VM, over its console: prints its output, exits with its status.
  inJarvis = pkgs.writers.writePython3Bin "in-jarvis" { doCheck = false; } ''
    import base64, re, socket, sys
    script = base64.b64encode(sys.argv[1].encode()).decode()
    console = socket.socket(socket.AF_UNIX)
    console.settimeout(float(sys.argv[2]) if len(sys.argv) > 2 else 60)
    console.connect("/run/jarvis-vm/console")
    # What the shell echoes of this line cannot be taken for its answer: there "@@" is followed by a quote.
    console.sendall(f'\x15\nbash <(echo {script} | base64 -d) >/run/said 2>&1 </dev/null; echo "@@"$?" $(base64 -w0 /run/said)@@"\n'.encode())
    heard = b""
    while not (answer := re.search(rb"@@(\d+) ([A-Za-z0-9+/=]*)@@", heard)):
        try:
            got = console.recv(65536)
        except TimeoutError:
            sys.exit(f"no answer on the console, which said: {heard.decode(errors='replace')}")
        heard += got
    sys.stdout.buffer.write(base64.b64decode(answer[2]))
    sys.exit(int(answer[1]))
  '';
in
(pkgs.testers.runNixOSTest {
  name = "jarvis-vm";
  node.pkgsReadOnly = false;

  nodes.pc = {
    imports = [ ../nix/nixos/pc/jarvis-vm.nix ../nix/nixos/pc/host-unlock.nix ];
    users.users.max = { isNormalUser = true; extraGroups = [ "wheel" ]; };
    users.users.agent.isNormalUser = true;
    systemd.tmpfiles.rules = [ "d /tank 0755 root root -" "f /tank/film 0644 root root -" "d /home/open 0755 root root -" "f /home/open/letter 0644 root root -" ];
    boot.kernelModules = [ "kvm-amd" "kvm-intel" ];
    # pc's module speaks of its own CPU's; this is the same for a host with the other kind.
    boot.extraModprobeConfig = "options kvm_intel nested=0";
    # A test VM is given none unless this outranks its own setting.
    swapDevices = lib.mkOverride 5 [{ device = "/var/swapfile"; size = 3072; }];
    environment.systemPackages = [ inJarvis pkgs.python3 pkgs.netcat-openbsd ];
    networking = {
      firewall.enable = false;
      interfaces.eth1.ipv4.addresses = lib.mkForce [
        # First, so that what pc sends out comes from it.
        { address = "198.41.0.5"; prefixLength = 24; }
        { address = pcAddresses.home; prefixLength = 24; }
      ];
      defaultGateway = { address = site; interface = "eth1"; };
      interfaces.eth1.ipv6.addresses = [{ address = pc6; prefixLength = 64; }];
      defaultGateway6 = { address = homeDevice6; interface = "eth1"; };
      interfaces.tailscale0 = { virtual = true; virtualType = "tun"; ipv4.addresses = [{ address = pcAddresses.tailnet; prefixLength = 32; }]; };
      interfaces.podman0 = { virtual = true; virtualType = "tap"; ipv4.addresses = [{ address = pcAddresses.containers; prefixLength = 16; }]; };
    };
    # pc's own services: one on every address, and its tailscaled's port.
    systemd.services.listening = {
      wantedBy = [ "multi-user.target" ];
      script = "exec ${pkgs.socat}/bin/socat TCP6-LISTEN:8377,fork,reuseaddr SYSTEM:'echo pc'";
    };
    systemd.services.pc-tailscaled = {
      wantedBy = [ "multi-user.target" ];
      serviceConfig.ExecStart = "${answerPort} 41641";
    };
    virtualisation = { memorySize = 4096; diskSize = 24576; cores = 4; qemu.options = [ "-cpu host" ]; };
  };

  # One machine with an address on the internet and one in the home, and the resolver his VM is given.
  nodes.site = {
    networking.firewall.enable = false;
    networking.interfaces.eth1.ipv4.addresses = lib.mkForce [
      { address = site; prefixLength = 24; }
      { address = homeDevice; prefixLength = 24; }
      { address = "9.9.9.10"; prefixLength = 32; }
    ];
    networking.interfaces.eth1.ipv6.addresses = [{ address = homeDevice6; prefixLength = 64; }];
    services.dnsmasq = { enable = true; settings = { no-resolv = true; address = "/${siteName}/${site}"; }; };
    systemd.services.listening = {
      wantedBy = [ "multi-user.target" ];
      script = "exec ${pkgs.socat}/bin/socat TCP6-LISTEN:80,fork,reuseaddr SYSTEM:'echo site'";
    };
    systemd.services.stun = {
      wantedBy = [ "multi-user.target" ];
      serviceConfig.ExecStart = "${answerPort} 3478";
    };
  };

  testScript = ''
    import shlex

    markers = {name: f"private-{name}-7f3a" for name in ("memory", "letter", "auth", "env", "journal", "screen")}
    # pc's own processes, which may be swapped out, only ever see the markers backwards.
    hidden = {name: text[::-1] for name, text in markers.items()}
    image = "/var/lib/jarvis-vm/disk.img"
    up = "set -o pipefail; docker exec jarvis-jarvis-1 cat /workspace/memory | rev"

    def as_user(user, command):
        return f"su - {user} -c {shlex.quote(command)}"

    def in_jarvis(command, seconds=60):
        """Run a command as root in his VM, and give what it printed."""
        return pc.succeed(f"in-jarvis {shlex.quote(command)} {seconds}", timeout=seconds + 30)

    def refused_in_jarvis(command):
        status, said = pc.execute(f"in-jarvis {shlex.quote(command)}")
        assert status not in (0,) and "no answer on the console" not in said, (command, status, said)

    unlock = as_user("max", "printf %s ${key} | ${lib.concatStringsSep " " unlockStep.run}")

    def wait_for_jarvis():
        """His VM has booted. What is typed before its shell is there is lost, so that is asked in short tries."""
        pc.wait_until_succeeds("in-jarvis true 3", timeout=300)
        in_jarvis("systemctl is-system-running --wait; systemctl is-active multi-user.target", 120)

    def on_pcs_disk(*texts):
        """Which of the texts pc's disk holds, its swap included, read from outside it."""
        pc.succeed("sync")
        found, tail = set(), b""
        with open(f"{pc.state_dir}/pc.qcow2", "rb") as disk:
            while chunk := disk.read(1 << 24):
                for text in texts:
                    if text.encode() in tail + chunk:
                        found.add(text)
                tail = chunk[-64:]
        return found

    start_all()
    pc.wait_for_unit("multi-user.target")
    site.wait_for_unit("multi-user.target")

    with subtest("without a disk, the unlock says what is missing"):
        status, said = pc.execute(unlock + " 2>&1")
        assert status != 0 and "jarvis-vm create" in said, said

    with subtest("his disk is made from the image, and is left alone by a second try"):
        pc.succeed("printf %s ${key} | jarvis-vm create ${jarvisHost.config.system.build.diskoImages}/main.raw", timeout=900)
        before = pc.succeed(f"stat -c '%i %Y' {image}")
        pc.fail("printf %s other | jarvis-vm create ${jarvisHost.config.system.build.diskoImages}/main.raw")
        assert pc.succeed(f"stat -c '%i %Y' {image}") == before

    with subtest("fresh, he is down, and his files can be put in place"):
        pc.succeed(unlock)
        wait_for_jarvis()
        in_jarvis("systemctl is-active sshd tailscaled")
        for unit in ("docker.service", "docker.socket", "jarvis.service", "docker-prune.timer", "docker-builder-prune.timer", "jarvis-backup.timer"):
            refused_in_jarvis(f"systemctl is-active {unit}")
        workspace = "/var/lib/docker/volumes/jarvis_jarvis-workspace/_data"
        in_jarvis(
            f"set -e; put() {{ echo $1 | rev; }}; (echo -n SECRET=; put {hidden['env']}) > /var/lib/jarvis/.env; "
            f"put {hidden['auth']} > /var/lib/jarvis/auth.json; put {hidden['letter']} > /opt/jarvis-data/documents/letter; "
            f"mkdir -p {workspace}; put {hidden['memory']} > {workspace}/memory; put {hidden['journal']} | systemd-cat -t marker")

    with subtest("he runs on what was put there"):
        in_jarvis("set -e; systemctl start docker; docker load < /etc/stand-in; systemctl start jarvis.target; systemctl start jarvis", 180)
        assert hidden["memory"] in in_jarvis(up)
        assert hidden["env"] in in_jarvis("docker logs jarvis-jarvis-1 | rev")

    with subtest("his disk grew to its size, and gives back what he deletes"):
        assert int(in_jarvis("df --output=size -BG / | tail -1").strip().rstrip("G")) > 50
        def taken():
            return int(pc.succeed(f"du -BM {image}").split("M")[0])
        in_jarvis("head -c 1500M /dev/urandom > /root/big; sync", 300)
        full = taken()
        in_jarvis("rm /root/big; sync; fstrim /", 300)
        assert taken() < full - 1000, (taken(), full)

    with subtest("his VM reaches the internet, by name"):
        assert in_jarvis("nc -w 5 ${siteName} 80").strip() == "site"

    with subtest("its tailscaled can send from its own port, beside pc's"):
        port = in_jarvis("ss -Hlunp4 | grep tailscaled | grep -o '0.0.0.0:[0-9]*' | sort -u | cut -d: -f2").strip()
        sent = in_jarvis(f"systemctl stop tailscaled; echo hello | nc -u -w 2 -p {port} ${site} 3478; systemctl start tailscaled")
        assert sent == port, (sent, port)

    with subtest("a root shell in it reaches neither pc nor the home network"):
        # Each one listens, for anyone who may.
        assert pc.succeed("echo hello | nc -u -w 1 -p 5555 ${pcAddresses.tailnet} 41641") == "5555"
        for address in ("127.0.0.1", ${lib.concatMapStringsSep ", " builtins.toJSON (lib.attrValues pcAddresses)}):
            assert pc.succeed(f"nc -w 5 {address} 8377").strip() == "pc", address
        assert pc.succeed("nc -w 5 ${homeDevice} 80").strip() == "site"
        for address in ("10.0.2.2", ${lib.concatMapStringsSep ", " builtins.toJSON (lib.attrValues pcAddresses)}):
            refused_in_jarvis(f"nc -z -w 3 {address} 8377")
            assert in_jarvis(f"echo hello | nc -u -w 1 {address} 41641 || true") == "", address
        refused_in_jarvis("nc -z -w 3 ${homeDevice} 80")
        refused_in_jarvis("ping -c 1 -W 3 ${homeDevice}")
        for address, port in (("${pc6}", 8377), ("${homeDevice6}", 80)):
            pc.succeed(f"nc -z -w 5 {address} {port}")
            in_jarvis("ip -6 address replace 2001:db8::15/64 dev $(ip -o route get ${site} | grep -o 'dev [^ ]*' | cut -d' ' -f2) nodad")
            refused_in_jarvis(f"nc -z -w 3 {address} {port}")
        # Nor by a route of its own making.
        in_jarvis("ip route add 192.168.0.0/24 dev $(ip -o route get ${site} | grep -o 'dev [^ ]*' | cut -d' ' -f2)")
        refused_in_jarvis("nc -z -w 3 ${homeDevice} 80")
        in_jarvis("nc -z -w 5 ${site} 80")

    with subtest("nothing can reach into it from outside"):
        assert pc.succeed("ss -Hltnup | grep passt || true") == ""

    with subtest("a switch on pc that restarts passt alone leaves him running, and on the internet"):
        # What switch-to-configuration does with a unit that changed.
        pc.succeed("systemctl stop jarvis-vm-net.service", "systemctl start jarvis-vm-net.service", "systemctl is-active jarvis-vm.service")
        pc.wait_until_succeeds("in-jarvis 'nc -z -w 5 ${site} 80'", timeout=60)

    with subtest("pc's other users get at neither his disk nor KVM, nor his console"):
        for path in (image, "/dev/mapper/jarvis", "/dev/kvm"):
            pc.succeed(f"test -e {path}")
            for user in ("max", "agent"):
                pc.fail(as_user(user, f"head -c 1 {path}"))
                pc.fail(as_user(user, f"exec 3<> {path}"))
        for user in ("max", "agent"):
            pc.fail(as_user(user, "nc -U /run/jarvis-vm/console < /dev/null"))
        # Without a password or a touch, max's sudo runs the unlock and nothing else of it.
        for command in ("console", "create /etc/hostname"):
            said = pc.fail(as_user("max", f"sudo -n /run/current-system/sw/bin/jarvis-vm {command} < /dev/null 2>&1"))
            assert "password is required" in said, said
        # udevd sets the modes of its static nodes each time it starts.
        pc.succeed("systemctl restart systemd-udevd")
        assert pc.succeed("stat -c '%U %a' /dev/kvm").strip() == "jarvis-vm 600"

    with subtest("the VM is offered no virtualization of its own"):
        assert in_jarvis("grep -cwE 'svm|vmx' /proc/cpuinfo || true").strip() == "0"
        # pc's own setting, which does nothing on a host with the other kind of CPU.
        pc.succeed("modprobe --showconfig | grep -x 'options kvm_amd nested=0'")

    with subtest("its processes run as their own user, and see neither the homes nor tank"):
        pids = pc.succeed("cat /sys/fs/cgroup/system.slice/jarvis-vm.service/cgroup.procs /sys/fs/cgroup/system.slice/jarvis-vm-net.service/cgroup.procs").split()
        assert len(pids) == 2, pids
        for pid in pids:
            assert pc.succeed(f"stat -c %U /proc/{pid}").strip() == "jarvis-vm"
        # Files anyone on pc may read, looked for from where QEMU stands.
        for path in ("/tank/film", "/home/open/letter"):
            pc.succeed(as_user("agent", f"cat {path}"))
            pc.fail(f"nsenter --target {pids[0]} --mount setpriv --reuid=jarvis-vm --clear-groups cat {path}")
        pc.succeed(f"nsenter --target {pids[0]} --mount setpriv --reuid=jarvis-vm --clear-groups cat /etc/hostname")

    with subtest("under memory pressure and in a crash, nothing in the VM's memory reaches pc's disk"):
        in_jarvis(f"screen=$(echo {hidden['screen']} | rev); for i in $(seq 400000); do echo $screen; done > /dev/shm/screen")
        pc.succeed(
            "${pkgs.writers.writePython3 "squeeze" { doCheck = false; } ''
              import re
              held = []
              swapped = lambda: int(re.search(r"VmSwap:\s+(\d+)", open("/proc/self/status").read())[1])
              while swapped() < 700_000:
                  held.append(bytearray(b"x" * (32 << 20)))
            ''}", timeout=300)
        assert pc.succeed("cat /sys/fs/cgroup/system.slice/jarvis-vm.service/memory.swap.current").strip() == "0"
        pc.succeed("systemctl kill --signal=SEGV jarvis-vm.service")
        # A VM that crashed comes back by itself.
        wait_for_jarvis()
        pc.wait_until_succeeds(f"in-jarvis {shlex.quote(up)}", timeout=180)
        assert pc.succeed("ls /var/lib/systemd/coredump") == ""

    def locked_and_down():
        pc.fail("systemctl is-active jarvis-vm.service")
        pc.fail("test -e /dev/mapper/jarvis")

    with subtest("pc restarts: he is down until the unlock, and his data is unreadable"):
        pc.succeed("echo readable-control-7f3a > /root/control")
        stopped = pc.succeed("systemctl stop jarvis-vm.service; systemctl show -P Result jarvis-vm.service").strip()
        assert stopped == "success", stopped
        pc.shutdown()
        pc.start()
        pc.wait_for_unit("multi-user.target")
        locked_and_down()
        # Started by hand, it finds no disk.
        pc.execute("systemctl start jarvis-vm.service")
        pc.wait_until_fails("systemctl is-active jarvis-vm.service")
        pc.fail(as_user("max", "printf %s wrong | ${lib.concatStringsSep " " unlockStep.run}"))
        locked_and_down()
        held = on_pcs_disk("readable-control-7f3a", *markers.values())
        assert held == {"readable-control-7f3a"}, held

    with subtest("after the unlock he comes up by himself, with what he had"):
        pc.succeed(unlock)
        wait_for_jarvis()
        pc.wait_until_succeeds(f"in-jarvis {shlex.quote(up)}", timeout=180)
        assert hidden["memory"] in in_jarvis(up)
        assert hidden["journal"] in in_jarvis("journalctl --no-pager -o cat -t marker | rev")
        in_jarvis("systemctl is-active jarvis-backup.timer docker-prune.timer docker-builder-prune.timer")

    with subtest("a second unlock changes nothing"):
        started = pc.succeed("systemctl show -P MainPID jarvis-vm.service")
        pc.succeed(unlock)
        assert pc.succeed("systemctl show -P MainPID jarvis-vm.service") == started

    with subtest("a reboot of his own needs no unlock"):
        boot = in_jarvis("cat /proc/sys/kernel/random/boot_id")
        pc.execute("in-jarvis 'systemctl reboot' 5")
        pc.wait_until_succeeds(f"in-jarvis 'test $(cat /proc/sys/kernel/random/boot_id) != {boot.strip()}'", timeout=300)
        pc.wait_until_succeeds(f"in-jarvis {shlex.quote(up)}", timeout=180)
  '';
}) // { image = jarvisHost.config.system.build.diskoImages; }
