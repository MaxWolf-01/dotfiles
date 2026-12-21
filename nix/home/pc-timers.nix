{ config, pkgs, lib, ... }:

let
  home = config.home.homeDirectory;
  dotfiles = "${home}/.dotfiles";
  secrets = "${dotfiles}/secrets";

  backupPath = lib.makeBinPath (with pkgs; [
    bash coreutils util-linux gnused gnugrep restic openssh sops curl jq age sqlite
  ]);

  # jq: bin/run-log builds its JSON line with it
  syncPath = lib.makeBinPath (with pkgs; [
    bash coreutils util-linux rsync openssh gnugrep jq
  ]);

  # A Python script that logs its runs and mails: uv runs it (PEP 723 shebang),
  # jq builds bin/run-log's line, sops and curl are what bin/alert-send needs.
  uvAlertPath = lib.makeBinPath (with pkgs; [
    bash coreutils jq uv sops curl
  ]);

  # github-traffic: gh reads the traffic with max's gh login; jq builds
  # bin/run-log's line.
  githubTrafficPath = lib.makeBinPath (with pkgs; [ bash coreutils jq uv gh ]);

  # systemd for journalctl: the watchdog asks it when units without a run log
  # last finished cleanly, here and (over ssh) on the laptop; uv runs
  # bin/hosts, which says which host runs each backup.
  watchdogPath = "${backupPath}:${lib.makeBinPath [ pkgs.systemd pkgs.uv ]}";

  # picture-index-ship: util-linux's mountpoint tells a locked phone dataset,
  # uv runs picture-store, rsync and ssh push its copy to the VPS, jq builds
  # bin/run-log's line.
  pictureShipPath = lib.makeBinPath (with pkgs; [
    bash coreutils util-linux uv rsync openssh jq
  ]);

  # The quota spender: uv runs it, bash and sops read each drained account's
  # setup-token through claude-accounts.sh, git reads the drain's trailers, and
  # ssh tells the hypervisor on the laptop.
  spenderPath = lib.makeBinPath (with pkgs; [ bash coreutils uv git sops openssh ]);

  # ssh-agent socket (managed by services.ssh-agent in common.nix)
  sshAuthSock = "/run/user/1000/ssh-agent";

  # Reads a subset of a working repository's data back (backup/restic_check.sh).
  # No timer: the laptop's backup into the repository starts it over ssh once
  # it is done with the repository, so the two never hold its lock at once.
  workingCheck = target: {
    Unit = {
      Description = "Read back a sample of the ${target} working repository's data (restic check)";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      # Bounded for the reason timers.nix gives above its restic services.
      TimeoutStartSec = "2h";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/backup/restic_check.sh ${secrets}/backup/restic/working/${target}.conf";
    };
  };
