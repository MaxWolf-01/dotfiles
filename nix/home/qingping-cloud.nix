{ config, pkgs, lib, ... }:

# --- Qingping's cloud → qingping-cloud.jsonl, in the lifelog.qingping of lifelog.nix ---
# Until the air monitor reports to pc's broker (../nixos/pc/qingping.nix), it
# uploads to Qingping's cloud, and this reads its readings back hourly, beside
# the broker's frames, where qingping-pull copies both into
# lifelog. pc imports it, since the broker's frames are there. What a run
# records, and what counts as a skip or a fail: `qingping-cloud-collect --help`;
# the App Key and Secret it reads: bin/qingping-cloud-setup. Forty past: ahead of
# qingping-pull's :48.

let
  home = config.home.homeDirectory;
  dotfiles = "${home}/.dotfiles";

  # with-secrets runs sops exec-env for the App Key and Secret, and lists the file
  # with grep; uv runs the collector; jq for bin/run-log.
  collectPath = lib.makeBinPath (with pkgs; [
    bash coreutils gnugrep uv sops jq
  ]);
in
{
  systemd.user.services.qingping-cloud-collect = {
    Unit = {
      Description = "Read the air monitor's readings from Qingping's cloud";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${collectPath}" ];
      ExecStart = "${dotfiles}/bin/with-secrets qingping ${dotfiles}/secrets/scripts/qingping-cloud-collect --record --store ${config.lifelog.qingping}/qingping-cloud.jsonl";
      # An hour's readings are a page or two, a first run's month a few hundred
      # calls; a run this long has hung.
      TimeoutStartSec = "10min";
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  systemd.user.timers.qingping-cloud-collect = {
    Unit.Description = "Air monitor readings from Qingping's cloud (hourly)";
    Timer = {
      OnCalendar = "*:40:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
