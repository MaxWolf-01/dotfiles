# bin/dgpu keeps the dGPU's device files locked unless a monitor is on one of
# its ports. These are what `dgpu install` puts in place on Ubuntu, and when
# each runs: `dgpu --help`.
{ pkgs, lib, ... }:

let
  dgpu = import ./bin-script.nix { inherit pkgs lib; } "dgpu" (with pkgs; [
    coreutils
    util-linux
    gawk
    diffutils
    systemd
  ]);
  sleepTargets = [ "suspend.target" "hibernate.target" "hybrid-sleep.target" "suspend-then-hibernate.target" ];
  sleepServices = [
    "systemd-suspend.service"
    "systemd-hibernate.service"
    "systemd-hybrid-sleep.service"
    "systemd-suspend-then-hibernate.service"
  ];
in
{
  # A root NVIDIA tool (sudo nvidia-smi, the container toolkit) would otherwise
  # put the driver's 0666 back on /dev/nvidia*, which undoes the lock.
  boot.extraModprobeConfig = ''
    options nvidia NVreg_ModifyDeviceFiles=0
  '';

  systemd.services.dgpu-auto = {
    description = "Lock the dGPU's device files with no monitor on the dGPU, unlock otherwise";
    before = [ "display-manager.service" ];
    after = [ "dgpu-resume.service" ];
    wantedBy = [ "multi-user.target" ];
    # Several udev events start it within seconds of boot; the default burst limit would leave it failed.
    startLimitIntervalSec = 0;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${dgpu}/bin/dgpu auto";
    };
  };

  systemd.services.dgpu-resume = {
    description = "Probe the dGPU's outputs after a wake and lock its device files if none has a monitor";
    after = sleepServices ++ [ "nvidia-resume.service" ];
    wantedBy = sleepTargets;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${dgpu}/bin/dgpu probe";
    };
  };

  # nixpkgs builds systemd-sleep to run the hooks in /etc/systemd/system-sleep.
  environment.etc."systemd/system-sleep/dgpu".source = pkgs.writeShellScript "dgpu-sleep-hook" ''
    [ "$1" = post ] || exit 0
    exec ${dgpu}/bin/dgpu unlock
  '';

  # A package rather than extraRules, so the rule keeps the file name `dgpu status` looks for.
  services.udev.packages = [
    (pkgs.writeTextDir "lib/udev/rules.d/99-dgpu.rules" ''
      ACTION=="add", SUBSYSTEM=="drm", KERNEL=="renderD*", TAG+="systemd", ENV{SYSTEMD_WANTS}="dgpu-auto.service"
      ACTION=="add", DEVPATH=="/bus/pci/drivers/nvidia", TAG+="systemd", ENV{SYSTEMD_WANTS}="dgpu-auto.service"
      ACTION=="change", SUBSYSTEM=="drm", ENV{DEVTYPE}=="drm_minor", KERNEL=="card*", RUN+="${dgpu}/bin/dgpu probe"
    '')
  ];
}
