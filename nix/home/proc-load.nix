# proc-load record: every process's CPU and memory, one line a minute, so a busy
# stretch can be traced to its process (and, for Firefox, its tabs) afterwards
# with `proc-load top`. What it records and where: proc-load --help.
#
# The Firefox half is desktop/firefox-tab-map.js, which firefox.nix appends to
# Firefox's autoconfig; it writes only into a directory this service creates.
{ config, pkgs, lib, ... }:
let
  # bin/proc-load is the same program in Python and reads and writes the same files. To go back to it:
  # pkgs.writeShellScriptBin "proc-load" ''exec ${lib.getExe pkgs.uv} run --script --quiet ${config.home.homeDirectory}/.dotfiles/bin/proc-load "$@"'';
  proc-load = pkgs.callPackage ../../blood/proc-load.nix { };
in
{
  # The profile's bin comes before ~/bin on PATH, so this is the `proc-load` a shell finds.
  home.packages = [ proc-load ];

  systemd.user.services.proc-load = {
    Unit = {
      Description = "Record every process's CPU and memory, one line a minute";
      PartOf = [ "graphical-session.target" ];
      After = [ "graphical-session.target" ];
    };
    Service = {
      ExecStart = "${lib.getExe proc-load} record";
      Restart = "on-failure";
      RestartSec = 30;
      Nice = 10;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };
}
