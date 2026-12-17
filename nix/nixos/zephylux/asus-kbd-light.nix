# The keyboard's lighting back in static mode after every wake, where it keeps
# blinking otherwise: `asus-kbd-light --help`.
{ pkgs, lib, ... }:

let
  colour = "ffffff";
  asus-kbd-light = import ./bin-script.nix { inherit pkgs lib; } "asus-kbd-light" (with pkgs; [
    coreutils
    gnused
    diffutils
    systemd
  ]);
  sleepTargets = [ "suspend.target" "hibernate.target" "hybrid-sleep.target" "suspend-then-hibernate.target" ];
in
{
  systemd.services.asus-kbd-light = {
    description = "Static ASUS keyboard lighting after wake";
    after = sleepTargets;
    wantedBy = sleepTargets;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${asus-kbd-light}/bin/asus-kbd-light apply ${colour}";
    };
  };
}
