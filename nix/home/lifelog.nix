# Lifelog: its store, the jobs that fill and read it, and the machine they run on.
#
# lifelogOn (./machines.nix) is the one switch. On zephylux the lifelog home is max's own
# home. On pc it is an encrypted volume (../nixos/pc/lifelog.nix), laid out as a home is, and
# bin/lifelog-home runs every job in it; the machine max sits at then carries what
# only it can read there (lifelog-push, below). Moving the store between the two:
# `lifelog-carry --help`.
{ config, lib, pkgs, ... }:
let
  home = config.home.homeDirectory;
  dotfiles = "${home}/.dotfiles";
  secrets = "${dotfiles}/secrets";
  sshAuthSock = "/run/user/1000/ssh-agent";

  laptop = "zephylux";
  on = config.lifelogOn;
  here = config.containerHub.host == on;
  onPc = on == "pc";
  pcHome = "${home}/lifelog";
  lifelogHome = if onPc then pcHome else home;

  # uv runs lifelog for the collectors' last runs jarvis-sync ships, and the
  # `clawd quota` report it ships; jq because bin/run-log builds its line with it;
  # antigravity-cli for agy's plan in that report;
  # sops and gnugrep for with-secrets, which it reads its org keys through;
  # util-linux for the flock it copies the lifelog folder under, google-health-collect's lock.
  syncPath = lib.makeBinPath (with pkgs; [
    bash coreutils rsync openssh uv jq curl sops gnugrep util-linux antigravity-cli
  ]);

  # with-secrets runs sops exec-env for the feeds, and the collector sops for the
  # service account's key; jq for bin/run-log.
  calendarPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv sops jq
  ]);

  # with-secrets runs sops exec-env for the JKU login; kusss and moodle are uv
  # scripts; jq for bin/run-log.
  jkuPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv sops jq
  ]);

  # with-secrets runs sops exec-env for the Enable Banking application's id, and
  # the collector sops for its private key; jq for bin/run-log.
  erstePath = lib.makeBinPath (with pkgs; [
    bash coreutils uv sops jq
  ]);

  # google-health-collect sops-decrypts its OAuth client and refresh token, and is
  # a uv script; jq for bin/run-log.
  googleHealthPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv sops jq
  ]);

  # with-secrets runs sops exec-env for the WakaTime app's id and secret, which
  # renew wakatime-sync's token; jq for bin/run-log.
  wakatimePath = lib.makeBinPath (with pkgs; [
    bash coreutils uv sops jq
  ]);

  # bin/whatsapp-chat is a uv script; ssh and rsync reach the phone, sops opens the
  # backup key; jq for bin/run-log.
  whatsappPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv openssh rsync sops jq
  ]);

  # phone-usage-collect and qingping-pull are uv scripts; ssh and rsync reach the
  # phone and pc; jq for bin/run-log.
  phoneUsagePath = lib.makeBinPath (with pkgs; [
    bash coreutils uv openssh rsync jq
  ]);

  # locations-collect is a uv script; with-secrets runs sops exec-env for the endpoint's
  # read token; jq for bin/run-log.
  locationsPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv sops jq
  ]);

  # sops for the Bridge password, uv for lifelog's header index, jq for bin/run-log.
  mailPath = lib.makeBinPath (with pkgs; [
    bash coreutils isync notmuch sops uv jq
  ]);

  # bin/officebuddy-invoice is a uv script reading the mail with notmuch and the
  # PDF with pdftotext; bin/alert-send sends with curl, its token from sops, and
  # sed escapes the HTML body; jq for bin/run-log.
  invoicePath = lib.makeBinPath (with pkgs; [
    bash coreutils gnused uv notmuch poppler-utils curl sops jq
  ]);

  # The dashboards are PEP 723 uv scripts; jq for bin/run-log.
  uvScriptPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv jq
  ]);

  jobs = {
    # --- Calendars → the lifelog record ---
    # What it reads and records: secrets/scripts/calendar-collect --help. with-secrets
    # puts the three feeds' addresses into its environment; the collector decrypts the
    # service account's key itself.

    services.calendar-collect = {
      Unit = {
        Description = "Record the events of max's calendar feeds and Jarvis's calendars";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${calendarPath}"
        ];
        ExecStart = "${dotfiles}/bin/with-secrets gcal,kusss,moodle ${secrets}/scripts/calendar-collect --record";
        # oneshot has no start timeout of its own; a hung run would leave every later
        # firing a silent no-op.
        TimeoutStartSec = "10min";
      };
    };

    timers.calendar-collect = {
      Unit.Description = "Calendars collection (every 3 hours)";
      Timer = {
        # Ten to: the hourly uv jobs have the hour, ten and twenty past, twenty to
        # and quarter to, and each resolves a uv environment, on a machine that
        # may have just woken up.
        OnCalendar = "00/3:50:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- KUSSS and Moodle → the lifelog record ---
    # What it reads, records and counts as a failed run: secrets/scripts/jku-collect --help.

    services.jku-collect = {
      Unit = {
        Description = "Read max's KUSSS and Moodle into the lifelog record";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${jkuPath}"
        ];
        ExecStart = "${dotfiles}/bin/with-secrets jku ${secrets}/scripts/jku-collect --record";
        # jku-collect's own budgets add up to 155 min (KUSSS_BUDGET 5, MOODLE_FIRST_BUDGET
        # 150); the rest is for the collector itself hanging.
        TimeoutStartSec = "165min";
      };
    };

    timers.jku-collect = {
      Unit.Description = "KUSSS and Moodle collection (every 3 hours)";
      Timer = {
        # Ten to, in the hours between calendar-collect's, which signs in to neither
        # but reads the KUSSS and Moodle feeds.
        OnCalendar = "01/3:50:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Erste bookings → the lifelog record ---
    # What it reads, records and counts as a failed run: secrets/scripts/erste-collect --help.

    services.erste-collect = {
      Unit = {
        Description = "Read max's Erste account through Enable Banking into the lifelog record";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${erstePath}"
        ];
        ExecStart = "${dotfiles}/bin/with-secrets enable-banking ${secrets}/scripts/erste-collect fetch";
        # A read is a few pages, each answered in seconds; a run this long has hung.
        TimeoutStartSec = "10min";
      };
    };

    timers.erste-collect = {
      # Twice leaves two of the bank's four daily reads without max present for a
      # read by hand; erste-collect itself refuses a fifth.
      Unit.Description = "Erste collection (twice a day)";
      Timer = {
        # Ten to, in hours neither calendar-collect nor jku-collect takes.
        OnCalendar = "08,20:50:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Google Health → google-health.duckdb ---
    # The watch's data from the Google Health API, every type at native grain. What a
    # run reads and replaces: secrets/scripts/google-health-collect --help.

    services.google-health-collect = {
      Unit = {
        Description = "Read the watch's data from the Google Health API into the lifelog store";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${googleHealthPath}"
        ];
        ExecStart = "${secrets}/scripts/google-health-collect fetch";
        # Three days are about 140 requests, a minute at the API's pace; a fetch after
        # the machine was off for weeks reads every day since, some minutes more.
        TimeoutStartSec = "1h";
        Nice = 10;
      };
    };

    timers.google-health-collect = {
      Unit.Description = "Google Health collection (hourly)";
      Timer = {
        # Done ahead of jarvis-sync's :35, which ships the store. When both start at once
        # after a wake, jarvis-sync waits for the collector's lock between two days' writes.
        OnCalendar = "*:32:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Browsing-time dashboard (localhost + tailnet, port 8930) ---

    services.browsing-dash = {
      Unit = {
        Description = "Live browsing-time dashboard";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        # uv via nix-profile; tailscale is the Ubuntu system package in /usr/bin
        Environment = [ "PATH=${home}/.nix-profile/bin:${home}/.local/bin:/usr/bin:/bin" ];
        ExecStart = "${secrets}/scripts/browsing-dash${lib.optionalString onPc " --no-collect"}";
        Restart = "on-failure";
        RestartSec = "30s";
      };
      Install.WantedBy = [ "default.target" ];
    };

    # --- WakaTime heartbeats → ~/data/wakatime ---
    # The local copy of every heartbeat; why it exists is in bin/wakatime-sync.
    # Early morning so the day just ended is complete, and the run re-fetches the
    # last three days for heartbeats plugins delivered late.

    services.wakatime-sync = {
      Unit = {
        Description = "Mirror WakaTime heartbeats into per-day files";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${wakatimePath}"
        ];
        ExecStart = "${dotfiles}/bin/with-secrets wakatime-lifelog-sync-oauth-app ${dotfiles}/bin/wakatime-sync --record";
        TimeoutStartSec = "30min";
      };
    };

    timers.wakatime-sync = {
      Unit.Description = "Daily WakaTime heartbeat mirror";
      Timer = {
        OnCalendar = "*-*-* 03:30:00";
        Persistent = true;
        RandomizedDelaySec = "10m";
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Proton mailbox → ~/data/proton-mail ---
    # What it pulls and how: nix/home/proton-mail.nix. Every 15 minutes because
    # agents read the local copy, and a run with nothing new takes seconds.

    services.proton-mail-mirror = {
      Unit = {
        Description = "Pull the Proton mailbox into a local Maildir";
        After = [ "protonmail-bridge.service" ];
      };
      Service = {
        Type = "oneshot";
        # /usr/bin for systemctl, which asks whether Bridge is up
        Environment = [ "PATH=${mailPath}:/usr/bin:/bin" ];
        ExecStart = "${dotfiles}/bin/proton-mail-mirror";
        # The first run pulls the whole mailbox; later ones take seconds. oneshot
        # has no start timeout of its own, and a hung run would make every later
        # firing a silent no-op.
        TimeoutStartSec = "2h";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.proton-mail-mirror = {
      Unit.Description = "Proton mail mirror (every 15 min)";
      Timer = {
        OnCalendar = "*:07/15";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- WhatsApp backup → ~/data/whatsapp ---
    # The phone's newest full backup and the daily increments since, decrypted and
    # merged, for whatsapp-chat and lifelog's whatsapp view; jarvis-sync
    # ships it. What a run does: `whatsapp-chat --help`.
    # Hourly, ahead of jarvis-sync's :05: WhatsApp backs up once a day, and a run with
    # nothing new copies and writes nothing.

    services.whatsapp-mirror = {
      Unit = {
        Description = "Mirror the phone's WhatsApp backup, decrypted, into ~/data/whatsapp";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${whatsappPath}"
          "SSH_AUTH_SOCK=${sshAuthSock}"
        ];
        ExecStart = "${dotfiles}/bin/whatsapp-chat mirror --record";
        # Copying 100 MB from the phone over a slow link can take minutes; a hung
        # oneshot would make every later firing a silent no-op.
        TimeoutStartSec = "30m";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.whatsapp-mirror = {
      Unit.Description = "WhatsApp backup mirror (hourly)";
      Timer = {
        OnCalendar = "*:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Phone app usage → the lifelog record ---
    # ActivityWatch's sync folder, pulled from the phone the way whatsapp-mirror
    # pulls its backup. What a run records, and what counts as a skip or a fail:
    # `phone-usage-collect --help`.
    # Five to the hour: ahead of jarvis-sync's :05, and clear of the other hourly
    # jobs' minutes.

    services.phone-usage-collect = {
      Unit = {
        Description = "Record the phone's app sessions and unlocks from ActivityWatch";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${phoneUsagePath}"
          "SSH_AUTH_SOCK=${sshAuthSock}"
        ];
        ExecStart = "${secrets}/scripts/phone-usage-collect pull --record";
        # A hung oneshot would make every later firing a silent no-op.
        TimeoutStartSec = "10min";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.phone-usage-collect = {
      Unit.Description = "Phone usage collection (hourly)";
      Timer = {
        OnCalendar = "*:55:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Location fixes → the lifelog record ---
    # Every fix the location endpoint (secrets/location-endpoint) stored since the last
    # pull. What a run records, and what counts as a skip or a fail:
    # `locations-collect --help`. Fifty-two past: ahead of jarvis-sync's :05, and on a
    # minute no other job takes.

    services.locations-collect = {
      Unit = {
        Description = "Record the location endpoint's new fixes into the lifelog store";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [ "PATH=${locationsPath}" ];
        ExecStart = "${dotfiles}/bin/with-secrets location ${secrets}/scripts/locations-collect pull --record";
        # A pull is a page per thousand fixes, each answered in seconds; a run this long has hung.
        TimeoutStartSec = "10min";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.locations-collect = {
      Unit.Description = "Location fixes collection (hourly)";
      Timer = {
        OnCalendar = "*:52:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- The flat's air → the lifelog record ---
    # The air monitor's readings pc holds, the broker's frames (../nixos/pc/qingping.nix)
    # and what qingping-cloud-collect read from Qingping's cloud (qingping-cloud.nix),
    # copied whole; what a run records, and what counts as a skip or a fail:
    # `qingping-pull --help`. Forty-eight past: ahead of jarvis-sync's :05, and on a
    # minute no other job takes.

    services.qingping-pull = {
      Unit = {
        Description = "Copy the air monitor's readings from pc";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${phoneUsagePath}"
          "SSH_AUTH_SOCK=${sshAuthSock}"
        ];
        ExecStart = "${secrets}/scripts/qingping-pull --record${lib.optionalString onPc " --source ${config.lifelog.qingping}"}";
        # A hung oneshot would make every later firing a silent no-op.
        TimeoutStartSec = "10min";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.qingping-pull = {
      Unit.Description = "Air monitor readings from pc (hourly)";
      Timer = {
        OnCalendar = "*:48:00";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Officebuddy invoices → a scan-to-pay mail each ---
    # Reads the mirror's copy (above); what it mails and when: bin/officebuddy-invoice.
    # Daily is plenty against a 14-day payment term.

    services.officebuddy-invoice = {
      Unit = {
        Description = "Mail a scan-to-pay QR code for each new Officebuddy invoice";
        After = [ "proton-mail-mirror.service" "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [ "PATH=${invoicePath}:/usr/bin:/bin" ];
        ExecStart = "${dotfiles}/bin/officebuddy-invoice";
        # oneshot has no start timeout of its own; a hung run would make every
        # later firing a silent no-op.
        TimeoutStartSec = "15m";
      };
    };

    timers.officebuddy-invoice = {
      Unit.Description = "Daily Officebuddy invoice check";
      Timer = {
        OnCalendar = "*-*-* 10:20:00";
        Persistent = true;
        RandomizedDelaySec = "10m";
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Documents → jarvis (read-only mirror for the agent) ---

    services.jarvis-sync = {
      Unit = {
        Description = "Sync selected dirs to Jarvis (read-only mirror)";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${syncPath}"
          "SSH_AUTH_SOCK=${sshAuthSock}"
        ]
        # `clawd quota` asks agy, whose login on pc is a file: pc-timers.nix says at the drain why it takes this to read it.
        ++ lib.optional onPc "\"SSH_CONNECTION=127.0.0.1 0 127.0.0.1 22\"";
        ExecStart = "${secrets}/scripts/jarvis-sync --record";
      };
    };

    timers.jarvis-sync = {
      Unit.Description = "jarvis sync (every 30 min, offset 5 min behind browsing-archive)";
      Timer = {
        OnCalendar = "*:05/30";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # The odd one out: it reports on no job, only on when this machine was in use.
    # It re-reads lifelog's views over every source in full, so it runs once a day
    # rather than hourly. The page is a record of years; the last hour of it is not
    # what anyone opens it for, and `systemctl --user start` covers wanting today.

    services.dashboard-activity = {
      Unit.Description = "Rebuild the activity dashboard from lifelog's views";
      Service = {
        Type = "oneshot";
        Environment = [ "PATH=${uvScriptPath}" ];
        ExecStart = "${secrets}/scripts/dashboard-activity --record";
        TimeoutStartSec = "10min";
        # Nothing waits on this page, and it competes with whatever max is doing.
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.dashboard-activity = {
      Unit.Description = "Daily activity dashboard refresh";
      Timer = {
        # Late morning: yesterday is complete by then, and a laptop is usually up,
        # so Persistent rarely has to catch the run up after a suspend.
        OnCalendar = "*-*-* 11:40:00";
        Persistent = true;
        RandomizedDelaySec = "20m";
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # Like the activity page, it reads lifelog's views, here the finance ones,
    # which take a few CPU-seconds each. It runs after each Erste fetch, so the
    # page shows each fetch within the hour. After= orders it behind a fetch that
    # fires in the same wake, as both timers do after a suspend; it pulls nothing
    # in. The exports max makes by hand land whenever, and `systemctl --user
    # start` covers wanting one now. curl fetches trellis and the fonts the page
    # carries, once, into the cache.

    services.dashboard-finance = {
      Unit = {
        Description = "Rebuild the finance dashboard from lifelog's views";
        After = [ "erste-collect.service" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [ "PATH=${uvScriptPath}:${lib.makeBinPath [ pkgs.curl ]}" ];
        ExecStart = "${secrets}/scripts/dashboard-finance --record";
        TimeoutStartSec = "10min";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.dashboard-finance = {
      Unit.Description = "Finance dashboard refresh (twice a day)";
      Timer = {
        OnCalendar = "09,21:20:00";
        Persistent = true;
        RandomizedDelaySec = "10m";
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };

  # The jobs on the phone's mirror, which is on pc alone, so they run only while lifelog is there too.
  pictures = {
    # --- The phone's files → the picture store, their pictures described by Haiku ---
    # What a run does, and what counts as a skip or a fail: the head of secrets/scripts/picture-index.
    # What may go to Haiku and what that may cost: `picture-describe --help`.

    services.picture-index = {
      Unit = {
        Description = "Bring the picture store up to date and have Haiku describe its pictures";
        After = [ "network-online.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          # The profile's bin comes before ~/.local/bin, so that claude is the wrapper in front of the real one.
          "PATH=${config.home.profileDirectory}/bin:${home}/.local/bin:${lib.makeBinPath (with pkgs; [ gnugrep sqlite ])}"
          "CLAUDE_ACCOUNT_SWITCH=ignore"
        ];
        ExecStart = "${secrets}/scripts/picture-index --record";
        # The wait for the GPU counts: another user's training run may hold it for hours.
        TimeoutStartSec = "12h";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    timers.picture-index = {
      Unit.Description = "Picture store and descriptions (daily, from 2027 on)";
      Timer = {
        # Not in 2026: max's Claude week is new on 1 January 2027 at 06:00, and the backlog is not to come out of the
        # one before. phone-sync has brought the day's pictures by then, and the nightly backups are done.
        OnCalendar = "2027..2099-*-* 06:00:00 Europe/Vienna";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };

    # --- Pictures Jarvis asks for ---
    # Always on: it follows Jarvis's requests over one ssh connection and ends with it, so any exit (jarvis rebooted,
    # the tailnet gone, the phone's dataset still locked) is one to come back from. ssh reaches jarvis with the
    # key `picture-feed --help` says how to make; without it the unit does not start.

    services.picture-feed = {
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
  };

  # What a job needs on pc beyond its own PATH: bin/lifelog-home's tools, and
  # tailscale and systemctl, which the laptop has in /usr/bin.
  pcPath = "${lib.makeBinPath (with pkgs; [ bash coreutils util-linux jq uv ])}:/run/current-system/sw/bin";

  # A job on pc: in the lifelog home, and with none of its memory on pc's plain disk.
  inLifelogHome = name: unit: lib.recursiveUpdate unit {
    Service = {
      Environment = map (e: if lib.hasPrefix "PATH=" e then "${e}:${pcPath}" else e) unit.Service.Environment;
      ExecStart = "${dotfiles}/bin/lifelog-home ${lib.optionalString (unit.Service ? Type) "--record ${name} "}-- ${unit.Service.ExecStart}";
      MemorySwapMax = 0;
      LimitCORE = 0;
    };
  };

  # A daemon on pc waits for the volume: its start is skipped until lifelog.target
  # starts it again after an unlock.
  daemon = {
    Unit.ConditionPathIsMountPoint = pcHome;
    Unit.ConditionPathExists = "${lifelogHome}/Documents/lifelog";
  };

  # Home Manager's unit belongs to a desktop session, which pc has none of.
  bridge = let
    wrapped = inLifelogHome "protonmail-bridge" {
      Service = {
        Environment = [ "PATH=${lib.makeBinPath (with pkgs; [ gnupg pass protonmail-bridge ])}" ];
        ExecStart = "${dotfiles}/bin/proton-bridge --noninteractive";
      };
    };
  in {
    Unit.After = lib.mkForce [ "network-online.target" ];
    Unit.Wants = [ "network-online.target" ];
    Install.WantedBy = lib.mkForce [ "default.target" ];
    Service = wrapped.Service // { ExecStart = lib.mkForce wrapped.Service.ExecStart; };
  };

  push = {
    services.lifelog-push = {
      Unit = {
        Description = "Carry what only the laptop has into the lifelog home on pc";
        # Both timers catch up at once after a suspend, and this carries what that run wrote.
        After = [ "network-online.target" "browsing-archive.service" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [
          "PATH=${syncPath}:${home}/.nix-profile/bin:/usr/bin:/bin"
          "SSH_AUTH_SOCK=${sshAuthSock}"
        ];
        ExecStart = "${secrets}/scripts/lifelog-carry push --record";
        # A hung oneshot would make every later firing a silent no-op.
        TimeoutStartSec = "25min";
        Nice = 10;
      };
    };
    timers.lifelog-push = {
      Unit.Description = "Laptop files to the lifelog home (every 30 min)";
      Timer = {
        # After browsing-archive's run, and done ahead of jarvis-sync's :05 and :35 on pc.
        OnCalendar = "*:01/30";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
in
{
  imports = [ ./proton-mail.nix ];

  options.lifelog = lib.mkOption {
    type = lib.types.attrsOf lib.types.anything;
    readOnly = true;
    description = "What lifelogOn comes to on this host, which ~/.config/lifelog-home.json tells the scripts.";
    default = {
      inherit on here;
      home = lifelogHome;
      # The mountpoint that has to be there first.
      mount = if onPc then pcHome else null;
      # The machine that carries its own files there.
      push = if onPc then laptop else null;
      # Lifelog's package there, as the laptop's checkout last held it, which pc's own does not
      # follow: lifelog-carry puts it there, for Jarvis's copy, the two pages and pc's hub.
      package = if onPc then "${pcHome}/.cache/lifelog-pushed/lifelog" else null;
      # Where pc keeps what the air monitor sends. ~/data is on pc's hard disks, which an hourly read would keep turning.
      qingping = if onPc then "/var/lib/qingping" else "${home}/data/qingping";
      # The units that run where the store is.
      units = lib.attrNames jobs.services ++ [ "protonmail-bridge" ] ++ lib.optionals onPc (lib.attrNames pictures.services);
    };
  };

  config = lib.mkMerge [
    { xdg.configFile."lifelog-home.json".text = builtins.toJSON config.lifelog; }

    (lib.mkIf here {
      containerHub.lifelog = if onPc then config.lifelog.package else "${secrets}/lifelog";
    })

    (lib.mkIf (here && !onPc) { systemd.user = jobs; })

    (lib.mkIf (here && onPc) {
      systemd.user = {
        services = lib.mkMerge [
          (lib.mapAttrs inLifelogHome (jobs.services // pictures.services))
          {
            browsing-dash = daemon;
            protonmail-bridge = lib.mkMerge [ daemon bridge ];
            picture-feed = lib.mkMerge [ daemon { Unit.ConditionPathExists = lib.mkForce [ daemon.Unit.ConditionPathExists "${home}/.ssh/picture-feed-jarvis" ]; } ];
          }
          # The hub runs outside the lifelog home, in max's own. Its package is on the volume, so while
          # that is locked the hub says it lists nothing, rather than that nothing is due.
          { container-hub.Service.Environment = [ "LIFELOG_HOST=${on}" "LIFELOG_ROOT=${lifelogHome}" ]; }
        ];
        timers = jobs.timers // pictures.timers;
        # What an unlock starts, beside the backups that waited for it. keep-old
        # and StopWhenUnneeded: for the reason timers.nix gives above its catch-up target.
        targets.lifelog.Unit = {
          Description = "Lifelog's daemons, once its volume is open";
          StopWhenUnneeded = true;
          X-SwitchMethod = "keep-old";
          Wants = [ "browsing-dash.service" "protonmail-bridge.service" "picture-feed.service" ];
        };
        targets.backup-catchup.Unit.Wants = [ "lifelog.target" ];
      };
    })

    (lib.mkIf (onPc && config.containerHub.host == laptop) { systemd.user = push; })
  ];
}