in
{
  # --- YouTube download: moved to nix/nixos/pc/youtube-download.nix (system-level, sandboxed) ---

  # --- YouTube → rsync.net ---

  systemd.user.services.youtube-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (YouTube archive)";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/youtube/rsyncnet.conf";
    };
  };

  systemd.user.timers.youtube-rsyncnet = {
    Unit.Description = "Daily backup to rsync.net (YouTube archive)";
    Timer = {
      OnCalendar = "*-*-* 00:30:00";
      Persistent = true;
      RandomizedDelaySec = "5m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Phone sync (rsync over Tailscale SSH) ---

  systemd.user.services.phone-sync = {
    Unit = {
      Description = "Sync phone data via rsync over Tailscale";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${syncPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/backup/phone_sync.sh";
    };
  };

  systemd.user.timers.phone-sync = {
    Unit.Description = "Daily phone sync";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "10m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Phone → rsync.net ---

  systemd.user.services.phone-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (phone data)";
      X-SwitchMethod = "keep-old";
      # Ordered after the sync so we never snapshot a half-copied tree. Wants,
      # not Requires: a failed or skipped sync should still leave us backing up
      # whatever already landed on disk.
      After = [ "network-online.target" "ssh-agent.service" "phone-sync.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" "phone-sync.service" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/phone/rsyncnet.conf";
    };
  };

  systemd.user.timers.phone-rsyncnet = {
    Unit.Description = "Daily backup to rsync.net (phone data)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "20m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Phone → xmg19 ---
  # After the sync for the reason phone-rsyncnet gives.

  systemd.user.services.phone-xmg19 = {
    Unit = {
      Description = "Restic backup to xmg19 (phone data)";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" "ssh-agent.service" "phone-sync.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" "phone-sync.service" ];
    };
    Service = {
      Type = "oneshot";
      # Bounded for the reason timers.nix gives above its restic services: xmg19
      # powered off mid-run is that dead sftp socket. A first run uploads all of
      # phone, about 90 GB.
      TimeoutStartSec = "6h";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/phone/xmg19.conf";
    };
  };

  systemd.user.timers.phone-xmg19 = {
    Unit.Description = "Daily backup to xmg19 (phone data)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "30m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Phone → PC local ---

  systemd.user.services.phone-pc = {
    Unit = {
      Description = "Restic backup local (phone data)";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" "phone-sync.service" ];
      Wants = [ "network-online.target" "phone-sync.service" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${backupPath}"
      ];
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/phone/pc.conf";
    };
  };

  systemd.user.timers.phone-pc = {
    Unit.Description = "Daily local backup (phone data)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "40m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Encrypted → rsync.net ---

  systemd.user.services.encrypted-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (encrypted data)";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/encrypted/rsyncnet.conf";
    };
  };

  systemd.user.timers.encrypted-rsyncnet = {
    Unit.Description = "Weekly backup to rsync.net (encrypted data)";
    Timer = {
      OnCalendar = "weekly";
      Persistent = true;
      RandomizedDelaySec = "1h20m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- pc service state → rsync.net ---
  # pc-local app state (e.g. mdsr's spaced-repetition DB) that lives on pc's own
  # disk, not in a tank dataset. ExecStartPre stages consistent snapshots; the
  # backup then sweeps the staging tree. Add services by editing the snapshot
  # script + pcstate/dirs.txt — this unit doesn't change.

  systemd.user.services.pcstate-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (pc service state)";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStartPre = "${dotfiles}/backup/pcstate_snapshot.sh";
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/pcstate/rsyncnet.conf";
    };
  };

  systemd.user.timers.pcstate-rsyncnet = {
    Unit.Description = "Weekly backup to rsync.net (pc service state)";
    Timer = {
      OnCalendar = "weekly";
      Persistent = true;
      RandomizedDelaySec = "30m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- pc service state → xmg19 ---
  # Stages into a tree of its own (base_path in pcstate/xmg19.conf): staging
  # starts by deleting the tree, and sharing pcstate-rsyncnet's would let one
  # run delete it under the other's restic.

  systemd.user.services.pcstate-xmg19 = {
    Unit = {
      Description = "Restic backup to xmg19 (pc service state)";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      # Bounded as phone-xmg19 is.
      TimeoutStartSec = "2h";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStartPre = "${dotfiles}/backup/pcstate_snapshot.sh ${home}/.local/state/pcstate-xmg19";
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/pcstate/xmg19.conf";
    };
  };

  systemd.user.timers.pcstate-xmg19 = {
    Unit.Description = "Weekly backup to xmg19 (pc service state)";
    Timer = {
      OnCalendar = "weekly";
      Persistent = true;
      RandomizedDelaySec = "50m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- pc service state → PC local ---
  # A copy on tank/max/restic, which the cold disks carry. Stages into a tree
  # of its own, as pcstate-xmg19 does.

  systemd.user.services.pcstate-pc = {
    Unit = {
      Description = "Restic backup local (pc service state)";
      X-SwitchMethod = "keep-old";
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${backupPath}"
      ];
      ExecStartPre = "${dotfiles}/backup/pcstate_snapshot.sh ${home}/.local/state/pcstate-pc";
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/pcstate/pc.conf";
    };
  };

  systemd.user.timers.pcstate-pc = {
    Unit.Description = "Weekly local backup (pc service state)";
    Timer = {
      OnCalendar = "weekly";
      Persistent = true;
      RandomizedDelaySec = "40m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- working: the data read back, on pc's disk and over the home network ---

  systemd.user.services.working-pc-check = workingCheck "pc";
  systemd.user.services.working-xmg19-check = workingCheck "xmg19";

  # --- Catch-up handle ---
  # "The backups can run now." secrets/zshrc starts it on login, when the age key
  # is decrypted or the ssh key enters the agent, zfs-unlock starts it when a
  # dataset appears, and `hosts unlock pc` once everything is unlocked. It
  # carries no Install section, so systemd itself never starts it: the timers
  # cover the scheduled runs, this covers what skipped for want of a
  # precondition.
  #
  # It lists every unit rather than the ones a caller's event feeds, so a caller
  # needs to know nothing about preconditions. The ones with no source to gate on
  # (youtube and the pcstate units) therefore run every time it fires, which
  # for youtube means its 1% integrity check reads ~2 GB back from rsync.net.
  # That is the price of the caller not having to know, and it is only paid on
  # a login or an unlock.
  #
  # StopWhenUnneeded here and X-SwitchMethod=keep-old on each backup it lists:
  # for the reason timers.nix gives above its catch-up target.

  systemd.user.targets.backup-catchup = {
    Unit = {
      Description = "Run every backup whose preconditions are now met";
      StopWhenUnneeded = true;
      Wants = [
        "youtube-rsyncnet.service"
        "phone-sync.service"
        "phone-rsyncnet.service"
        "phone-pc.service"
        "encrypted-rsyncnet.service"
        "pcstate-rsyncnet.service"
        "phone-xmg19.service"
        "pcstate-xmg19.service"
        "pcstate-pc.service"
      ];
    };
  };

  # --- Hardware price watch ---
  # Reads the Geizhals pages on the watch list and mails a product that fell to
  # its target: `price-watch --help`.

  systemd.user.services.price-watch = {
    Unit = {
      Description = "Mail a watched product that fell to its target price on Geizhals";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      # 30 s between requests: a few minutes for a short list.
      TimeoutStartSec = "1h";
      Environment = [ "PATH=${uvAlertPath}" ];
      ExecStart = "${dotfiles}/bin/price-watch --list ${secrets}/price-watch.toml";
    };
  };

  systemd.user.timers.price-watch = {
    Unit.Description = "Daily Geizhals price check";
    Timer = {
      OnCalendar = "*-*-* 07:00:00";
      Persistent = true;
      RandomizedDelaySec = "1h";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- GitHub traffic history ---
  # GitHub keeps a repository's traffic for 14 days; this keeps it from now on,
  # in ~/data/github-traffic: `github-traffic --help`.

  systemd.user.services.github-traffic = {
    Unit = {
      Description = "Keep GitHub traffic past the 14 days GitHub holds it";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${githubTrafficPath}" ];
      ExecStart = "${dotfiles}/bin/github-traffic yapit-tts/yapit";
    };
  };

  systemd.user.timers.github-traffic = {
    Unit.Description = "Daily read of GitHub traffic";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "1h";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- mx plugin update ---
  # Claude Code updates its plugins only when an interactive session starts,
  # and max may open none on pc for weeks while the hub reads the plugin's files.
  # ~/.nix-profile/bin first, so claude is the wrapper in front of the real one
  # in ~/.local/bin; git is what the marketplace update fetches with.

  systemd.user.services.mx-plugin-update = {
    Unit = {
      Description = "Update the mx plugin in max's Claude profiles";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "15m";
      Environment = [
        "PATH=${home}/.nix-profile/bin:${home}/.local/bin:${lib.makeBinPath (with pkgs; [ bash coreutils gnugrep gnused jq git ])}"
        "CLAUDE_ACCOUNT_SWITCH=ignore"
      ];
      ExecStart = "${dotfiles}/bin/mx-plugin-update";
    };
  };

  systemd.user.timers.mx-plugin-update = {
    Unit.Description = "Daily mx plugin update";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "1h";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Overdue watchdog ---
  # The only scheduled alerter; what it watches and why is in bin/overdue-check.
  # No offset here: this host reaches its bounds first, and the laptop runs the
  # same check with --extra-days so either machine dying leaves an alarm standing.

  systemd.user.services.overdue-check = {
    Unit = {
      Description = "Alert on units and repos that stopped succeeding";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      # Exit 1 means it found something overdue and said so by email; only exit 2
      # means the check itself broke. Without this the unit sits red in
      # systemctl --failed for as long as anything is overdue, which reads as
      # "the watchdog is broken" to everyone who looks later.
      SuccessExitStatus = "1";
      Environment = [
        "PATH=${watchdogPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/bin/overdue-check";
    };
  };

  systemd.user.timers.overdue-check = {
    Unit.Description = "Daily overdue check";
    Timer = {
      OnCalendar = "*-*-* 09:00:00";
      Persistent = true;
      RandomizedDelaySec = "15m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Quota spender ---
  # Opens a usage drain on each account it watches while that account's week is
  # behind the pace line before its reset, and tells the hypervisor, which runs on
  # the laptop, what it may spend: `quota-spender --help`. Runs continuously, waking on a pause, the
  # line's boundaries and its usage polls. hv needs node, which a non-interactive
  # ssh finds only in the Nix profile; hv reads the message on stdin.

  systemd.user.services.quota-spender = {
    Unit = {
      Description = "Open a usage drain for the weekly Claude quota that would lapse at the reset";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Environment = [
        "PATH=${spenderPath}"
        "PYTHONUNBUFFERED=1"
        "SSH_AUTH_SOCK=${sshAuthSock}"
        # Quoted whole: systemd splits an unquoted value at its spaces, and the remote PATH= in it then overrode this
        # unit's own PATH.
        "\"QUOTA_SPENDER_TELL=ssh -o BatchMode=yes -o ConnectTimeout=20 zephylux PATH=$HOME/.nix-profile/bin:$PATH repos/github/MaxWolf-01/agents/hypervisor/hv tell --ping\""
      ];
      ExecStart = "${dotfiles}/bin/quota-spender run";
      Restart = "on-failure";
      RestartSec = "30s";
    };
    Install.WantedBy = [ "default.target" ];
  };

  # --- Pictures Jarvis asks for ---
  # Always on: it follows Jarvis's requests over one ssh connection and ends with it, so any exit (jarvis rebooted,
  # the tailnet gone, pc's data still locked) is one to come back from. uv runs it (PEP 723 shebang), ssh reaches
  # jarvis.

  systemd.user.services.picture-feed = {
    Unit = {
      Description = "Send Jarvis the original pictures he asks for";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Environment = [ "PATH=${lib.makeBinPath (with pkgs; [ coreutils uv openssh ])}" ];
      ExecStart = "${secrets}/scripts/picture-feed";
      Restart = "always";
      RestartSec = "30s";
    };
    Install.WantedBy = [ "default.target" ];
  };

  # --- The phone's files → the pictures lifelog source ---
  # Walks the phone's mirror into the picture store and pushes a copy of it to
  # Jarvis's container; picture-index-pull on the laptop copies the same copy.
  # What a run records, and what counts as a skip or a fail: the head of
  # secrets/scripts/picture-index-ship. Eighteen past, on a minute no other job
  # takes; idle IO, since the first walk reads the whole mirror.

  systemd.user.services.picture-index-ship = {
    Unit = {
      Description = "Walk the phone's mirror into the picture store and ship a copy to Jarvis";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${pictureShipPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${secrets}/scripts/picture-index-ship --record";
      # The first walk hashes the whole mirror; every later one stats it and
      # hashes what is new. A run this long has hung.
      TimeoutStartSec = "12h";
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  systemd.user.timers.picture-index-ship = {
    Unit.Description = "Picture store to Jarvis (hourly)";
    Timer = {
      OnCalendar = "*:18:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
