# The charge cap bin/asus-battery-cap writes, which the EC resets to 100 on
# every boot. Why 80: `asus-battery-cap --help`.
{ pkgs, lib, ... }:

let
  percent = 80;
  asus-battery-cap = import ./bin-script.nix { inherit pkgs lib; } "asus-battery-cap" (with pkgs; [
    coreutils
    gnugrep
    gawk
    systemd
  ]);
  sleepTargets = [ "suspend.target" "hibernate.target" "hybrid-sleep.target" "suspend-then-hibernate.target" ];
in
{
  systemd.services.asus-battery-cap = {
    description = "Cap ASUS battery charge threshold (${toString percent}%)";
    after = [ "multi-user.target" ] ++ sleepTargets;
    wantedBy = [ "multi-user.target" ] ++ sleepTargets;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${asus-battery-cap}/bin/asus-battery-cap apply ${toString percent}";
    };
  };
}
