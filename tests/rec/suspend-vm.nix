# Records with bin/rec in a throwaway NixOS VM that suspends to RAM in the
# middle, past rec's own inhibitor. suspend.test builds it, and the build fails
# unless every check of suspended.py passes.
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
      ../../scribe/microphones.py
      ../../scribe/sides.py
      ../check.py
      ./fake-bin/canberra-gtk-play
      ./fake-bin/notify
      ./fake-bin/pw-dump
      ./fake-bin/pw-record
      ./fake-bin/wpctl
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
    # Python's manual, which the system would build along, does not build in the pinned nixpkgs.
    documentation.enable = false;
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
    # Stopped, the recorder leaves in the pipe what the microphone hears until the machine sleeps.
    machine.succeed("pkill -STOP -f 'rec _record$' && systemctl suspend -i")
    while "suspended" not in machine.send_monitor_command("info status"):
        time.sleep(0.1)
    time.sleep(8)
    machine.send_monitor_command("system_wakeup")
    machine.wait_until_succeeds("journalctl -b -k | grep -q 'PM: suspend exit'")
    machine.succeed("pkill -CONT -f 'rec _record$'")
    as_max("check")
  '';
}
