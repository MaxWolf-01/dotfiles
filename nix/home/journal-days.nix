# Each past day's journal as a file under ~/logs/journal, which the host's backups take: `journal-days --help`.
{ config, pkgs, lib, ... }:
let
  dotfiles = "${config.home.homeDirectory}/.dotfiles";
  # journalctl is the host's own, from the last two: it reads what the same systemd wrote.
  path = "${lib.makeBinPath (with pkgs; [ bash coreutils findutils gawk gnugrep jq openssh zstd ])}:/run/current-system/sw/bin:/usr/bin";

  service = what: args: {
    Unit = {
      Description = "Keep each past day of ${what}'s journal";
      # So that the night's snapshot holds the day that just ended. A host passes over the units it does not have.
      Before = [
        "working-rsyncnet.service" "working-pc.service" "working-xmg19.service"
        "pcstate-rsyncnet.service" "pcstate-pc.service" "pcstate-xmg19.service"
      ];
    };
    Service = {
      Type = "oneshot";
      # The backups wait on it, and a oneshot has no start timeout of its own.
      TimeoutStartSec = "1h";
      Environment = [ "PATH=${path}" "SSH_AUTH_SOCK=%t/ssh-agent" ];
      ExecStart = "${dotfiles}/bin/journal-days --record ${args}";
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  timer = what: calendar: {
    Unit.Description = "Copy of ${what}'s past days (${calendar})";
    Timer = {
      OnCalendar = calendar;
      Persistent = true;
      # The backups' timers fire from midnight on too, and only a job queued before theirs goes first.
      AccuracySec = "1s";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  units = f: g: { journal-days = f; } // lib.listToAttrs (map (host: lib.nameValuePair "journal-days-${host}" (g host)) config.journalDays.from);
in
{
  options.journalDays.from = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = "Machines without a backup of their own, whose journal this host keeps too, by their ssh names.";
  };

  config.systemd.user = {
    services = units (service "this machine" "") (host: service host "--from ${host}");
    # Hourly from another machine: a laptop that wakes has no network yet, and a run with nothing to write is one ssh call.
    timers = units (timer "this machine" "daily") (host: timer host "hourly");
  };
}
