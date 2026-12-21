# Boots pc's air monitor broker and store (nix/nixos/pc/qingping.nix) in a
# throwaway NixOS VM and sends them frames as a monitor would. Run it by hand
# when that module changes, from the checkout to test:
#
#   nix build --impure -L --no-link -f tests/qingping-vm.nix
#
# It needs KVM (/dev/kvm writable) and takes about 2 minutes. It belongs to no
# test tier: make's tiers run *.test files only. The build fails unless every
# check passes; -L prints them.
#
# The VM gets the checkout's working tree, uncommitted edits included, and the
# nixpkgs its flake.lock pins. The monitor's password here is the VM's own.
let
  checkout = ./..;
  flake = builtins.getFlake "git+file://${toString checkout}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  password = "vm-only-password";
  frames = "/home/max/data/qingping/qingping.jsonl";
  # The protocol page's configuration example, a whole frame: what a monitor sends is the store's to keep, not to read.
  frame = "43473218000402003c000502008403070b0001a4010000580200000c03c502";
in
pkgs.testers.runNixOSTest {
  name = "qingping";
  nodes.pc = { pkgs, ... }: {
    imports = [ ../nix/nixos/pc/qingping.nix ];
    users.users.max = { isNormalUser = true; uid = 1000; };
    environment.systemPackages = [ pkgs.mosquitto ];
    # The hash max's secrets checkout holds on pc, of the VM's own password, and
    # the folder pc's tank/max dataset is mounted on.
    system.activationScripts.qingpingHash = ''
      mkdir -p /home/max/.dotfiles/secrets/qingping /home/max/data
      chown max /home/max/data
      ${pkgs.mosquitto}/bin/mosquitto_passwd -b -c /run/qingping-passwd qingping ${password}
      cut -d: -f2- /run/qingping-passwd > /home/max/.dotfiles/secrets/qingping/mqtt-hash
      rm /run/qingping-passwd
    '';
  };
  nodes.elsewhere = { pkgs, ... }: {
    environment.systemPackages = [ pkgs.mosquitto ];
  };
  testScript = ''
    import json

    pub = "mosquitto_pub -h 127.0.0.1 -u qingping -P ${password} -q 1 -t qingping/582D348510B9/up"

    escaped = "".join("\\x" + "${frame}"[i:i + 2] for i in range(0, len("${frame}"), 2))

    def send():
        pc.succeed(f"printf '{escaped}' | {pub} -s")

    def lines():
        return [json.loads(l) for l in pc.succeed("cat ${frames} 2>/dev/null || true").splitlines()]

    start_all()
    pc.wait_for_unit("qingping-store.service")
    pc.wait_until_succeeds("journalctl -u mosquitto | grep -q 'qingping-store'")

    with subtest("a frame a monitor sends is kept whole, with when pc received it and its topic"):
        send()
        pc.wait_until_succeeds("test -s ${frames}")
        [line] = lines()
        assert line["frame"] == "${frame}", line
        assert line["topic"] == "qingping/582D348510B9/up", line
        assert line["received"] > 1.7e9, line
        assert pc.succeed("stat -c %U ${frames}").strip() == "max"

    with subtest("frames sent while the store is down reach it when it is back"):
        pc.succeed("systemctl stop qingping-store")
        send()
        send()
        pc.succeed("systemctl start qingping-store")
        pc.wait_until_succeeds("test $(wc -l < ${frames}) -eq 3")

    with subtest("and so do those sent across a restart of the broker"):
        pc.succeed("systemctl stop qingping-store")
        send()
        pc.succeed("systemctl restart mosquitto")
        pc.succeed("systemctl start qingping-store")
        pc.wait_until_succeeds("test $(wc -l < ${frames}) -eq 4")

    with subtest("the monitor's login reads nothing it sends, and the wrong password gets nowhere"):
        pc.succeed("systemd-run --unit=monitor-reads ${pkgs.bash}/bin/sh -c \"${pkgs.mosquitto}/bin/mosquitto_sub "
                   "-h 127.0.0.1 -u qingping -P ${password} -t 'qingping/+/up' -C 1 -W 5 > /tmp/read; "
                   "${pkgs.coreutils}/bin/touch /tmp/read-done\"")
        pc.sleep(2)
        send()
        pc.wait_until_succeeds("test -e /tmp/read-done")
        assert pc.succeed("cat /tmp/read") == ""
        pc.fail("echo x | mosquitto_pub -h 127.0.0.1 -u qingping -P wrong -t qingping/582D348510B9/up -s")

    with subtest("the store's password stays as it was made, and out of what ps shows"):
        made = pc.succeed("cat /var/lib/qingping-store-key/password")
        pc.succeed("systemctl restart qingping-store-key mosquitto qingping-store")
        pc.wait_for_unit("qingping-store.service")
        assert pc.succeed("cat /var/lib/qingping-store-key/password") == made
        assert made.strip() not in pc.succeed("ps -eo args")
        assert pc.succeed("stat -c %a /var/lib/qingping-store-key").strip() == "700"

    with subtest("off the flat's network the broker is not there"):
        # The firewall drops what it refuses, so the attempt times out; pc's own address answers pc.
        pc.succeed("mosquitto_pub -h pc -u qingping -P ${password} -t qingping/x/up -m x")
        elsewhere.fail("timeout 10 mosquitto_pub -h pc -u qingping -P ${password} -t qingping/x/up -m x")
  '';
}
