# Records with bin/rec in a throwaway NixOS VM that suspends to RAM in the
# middle, past rec's own inhibitor. Run it by hand when the recorder in bin/rec
# changes, from the checkout to test:
#
#   nix build --impure -L --no-link -f tests/rec/suspend-vm.nix
#
# It needs KVM (/dev/kvm writable) and takes about a minute. It belongs to no
# test tier: make's tiers run *.test files only. The build fails unless every
# check of suspended.py passes; -L prints them.
#
# systemd, its inhibitor and the sleep are real; the microphone, pw-dump and
# notify are fake-bin's. The VM gets the checkout's working tree, uncommitted
# edits included, and the nixpkgs its flake.lock pins.
let
  checkout = ./../..;
  flake = builtins.getFlake "git+file://${toString checkout}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;
  src = lib.fileset.toSource {
    root = checkout;
    fileset = lib.fileset.unions [
      ../../bin/rec
      ../check.py
      ./fake-bin/canberra-gtk-play
      ./fake-bin/notify
      ./fake-bin/pw-dump
      ./fake-bin/pw-record
      ./stage.py
      ./suspended.py
    ];
  };
in
pkgs.testers.runNixOSTest {
  name = "rec-suspend";
  nodes.machine = { pkgs, ... }: {
    # virtiofs, which a test VM mounts its store and its shares over, refuses to suspend.
    virtualisation.useNixStoreImage = true;
    virtualisation.sharedDirectories = pkgs.lib.mkForce { };
    # On the clock source a test VM picks, acpi_pm, no timer fires after the wake.
    boot.kernelParams = pkgs.lib.mkAfter [ "clocksource=kvm-clock" ];
    users.users.max = { isNormalUser = true; uid = 1000; };
    # The inhibitor needs a session at the machine.
    services.getty.autologinUser = "max";
    security.polkit.enable = true;
    # What max's password does for `systemctl suspend -i` on the laptop.
    security.polkit.extraConfig = ''
      polkit.addRule(function(action) {
        if (action.id == "org.freedesktop.login1.suspend-ignore-inhibit") return polkit.Result.YES;
      });
    '';
    environment.systemPackages = [ pkgs.ffmpeg pkgs.uv (pkgs.python3.withPackages (p: [ p.tyro ])) ];
  };
  testScript = ''
    import time

    def as_max(command):
        status, out = machine.execute(f"su max -c 'XDG_RUNTIME_DIR=/run/user/1000 python3 ${src}/tests/rec/suspended.py {command}' 2>&1")
        print(out)
        assert status == 0, f"suspended.py {command} failed"

    machine.wait_for_unit("user@1000.service")
    machine.wait_until_succeeds("loginctl list-sessions | grep -q tty1")
    as_max("record")
    machine.succeed("systemd-inhibit --list | grep -q 'rec stop ends it'")
    machine.succeed("systemctl suspend -i")
    machine.wait_for_console_text("Suspending console")
    time.sleep(12)
    machine.send_monitor_command("system_wakeup")
    machine.wait_until_succeeds("journalctl -b -k | grep -q 'PM: suspend exit'")
    as_max("check")
  '';
}
