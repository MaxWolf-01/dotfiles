{ config, pkgs, lib, ... }:

let
  home = config.home.homeDirectory;
  dotfiles = "${home}/.dotfiles";
  agents = "${home}/repos/github/MaxWolf-01/agents";
  secrets = "${dotfiles}/secrets";

  backupPath = lib.makeBinPath (with pkgs; [
    bash coreutils util-linux gnused gnugrep restic openssh sops curl jq zstd age sqlite
  ]);

  # jq and zstd: bin/run-log's
  syncPath = lib.makeBinPath (with pkgs; [
    bash coreutils util-linux rsync openssh gnugrep jq zstd
  ]);

  # A Python script that logs its runs and mails: uv runs it (PEP 723 shebang),
  # jq builds bin/run-log's line, sops and curl are what bin/alert-send needs.
  uvAlertPath = lib.makeBinPath (with pkgs; [
    bash coreutils jq uv sops curl
  ]);

  # deal-scout: runs yoink fetch (ssh to xmg19, with-secrets olostep via sops/age),
  # model-runs via claude (profile bin ahead of ~/.local/bin so claude-token.sh runs),
  # alert-send (curl/sops), and run-log (jq).
  dealScoutPath = "${config.home.profileDirectory}/bin:${home}/.local/bin:${agents}/mx/bin:${dotfiles}/bin:${lib.makeBinPath (with pkgs; [
    bash coreutils gnugrep gnused jq uv sops age openssh curl
  ])}";

  # github-traffic: gh reads the traffic with max's gh login; jq builds
  # bin/run-log's line.
  githubTrafficPath = lib.makeBinPath (with pkgs; [ bash coreutils jq uv gh ]);

  # systemd for journalctl: the watchdog asks it when units without a run log
  # last finished cleanly, here and (over ssh) on the laptop; uv runs
  # mx's `hosts`, which says which host runs each backup.
  watchdogPath = "${backupPath}:${lib.makeBinPath [ pkgs.systemd pkgs.uv ]}";

  # picture-index-ship: util-linux's mountpoint tells a locked phone dataset,
  # uv runs picture-store, rsync and ssh push its copy to the VPS with the
  # ship's own key (no agent), jq builds bin/run-log's line.
  pictureShipPath = lib.makeBinPath (with pkgs; [
    bash coreutils util-linux uv rsync openssh jq
  ]);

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

  # The lifelog home exists on pc while lifelog runs there. Until `lifelog-carry move` has put the
  # store in it there is nothing to back up; a volume not open is the script's to skip and record.
  lifelogOnPc = config.lifelogOn == "pc";
  lifelogBackup = target: conf: lib.mkIf lifelogOnPc {
    Unit = {
      Description = "Restic backup to ${target} (lifelog)";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
      ConditionPathIsMountPoint = "|!${config.lifelog.mount}";
      ConditionPathExists = "|${config.lifelog.home}/Documents/lifelog";
    };
    Service = {
      Type = "oneshot";
      # Bounded for the reason timers.nix gives above its restic services.
      TimeoutStartSec = "2h";
      Environment = [
        "PATH=${backupPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/backup/restic_backup.sh ${conf}";
    };
  };
  lifelogBackupTimer = target: delay: lib.mkIf lifelogOnPc {
    Unit.Description = "Daily backup to ${target} (lifelog)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = delay;
    };
    Install.WantedBy = [ "timers.target" ];
  };
