# The CPU power caps bin/asus-power-cap writes, held at boot, after a wake, and
# on every charger and platform-profile change, each of which drops them.
# What the two caps do and what to pick: `asus-power-cap --help`.
{ pkgs, lib, ... }:

let
  spl = 35;
  sppt = 105;
  asus-power-cap = import ./bin-script.nix { inherit pkgs lib; } "asus-power-cap" (with pkgs; [
    coreutils
    gnugrep
    gnused
    systemd
  ]);
  sleepTargets = [ "suspend.target" "hibernate.target" "hybrid-sleep.target" "suspend-then-hibernate.target" ];
in
{
  systemd.services.asus-power-cap = {
    description = "Cap ASUS EC CPU power limits (spl=${toString spl}W sppt=${toString sppt}W)";
    after = [ "multi-user.target" ] ++ sleepTargets;
    wantedBy = [ "multi-user.target" ] ++ sleepTargets;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${asus-power-cap}/bin/asus-power-cap apply ${toString spl} ${toString sppt}";
    };
  };

  # Mains only: the battery raises a change event on every capacity tick.
  services.udev.packages = [
    (pkgs.writeTextDir "lib/udev/rules.d/99-asus-power-cap.rules" ''
      ACTION=="change", SUBSYSTEM=="power_supply", ENV{POWER_SUPPLY_TYPE}=="Mains", TAG+="systemd", ENV{SYSTEMD_WANTS}="asus-power-cap.service"
      ACTION=="change", SUBSYSTEM=="platform-profile", TAG+="systemd", ENV{SYSTEMD_WANTS}="asus-power-cap.service"
    '')
  ];
}