in
{
  # --- YouTube download: moved to nix/nixos/pc/youtube-download.nix (system-level, sandboxed) ---

  # --- YouTube → rsync.net ---

  systemd.user.services.youtube-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (YouTube archive)";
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

  # --- Lifelog → rsync.net, xmg19 and pc's own disk ---
  # The places `working` goes, which holds lifelog's store while it is on the laptop.

  systemd.user.services.lifelog-rsyncnet = lifelogBackup "rsync.net" "${secrets}/backup/restic/lifelog/rsyncnet.conf";
  systemd.user.timers.lifelog-rsyncnet = lifelogBackupTimer "rsync.net" "30m";
  systemd.user.services.lifelog-xmg19 = lifelogBackup "xmg19" "${secrets}/backup/restic/lifelog/xmg19.conf";
  systemd.user.timers.lifelog-xmg19 = lifelogBackupTimer "xmg19" "50m";
  systemd.user.services.lifelog-pc = lifelogBackup "pc" "${secrets}/backup/restic/lifelog/pc.conf";
  systemd.user.timers.lifelog-pc = lifelogBackupTimer "pc" "40m";

  # --- pc service state → rsync.net ---
  # pc-local app state (e.g. mdsr's spaced-repetition DB) that lives on pc's own
  # disk, not in a tank dataset. ExecStartPre stages consistent snapshots; the
  # backup then sweeps the staging tree. Add services by editing the snapshot
  # script + pcstate/dirs.txt — this unit doesn't change.

  systemd.user.services.pcstate-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (pc service state)";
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
  # StopWhenUnneeded here and keep-old on each backup it lists (from
  # ./timer-keep-old.nix): for the reason timers.nix gives above its catch-up
  # target.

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
      ] ++ lib.optionals lifelogOnPc [
        "lifelog-rsyncnet.service"
        "lifelog-xmg19.service"
        "lifelog-pc.service"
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

  # --- Hardware deal scout ---
  # Fetches Willhaben and Amazon searches via yoink fetch, judges unseen listings
  # against Geizhals prices and max's notes, and mails deals once: `deal-scout --help`.

  systemd.user.services.deal-scout = {
    Unit = {
      Description = "Scout Willhaben and Amazon for hardware deals";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      # Home requests are paced at 1/min per site; multi-page searches take tens of minutes.
      TimeoutStartSec = "2h";
      Environment = [
        "PATH=${dealScoutPath}"
        "CLAUDE_ACCOUNT_SWITCH=ignore"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/bin/deal-scout --config ${secrets}/deal-scout.toml";
    };
  };

  systemd.user.timers.deal-scout = {
    Unit.Description = "Hardware deal scout (4x daily)";
    Timer = {
      OnCalendar = "*-*-* 08,13,18,22:00:00";
      Persistent = true;
      RandomizedDelaySec = "15m";
    };
    # Off until its judge can run (ticket willhaben-deal-scout, Q1): the judge is on a spent Claude week.
    # Install.WantedBy = [ "timers.target" ];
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
  # agy never updates a plugin, and Claude Code only when an interactive session starts,
  # and max may open none on pc for weeks while the hub reads the plugin's files.
  # The profile's bin first, for agy and so that claude is the wrapper in front of
  # the real one in ~/.local/bin; git is what both plugins are fetched with, and uv
  # runs the install.

  systemd.user.services.mx-plugin-update = {
    Unit = {
      Description = "Update the mx plugin in max's base harnesses";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "15m";
      Environment = [
        "PATH=${config.home.profileDirectory}/bin:${home}/.local/bin:${lib.makeBinPath (with pkgs; [ bash coreutils gnugrep gnused jq git uv ])}"
        "CLAUDE_ACCOUNT_SWITCH=ignore"
      ];
      ExecStart = "${agents}/bin/mx-plugin-update";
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

  # --- mx's whole slow check, on xmg19 ---
  # Runs only when something landed since the last run; a failure becomes an open ticket of the
  # agents repo: `tools/nightly_check.ts --help`. Here because pc is up all night, reaches xmg19
  # and holds the tracker, which xmg19 does not. uv runs the tracker, mx/bin is where the agent
  # repo's hooks find it to push the ticket, jq builds bin/run-log's line.

  systemd.user.services.nightly-check = {
    Unit = {
      Description = "mx's whole slow check, on xmg19";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "4h"; # past the 3 h the check may take there
      Environment = [
        "PATH=${agents}/mx/bin:${lib.makeBinPath (with pkgs; [ bash bun coreutils git jq openssh uv ])}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${agents}/tools/nightly_check.ts --host agent-hl@xmg19 --run-log ${dotfiles}/bin/run-log";
    };
  };

  systemd.user.timers.nightly-check = {
    Unit.Description = "mx's whole slow check, on nights after something landed";
    Timer = {
      OnCalendar = "*-*-* 01:30:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Jarvis's backup repository, rsync.net → PC ---
  # He pushes it there himself, some hours earlier (nix/nixos/jarvis/backup.nix). The copy is on
  # tank/max/restic, which the cold disks carry.

  systemd.user.services.jarvis-repo-copy = {
    Unit = {
      Description = "Copy Jarvis's backup repository from rsync.net";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "6h";
      Environment = [ "PATH=${lib.makeBinPath (with pkgs; [ bash coreutils findutils gnugrep gnused gawk jq openssh rsync util-linux diffutils ])}" ];
      ExecStart = "${dotfiles}/backup/jarvis_repo_copy.sh";
    };
  };

  systemd.user.timers.jarvis-repo-copy = {
    Unit.Description = "Daily copy of Jarvis's backup repository";
    Timer = {
      OnCalendar = "*-*-* 06:00:00";
      Persistent = true;
      RandomizedDelaySec = "30m";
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

  # --- The drain ---
  # Runs background jobs out of what each subscription's week has left, inside the limits max sets:
  # `drain --help`. It runs continuously and waits on its log, its items and its meter. It tells the
  # hypervisor, which runs on the laptop, what changed; hv needs node, which a non-interactive ssh finds
  # only in the Nix profile, and reads the message on stdin.

  systemd.user.services.drain = {
    Unit = {
      Description = "The drain: background work out of each subscription's week";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Environment = [
        # The profile's bin comes before ~/.local/bin, so that claude is the wrapper in front of the real one.
        # ~/drain-run/now is the `now` of the job videos while that is a prototype.
        "PATH=${agents}/mx/bin:${home}/drain-run/now:${config.home.profileDirectory}/bin:${home}/.local/bin:/run/wrappers/bin:/run/current-system/sw/bin"
        "PYTHONUNBUFFERED=1"
        "SSH_AUTH_SOCK=${sshAuthSock}"
        "CLAUDE_ACCOUNT_SWITCH=ignore"
        # agy looks for its login in a file, where it is on pc, only when it takes itself to be run over ssh.
        "\"SSH_CONNECTION=127.0.0.1 0 127.0.0.1 22\""
        # Quoted whole: systemd splits an unquoted value at its spaces, and the remote PATH= in it would then override
        # this unit's own PATH.
        "\"DRAIN_TELL=ssh -o BatchMode=yes -o ConnectTimeout=20 zephylux PATH=$HOME/.nix-profile/bin:$PATH repos/github/MaxWolf-01/agents/hypervisor/hv tell --ping\""
      ];
      ExecStart = "${agents}/bin/drain run";
      # An item outlives the loop, and the next loop goes on with it.
      KillMode = "process";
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
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${pictureShipPath}" ];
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

  # --- What the phone's pictures show, described by Haiku ---
  # The filter first, on the GPU in its queue: a filter that fails ends the run
  # with nothing sent. What goes and what it may spend are the flags of
  # `picture-describe run --help`. It runs once phone-sync has brought the day's
  # pictures and picture-index-ship's next walk has stored them.

  systemd.user.services.picture-describe = {
    Unit = {
      Description = "Describe the phone's new pictures, then the backlog";
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      # The wait for the GPU counts: another user's training run may hold it for hours.
      TimeoutStartSec = "12h";
      Environment = [
        # The profile's bin comes before ~/.local/bin, so that claude is the wrapper in front of the real one.
        "PATH=${config.home.profileDirectory}/bin:${home}/.local/bin:/run/current-system/sw/bin:${lib.makeBinPath (with pkgs; [ bash coreutils gnugrep jq uv ])}"
        "CLAUDE_ACCOUNT_SWITCH=ignore"
      ];
      ExecStartPre = "/run/current-system/sw/bin/gpu-run --eta 15m --name picture-filter -- ${secrets}/scripts/picture-filter hold";
      ExecStart = "${secrets}/scripts/picture-describe run --record";
      Nice = 10;
    };
  };

  systemd.user.timers.picture-describe = {
    Unit.Description = "Daily description of the phone's pictures";
    Timer = {
      OnCalendar = "*-*-* 02:40:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
