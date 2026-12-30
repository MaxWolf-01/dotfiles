{ config, pkgs, lib, ... }:

let
  home = config.home.homeDirectory;
  dotfiles = "${home}/.dotfiles";
  agents = "${home}/repos/github/MaxWolf-01/agents";
  secrets = "${dotfiles}/secrets";

  backupPath = lib.makeBinPath (with pkgs; [
    bash coreutils gnused gnugrep restic openssh sops curl jq age
  ]);

  ytCookiePath = lib.makeBinPath (with pkgs; [
    bash coreutils yt-dlp openssh jq # jq: bin/run-log builds its line with it
  ]);

  # uv runs lifelog for the collectors' last runs jarvis-sync ships, and the
  # `clawd quota` report it ships; jq because bin/run-log builds its line with it;
  # antigravity-cli for agy's plan in that report;
  # sops and gnugrep for with-secrets, which it reads its org keys through;
  # util-linux for the flock it copies the lifelog folder under, google-health-collect's lock.
  syncPath = lib.makeBinPath (with pkgs; [
    bash coreutils rsync openssh uv jq curl sops gnugrep util-linux antigravity-cli
  ]);

  mirrorPath = lib.makeBinPath (with pkgs; [
    bash coreutils gnugrep git gh openssh jq # jq: bin/run-log builds its line with it
    git-lfs # an LFS repo's git hooks call git-lfs by name, and fail a clone without it
  ]);

  recorderPath = lib.makeBinPath (with pkgs; [
    bash coreutils findutils
  ]);

  lockSignPath = lib.makeBinPath (with pkgs; [
    bash coreutils jq
  ]);

  # The dns-* scripts, the dashboard collectors and bin/vpn are PEP 723 uv
  # scripts, so uv resolves their deps at run. jq because bin/run-log, which each
  # of them calls to record its outcome, builds its line with it.
  uvScriptPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv jq
  ]);

  # nodejs for npm, which clears its own index; jq for bin/run-log.
  staleCachesPath = lib.makeBinPath (with pkgs; [
    bash coreutils findutils gawk gnugrep gnused jq nodejs
  ]);

  # In a unit that runs claude: its profile's own login, whichever account `clawd use`
  # switched the personal profile's sessions to (nix/home/claude-token.sh).
  ownLogin = "CLAUDE_ACCOUNT_SWITCH=ignore";

  # The retros' units: claude for the retro's stages, uv for its scripts, jq for both run logs.
  retroPath = "${home}/.nix-profile/bin:${home}/.claude/local:${home}/.local/bin:/usr/local/bin:/usr/bin:/bin";

  # Whether the retros' stages run on a free worker host of the personal account, reached with the ssh
  # agent's key, instead of on this laptop (`retro --help`, --place).
  placeRetros = false;
  retroEnv = [ "PATH=${retroPath}${lib.optionalString placeRetros ":${agents}/mx/bin"}" ownLogin ] # `hosts`
    ++ lib.optional placeRetros "SSH_AUTH_SOCK=${sshAuthSock}"
    # Work sessions stay out of the part on how max prompts, which commits his messages (`retro --help`, --unprompted).
    ++ [ "RETRO_UNPROMPTED=${home}/work:${home}/.claude-helferline" ];
  placed = lib.optionalString placeRetros " --place personal";

  # The repos ./repo-retros lists, read when this module is built, so a change to the list reaches
  # the timeout on the next switch; workflow-retro reads the list itself at each run.
  repoRetros = builtins.filter (line: line != "")
    (map (line: lib.trim (builtins.head (lib.splitString "#" line)))
      (lib.splitString "\n" (builtins.readFile ./repo-retros)));

  # bin/slack-archive is a uv script that drives slackdump; jq for bin/run-log.
  slackPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv jq slackdump
  ]);

  slackPushPath = lib.makeBinPath (with pkgs; [
    bash coreutils rsync openssh
  ]);

  dashboardPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv openssh jq
  ]);

  # The commits collector shells out to git in every checkout it finds, and
  # finds them with fd.
  gitCommitsPath = lib.makeBinPath (with pkgs; [
    bash coreutils uv jq git fd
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

  # The instagram-saves unit: ssh and rsync carry its store to and from pc, grep
  # picks the ledger lines pc lacks, uv runs the script, jq builds bin/run-log's
  # line, sops, curl and sed are what bin/alert-send needs.
  instagramPath = lib.makeBinPath (with pkgs; [
    bash coreutils gnugrep openssh rsync uv jq sops curl gnused
  ]);

  # hv fetch is node running the hypervisor's own TypeScript, and ssh with the
  # hypervisor's mailbox key, so it needs no ssh agent.
  hvFetchPath = lib.makeBinPath (with pkgs; [
    bash coreutils nodejs openssh
  ]);

  sshAuthSock = "/run/user/1000/ssh-agent";

  # A running backup holds off GNOME's idle suspend (sleep-inactive-*-timeout in
  # gnome.nix), which would otherwise cut it off half an hour into an idle
  # session, the very time backup-wait-idle starts it. Closing the lid still
  # suspends: logind's LidSwitchIgnoreInhibited is on by default. The host's own
  # systemd-inhibit, since this module only runs on the laptop, which is Ubuntu.
  inhibitSleep = who: "/usr/bin/systemd-inhibit --what=sleep:idle --mode=block --who=${who} --why=backup";
in
{
  # TimeoutStartSec on the restic services: Type=oneshot disables the start
  # timeout by default, so a restic blocked on a dead sftp socket or a hung sshfs
  # read never dies. It holds the repo lock — restic only breaks a lock whose
  # owner has exited, and a task in uninterruptible sleep still exists — and the
  # kernel cannot freeze it, so the laptop stops suspending. The timeout signals
  # the unit's whole cgroup: sshfs sleeps interruptibly and dies, its FUSE
  # connection aborts, and the blocked restic finally wakes and exits. Healthy
  # runs take 35 min or less.
  systemd.user.services.working-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (working data)";
      After = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "2h";
      Environment = [ "PATH=${backupPath}" "SSH_AUTH_SOCK=${sshAuthSock}" ];
      ExecStart = "${inhibitSleep "working-rsyncnet"} ${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/working/rsyncnet.conf";
    };
  };

  systemd.user.timers.working-rsyncnet = {
    Unit.Description = "Daily backup to rsync.net (working data)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "10m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  systemd.user.services.working-pc = {
    Unit = {
      Description = "Restic backup to PC (working data)";
      After = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "2h";
      Environment = [ "PATH=${backupPath}" "SSH_AUTH_SOCK=${sshAuthSock}" ];
      ExecStart = "${inhibitSleep "working-pc"} ${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/working/pc.conf";
    };
  };

  systemd.user.timers.working-pc = {
    Unit.Description = "Daily backup to PC (working data)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "30m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  systemd.user.services.working-xmg19 = {
    Unit = {
      Description = "Restic backup to xmg19 (working data)";
      After = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "2h";
      Environment = [ "PATH=${backupPath}" "SSH_AUTH_SOCK=${sshAuthSock}" ];
      ExecStart = "${inhibitSleep "working-xmg19"} ${dotfiles}/backup/restic_backup.sh ${secrets}/backup/restic/working/xmg19.conf";
    };
  };

  systemd.user.timers.working-xmg19 = {
    Unit.Description = "Daily backup to xmg19 (working data)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "50m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # Every backup above and below waits on this, which returns once max has left
  # the laptop alone (backup/wait_until_idle.py --help says what that is). The
  # backups share the one wait a timer starts, as a start job joins a unit
  # already starting; Wants rather than Requires, so a wait that fails lets
  # them go ahead.
  #
  # Ten idle minutes: well inside GNOME's 30 on battery, after which it
  # suspends and nothing would start. Four awake hours or a day at most, which
  # keeps a daily backup inside every overdue bound (three days and up).
  #
  # On a metered connection, the phone's hotspot, it holds 36 hours at most:
  # the next timer fires within 25 hours of a backup's last run, and that run
  # takes 2 hours at most, so a backup held the whole time still lands within
  # 63 hours of the one before, inside the shortest bound, yapit's three days.
  # TimeoutStartSec is the backstop on a wait that never returns, past the
  # hold's 36 hours, which counts suspended time and so outlasts any awake
  # stretch inside it. It sets keep-old itself, because timer-keep-old.nix
  # covers only units a timer starts directly.
  systemd.user.services.backup-wait-idle = {
    Unit = {
      Description = "Wait until the laptop is idle, for the backups";
      X-SwitchMethod = "keep-old";
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "37h";
      Environment = [ "PATH=${uvScriptPath}" "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus" ];
      ExecStart = "${dotfiles}/backup/wait_until_idle.py --idle 600 --deadline 14400 --latest 86400 --metered-limit 129600";
    };
  };

  # --- yapit prod → rsync.net (dumps staged on the VPS, then via SSHFS) ---

  systemd.user.services.yapit-rsyncnet = {
    Unit = {
      Description = "Restic backup to rsync.net (yapit prod via SSHFS)";
      After = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" "backup-wait-idle.service" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "2h";
      Environment = [
        "PATH=${backupPath}:${lib.makeBinPath [ pkgs.sshfs ]}:/usr/bin"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${inhibitSleep "yapit-rsyncnet"} ${dotfiles}/backup/sshfs_backup.sh ${secrets}/backup/restic/yapit/rsyncnet.conf";
    };
  };

  systemd.user.timers.yapit-rsyncnet = {
    Unit.Description = "Daily backup to rsync.net (yapit prod)";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "30m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Catch-up handle ---
  # "The backups can run now." secrets/zshrc starts it on login, when the ssh key
  # enters the agent and the units that skipped for want of it can run. It
  # carries no Install section, so systemd itself never starts it: the timers
  # cover the scheduled runs, this covers what a missing credential skipped.
  #
  # A Home Manager switch neither starts a backup nor waits on one. Its unit
  # switcher, sd-switch, starts every active target whose unit file changed.
  # This target becomes active only once every backup it pulled in has ended,
  # as a target waits on what it wants, and StopWhenUnneeded stops it then (no
  # unit wants it), so a switch never finds it active. Each backup it lists
  # gets X-SwitchMethod=keep-old from ./timer-keep-old.nix, so a switch lets a
  # running one finish rather than stop it, start it again and wait on it; a
  # changed backup applies from its next run.

  systemd.user.targets.backup-catchup = {
    Unit = {
      Description = "Run every backup whose preconditions are now met";
      StopWhenUnneeded = true;
      Wants = [
        "working-rsyncnet.service"
        "working-pc.service"
        "working-xmg19.service"
        "yapit-rsyncnet.service"
      ];
    };
  };

  # --- uv's and npm's caches ---

  systemd.user.services.stale-caches = {
    Unit.Description = "Clear what nothing used lately from uv's and npm's caches";
    Service = {
      Type = "oneshot";
      # oneshot has no start timeout of its own, and a hung run would make every later firing a silent no-op.
      TimeoutStartSec = "2h";
      Environment = [ "PATH=${staleCachesPath}" ];
      ExecStart = "${dotfiles}/bin/stale-caches --record";
      # Nice ranks a process only inside its own unit; CPUWeight ranks the unit among the others.
      Nice = 19;
      CPUWeight = "idle";
      IOSchedulingClass = "idle";
    };
  };

  systemd.user.timers.stale-caches = {
    Unit.Description = "Clear uv's and npm's caches, weekly";
    Timer = { OnCalendar = "weekly"; Persistent = true; };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- YouTube cookie export → PC ---

  systemd.user.services.youtube-cookies-export = {
    Unit = {
      Description = "Export YouTube cookies from Firefox and push to PC";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${ytCookiePath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = pkgs.writeShellScript "youtube-cookies-export" ''
        set -uo pipefail
        tmp=$(mktemp)
        trap "rm -f $tmp" EXIT
        log() { ${dotfiles}/bin/run-log youtube-cookies-export "$@"; }

        # Seed with Netscape header (yt-dlp reads before writing)
        echo "# Netscape HTTP Cookie File" > "$tmp"

        # Export cookies from Firefox — exit code ignored (video processing may fail)
        yt-dlp --cookies-from-browser firefox \
          --cookies "$tmp" \
          --skip-download "https://www.youtube.com/watch?v=jNQXAC9IVRw" >/dev/null 2>&1 || true

        # Verify cookies were written, then push to PC
        if [ "$(wc -l < "$tmp")" -le 10 ]; then
          echo "Cookie export produced no data" >&2
          log fail --reason "yt-dlp exported no cookies from Firefox"
          exit 1
        fi
        if ! scp -q "$tmp" pc:/home/max/.local/secrets/youtube-cookies.txt; then
          log fail --reason "copying the cookies to pc failed"
          exit 1
        fi
        log ok
      '';
    };
  };

  systemd.user.timers.youtube-cookies-export = {
    Unit.Description = "Weekly YouTube cookie export to PC";
    Timer = {
      OnCalendar = "weekly";
      Persistent = true;
      RandomizedDelaySec = "1h";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Instagram saved posts that need a login ---
  # The posts the logged-out pass found unavailable, requested logged in as the
  # account whose Instagram session max's Firefox holds. From the laptop because
  # that session is used from here: from another IP it looks stolen to Instagram.
  # The ledger and the media stay in pc's store; each run copies the ledger here,
  # and carries back the media it fetched and the ledger lines it appended. The
  # pace is what keeps the account from being locked: a few minutes per post and
  # a small cap per day. The job is finite and mails once nothing is left.

  systemd.user.services.instagram-saves = {
    Unit = {
      Description = "Download saved Instagram posts that need a login, a few a day";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      # 2 is a refused session and 1 a post that will be retried; the script
      # records the refusal itself, and a run that breaks outright exits 3.
      SuccessExitStatus = "1 2";
      Environment = [
        "PATH=${instagramPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = pkgs.writeShellScript "instagram-saves" ''
        set -uo pipefail
        store=data/encrypted/instagram-saves # on pc, from its home
        # Kept until carried: a run killed partway leaves it for the next one to carry first.
        work=${home}/.cache/instagram-saves
        log() { ${dotfiles}/bin/run-log instagram-saves "$@"; }
        # The media before the ledger lines pc lacks, so a line on pc never names a file
        # it lacks; a line is unique by its timestamp, so carrying twice adds nothing.
        carry() {
          [ -e "$work/ledger.tsv" ] || return 0
          rsync -a --ignore-existing --exclude=/ledger.tsv --exclude=/saved.tsv --exclude=/pc-ledger.tsv \
              "$work/" "pc:$store/" &&
            rsync -a "pc:$store/ledger.tsv" "$work/pc-ledger.tsv" &&
            { grep -vxFf "$work/pc-ledger.tsv" "$work/ledger.tsv" || [ $? = 1 ]; } |
              ssh pc "cat >> $store/ledger.tsv" &&
            rm -rf "$work"
        }

        ssh -o BatchMode=yes pc mountpoint -q data/encrypted
        case $? in
          0) ;;
          255) log skip --reason "pc is not reachable"; exit 0 ;;
          *) log skip --reason "pc's ~/data/encrypted is not mounted"; exit 0 ;;
        esac
        if ! carry; then
          log fail --reason "carrying an earlier run's downloads in $work to pc:$store failed"; exit 3
        fi
        mkdir -p "$work"
        if ! rsync -a "pc:$store/saved.tsv" "pc:$store/ledger.tsv" "$work/"; then
          log fail --reason "copying the ledger from pc:$store failed"; exit 3
        fi

        ${secrets}/scripts/instagram-saves fetch "$work/saved.tsv" --dest "$work" --record \
          --logged-in ${home}/.mozilla/firefox/default --limit 60 --pause 180 360
        status=$?

        if ! carry; then
          log fail --reason "carrying this run's downloads to pc:$store failed; the next run carries them from $work"
          exit 3
        fi
        exit "$status"
      '';
    };
  };

  systemd.user.timers.instagram-saves = {
    Unit.Description = "Daily batch of the logged-in saved-post download";
    Timer = {
      OnCalendar = "*-*-* 10:00";
      Persistent = true;
      RandomizedDelaySec = "2h";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Talks playlist → library ---

  # `yoink playlist` (bin/yoink) hands each new video to yoink, which needs with-secrets, uv,
  # ffmpeg and claude; the wrapper in .nix-profile picks claude's login (see ownLogin).
  # ssh reaches pc, where the download goes when YouTube refuses the VPN's address.
  systemd.user.services.yoink-playlist = {
    Unit = {
      Description = "Yoink new videos of the talks playlist into the library";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      Nice = 10; # decoding a long video should not be felt at the keyboard
      TimeoutStartSec = "12h";
      Environment = [
        "PATH=${home}/.nix-profile/bin:${home}/bin:${home}/.claude/local:${home}/.local/bin:/usr/local/bin:/usr/bin:/bin"
        ownLogin
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/bin/yoink playlist ${secrets}/backup/yoink-playlists.txt --record";
    };
  };

  systemd.user.timers.yoink-playlist = {
    Unit.Description = "Daily yoink of the talks playlist";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "30m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  systemd.user.services.yapit-health-report = {
    Unit = {
      Description = "Yapit weekly health report";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      WorkingDirectory = "${home}/repos/code/yapit-tts/yapit";
      # ${home}/bin for run-log and alert-send: the script records each run and
      # mails what needs a person with them. mx/bin for model-runs, which the
      # analysis agent runs under.
      Environment = [ "PATH=${home}/.nix-profile/bin:${home}/bin:${home}/repos/github/MaxWolf-01/agents/mx/bin:${home}/.claude/local:${home}/.local/bin:/usr/local/bin:/usr/bin:/bin" ownLogin ];
      ExecStart = "${home}/repos/code/yapit-tts/yapit/scripts/report.sh";
    };
  };

  systemd.user.timers.yapit-health-report = {
    Unit.Description = "Yapit health report (Monday 10pm, weekly)";
    Timer = {
      OnCalendar = "Mon *-*-* 22:00:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Retros ---
  # mx's retros, run from the agents repo's checkout and checked every night: the workflow retro,
  # of the agents repo and every Claude Code session, then the repo retro of each repo on
  # ./repo-retros, one after another, each only when `retro --help`'s --after-merges says it is due.
  # `workflow-retro --help`, in mx's services/, says what each records. Persistent: a laptop asleep at 02:00 checks on
  # waking. The repo retros wait for the workflow retro to end.
  # Both are oneshots, which have no start timeout by default, so a wedged run would leave the unit
  # activating and every later night a silent no-op. On TERM the retro gives its stage a minute to
  # end and then logs. The default 90s stop timeout would cut that short and lose the job run log
  # line, hence 3min.

  systemd.user.services.workflow-retro = {
    Unit = {
      Description = "Workflow retro, when it is due";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "12h"; # a real run takes an hour or two
      TimeoutStopSec = "3min";
      Environment = retroEnv;
      ExecStart = "${agents}/mx/services/workflow-retro --run-log ${dotfiles}/bin/run-log ${agents}${placed}";
    };
  };

  systemd.user.timers.workflow-retro = {
    Unit.Description = "Workflow retro check (nightly 02:00)";
    Timer = {
      OnCalendar = "*-*-* 02:00:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # The weekly flake lock bump: bin/update-review builds every host with it and
  # has Claude rate it; the update dot shows the rating, and max applies it.
  # nix from the system profile, the claude wrapper from ~/.nix-profile (ownLogin),
  # model-runs from mx/bin, which the review runs through, and the ssh agent for fetching master from GitHub.
  systemd.user.services.update-review = {
    Unit = {
      Description = "Bump the flake lock, build every host, and review it";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "6h"; # every host's system builds twice, NVIDIA modules included
      Nice = 10;
      Environment = [
        "PATH=${home}/.nix-profile/bin:${home}/repos/github/MaxWolf-01/agents/mx/bin:${home}/.local/bin:/nix/var/nix/profiles/default/bin:/run/current-system/sw/bin:/usr/bin:/bin"
        "SSH_AUTH_SOCK=${sshAuthSock}"
        ownLogin
      ];
      ExecStart = "${dotfiles}/bin/update-review run";
    };
  };

  systemd.user.timers.update-review = {
    Unit.Description = "Flake lock bump and review (Saturdays 03:00)";
    Timer = {
      OnCalendar = "Sat *-*-* 03:00:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # What the agents' hours were for: Sonnet sorts a sample (`sort-purposes --help`), here because this host holds every
  # machine's transcripts (sessionCopies.workerHosts). The hub's homepage starts the same unit at a press, and systemd
  # starts no unit twice at once.
  systemd.user.services.sort-purposes = {
    Unit = {
      Description = "Sort a sample of the agents' hours by purpose";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "30min"; # a oneshot has none of its own, and a hung one would hold the button
      Nice = 10;
      Environment = [
        "PATH=${home}/.nix-profile/bin:${home}/repos/github/MaxWolf-01/agents/mx/bin:${home}/.local/bin:/run/current-system/sw/bin:/usr/bin:/bin"
        ownLogin
      ];
      ExecStart = "${dotfiles}/bin/sort-purposes --record";
    };
  };

  systemd.user.timers.sort-purposes = {
    Unit.Description = "Sort a sample of the agents' hours by purpose (Mondays 06:00)";
    Timer = {
      OnCalendar = "Mon *-*-* 06:00:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  systemd.user.services.repo-retros = {
    Unit = {
      Description = "Repo retros, each when it is due";
      After = [ "network-online.target" "workflow-retro.service" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      TimeoutStartSec = "${toString ((if placeRetros then 4 else 2) * builtins.length repoRetros)}h"; # up to two hours a repo, and two more waiting for a worker host
      TimeoutStopSec = "3min";
      Environment = retroEnv;
      ExecStart = "${agents}/mx/services/workflow-retro --run-log ${dotfiles}/bin/run-log --repos ${dotfiles}/nix/home/repo-retros ${agents}${placed}";
    };
  };

  systemd.user.timers.repo-retros = {
    Unit.Description = "Repo retro checks (nightly 02:00)";
    Timer = {
      OnCalendar = "*-*-* 02:00:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- GitHub repo mirror (clone missing, fetch existing) ---
  # A local backup, so it does not prune: a branch deleted on GitHub survives here.

  systemd.user.services.github-mirror = {
    Unit = {
      Description = "Mirror GitHub repos (clone missing, fetch existing)";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${mirrorPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/bin/github-mirror";
    };
  };

  systemd.user.timers.github-mirror = {
    Unit.Description = "Daily GitHub repo mirror";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "30m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Browsing archive: append new Firefox visits ---

  systemd.user.services.browsing-archive = {
    Unit.Description = "Append new Firefox visits to the browsing archive";
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${home}/.nix-profile/bin:${home}/.local/bin:/usr/bin:/bin" ];
      ExecStart = "${secrets}/scripts/browsing-archive --record";
    };
  };

  systemd.user.timers.browsing-archive = {
    Unit.Description = "Browsing archive collection (every 30 min)";
    Timer = {
      OnCalendar = "*:00/30";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Brave history → its own archive, before Brave expires it (90 days) ---

  systemd.user.services.brave-archive = {
    Unit.Description = "Append new Brave visits to the Brave archive";
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${uvScriptPath}" ];
      ExecStart = "${secrets}/scripts/brave-archive --record";
      # oneshot has no start timeout of its own; a hung run would leave every later
      # firing a silent no-op.
      TimeoutStartSec = "10min";
    };
  };

  systemd.user.timers.brave-archive = {
    Unit.Description = "Brave archive collection (hourly)";
    Timer = {
      # Twenty to: the other hourly uv jobs have the hour, ten and twenty past and
      # quarter to, and each resolves a uv environment on a laptop that has just
      # woken up.
      OnCalendar = "*:40:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Commits from local git history → the lifelog record ---

  systemd.user.services.git-commits-collect = {
    Unit.Description = "Record max's new commits from every local checkout";
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${gitCommitsPath}" ];
      ExecStart = "${secrets}/scripts/git-commits-collect --record";
      # A first or --full run reads every history, about a minute.
      TimeoutStartSec = "10min";
      # Nothing waits on the record within the hour, and it competes with
      # whatever max is doing.
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  systemd.user.timers.git-commits-collect = {
    Unit.Description = "Commits collection (hourly)";
    Timer = {
      # Quarter to: the backups dashboard has the hour and brave-archive twenty to,
      # and each resolves a uv environment on a laptop that has just woken up.
      OnCalendar = "*:45:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Calendars → the lifelog record ---
  # What it reads and records: secrets/scripts/calendar-collect --help. with-secrets
  # puts the three feeds' addresses into its environment; the collector decrypts the
  # service account's key itself.

  systemd.user.services.calendar-collect = {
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

  systemd.user.timers.calendar-collect = {
    Unit.Description = "Calendars collection (every 3 hours)";
    Timer = {
      # Ten to: the hourly uv jobs have the hour, ten and twenty past, twenty to
      # and quarter to, and each resolves a uv environment on a laptop that has
      # just woken up.
      OnCalendar = "00/3:50:00";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- KUSSS and Moodle → the lifelog record ---
  # What it reads, records and counts as a failed run: secrets/scripts/jku-collect --help.

  systemd.user.services.jku-collect = {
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

  systemd.user.timers.jku-collect = {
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

  systemd.user.services.erste-collect = {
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

  systemd.user.timers.erste-collect = {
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

  systemd.user.services.google-health-collect = {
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
      # the laptop was off for weeks reads every day since, some minutes more.
      TimeoutStartSec = "1h";
      Nice = 10;
    };
  };

  systemd.user.timers.google-health-collect = {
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

  systemd.user.services.browsing-dash = {
    Unit = {
      Description = "Live browsing-time dashboard";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      # uv via nix-profile; tailscale is the Ubuntu system package in /usr/bin
      Environment = [ "PATH=${home}/.nix-profile/bin:${home}/.local/bin:/usr/bin:/bin" ];
      ExecStart = "${secrets}/scripts/browsing-dash";
      Restart = "on-failure";
      RestartSec = "30s";
    };
    Install.WantedBy = [ "default.target" ];
  };

  # --- YouTube watch history → browsing archive ---

  systemd.user.services.yt-watch-collect = {
    Unit = {
      Description = "Append YouTube watch history to the browsing archive";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${home}/.nix-profile/bin:${home}/.local/bin:/usr/bin:/bin" ];
      ExecStart = "${secrets}/scripts/yt-watch-collect --record";
    };
  };

  systemd.user.timers.yt-watch-collect = {
    Unit.Description = "Daily YouTube watch history collection";
    Timer = {
      OnCalendar = "*-*-* 12:30:00";
      Persistent = true;
      RandomizedDelaySec = "10m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- WakaTime heartbeats → ~/data/wakatime ---
  # The local copy of every heartbeat; why it exists is in bin/wakatime-sync.
  # Early morning so the day just ended is complete, and the run re-fetches the
  # last three days for heartbeats plugins delivered late.

  systemd.user.services.wakatime-sync = {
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

  systemd.user.timers.wakatime-sync = {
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

  systemd.user.services.proton-mail-mirror = {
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

  systemd.user.timers.proton-mail-mirror = {
    Unit.Description = "Proton mail mirror (every 15 min)";
    Timer = {
      OnCalendar = "*:07/15";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- WhatsApp backup → ~/data/whatsapp ---
  # The phone's newest full backup and the daily increments since, decrypted and
  # merged on the laptop, for whatsapp-chat and lifelog's whatsapp view; jarvis-sync
  # ships it. What a run does: `whatsapp-chat --help`.
  # Hourly, ahead of jarvis-sync's :05: WhatsApp backs up once a day, and a run with
  # nothing new copies and writes nothing.

  systemd.user.services.whatsapp-mirror = {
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

  systemd.user.timers.whatsapp-mirror = {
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

  systemd.user.services.phone-usage-collect = {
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

  systemd.user.timers.phone-usage-collect = {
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

  systemd.user.services.locations-collect = {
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

  systemd.user.timers.locations-collect = {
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

  systemd.user.services.qingping-pull = {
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
      ExecStart = "${secrets}/scripts/qingping-pull --record";
      # A hung oneshot would make every later firing a silent no-op.
      TimeoutStartSec = "10min";
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  systemd.user.timers.qingping-pull = {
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

  systemd.user.services.officebuddy-invoice = {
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

  systemd.user.timers.officebuddy-invoice = {
    Unit.Description = "Daily Officebuddy invoice check";
    Timer = {
      OnCalendar = "*-*-* 10:20:00";
      Persistent = true;
      RandomizedDelaySec = "10m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Slack → ~/work/helferline/slack ---
  # The local copy of the helferline workspace; why it exists is in
  # bin/slack-archive. Noon, when the laptop is usually up, so Persistent rarely
  # has to catch a run up after a suspend.

  systemd.user.services.slack-archive = {
    Unit = {
      Description = "Add new Slack messages to the local archive";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
      OnSuccess = [ "slack-archive-push.service" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${slackPath}" ];
      ExecStart = "${dotfiles}/bin/slack-archive sync --record";
      # oneshot has no start timeout of its own; a sync that hangs would leave
      # every later firing a silent no-op. A first full archive took 8 minutes.
      TimeoutStartSec = "1h";
    };
  };

  systemd.user.timers.slack-archive = {
    Unit.Description = "Daily Slack archive sync";
    Timer = {
      OnCalendar = "*-*-* 12:00:00";
      Persistent = true;
      RandomizedDelaySec = "10m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Slack archive → PC ---
  # pc reads a copy rather than syncing its own: slackdump takes any cgroup-v2
  # host for a container and then keys its stored login on the hostname, so a
  # login copied from here never opens on pc. Started by each successful sync,
  # when nothing writes the archive, so the database and its WAL travel as one.

  systemd.user.services.slack-archive-push = {
    Unit = {
      Description = "Copy the Slack archive to pc";
      # timer-keep-old.nix covers only units a timer starts directly.
      X-SwitchMethod = "keep-old";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${slackPushPath}"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = pkgs.writeShellScript "slack-archive-push" ''
        set -euo pipefail
        src=${home}/work/helferline/slack
        # --delete against a missing or empty archive would empty pc's copy.
        if [ ! -s "$src/slackdump.sqlite" ]; then
          echo "slack-archive-push: no archive at $src" >&2
          exit 1
        fi
        rsync -a --delete "$src/" pc:work/helferline/slack/
      '';
      # oneshot has no start timeout of its own; a push hung on a dead link
      # would hold every later one back.
      TimeoutStartSec = "1h";
    };
  };

  # --- Documents → jarvis (read-only mirror for the agent) ---

  systemd.user.services.jarvis-sync = {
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
      ];
      ExecStart = "${secrets}/scripts/jarvis-sync --record";
    };
  };

  systemd.user.timers.jarvis-sync = {
    Unit.Description = "jarvis sync (every 30 min, offset 5 min behind browsing-archive)";
    Timer = {
      OnCalendar = "*:05/30";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Jarvis → hypervisor ---
  # Jarvis's machine cannot open a connection to the laptop, so he leaves the
  # hypervisor's messages in an outbox there, and this pulls them into the
  # hypervisor's inbox. While the laptop sleeps, they wait there.

  systemd.user.services.hv-fetch = {
    Unit = {
      Description = "Bring Jarvis's messages into the hypervisor's inbox";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${hvFetchPath}" ];
      ExecStart = "${home}/repos/github/MaxWolf-01/agents/hypervisor/hv fetch";
      TimeoutStartSec = "2min";
    };
  };

  systemd.user.timers.hv-fetch = {
    Unit.Description = "Jarvis's messages to the hypervisor (every 5 min)";
    Timer.OnCalendar = "*:0/5";
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Idle session prompt caches ---
  # Keeps the prompt cache of idle sessions alive (`idle-caches --help`). Each
  # renewal runs in its session's own environment (which already holds the
  # claude wrapper, claude and what model-runs needs) with
  # CLAUDE_ACCOUNT_SWITCH=keep, so it stays on the login its session started on
  # whatever `clawd use` switched new sessions to (nix/home/claude-token.sh).
  # No run-log: `idle-caches show` reports when passes stop running.

  systemd.user.services.idle-caches = {
    Unit = {
      Description = "Keep the prompt cache of idle sessions alive";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      # Renewals run one after another, and a oneshot has no start timeout by
      # default, so a wedged pass would otherwise leave every later firing a
      # silent no-op.
      TimeoutStartSec = "30min";
      Environment = [ "PATH=${uvScriptPath}" ];
      ExecStart = "${agents}/mx/bin/idle-caches renew --env CLAUDE_ACCOUNT_SWITCH=keep";
    };
  };

  systemd.user.timers.idle-caches = {
    Unit.Description = "Renew idle session prompt caches (every 5 min)";
    Timer = {
      OnCalendar = "*:0/5";
      AccuracySec = "10s";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Overdue watchdog ---
  # The only scheduled alerter; what it watches and why is in bin/overdue-check.
  # The offset makes pc alert first and this host stay quiet, so a healthy setup
  # notifies once. /usr/bin for journalctl: this host's own, not a nix build, so
  # it reads a journal written by the same systemd that wrote it. uv runs
  # mx's `hosts`, which says which host runs each backup.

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
        "PATH=${backupPath}:${lib.makeBinPath [ pkgs.uv ]}:/usr/bin:/bin"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${dotfiles}/bin/overdue-check --extra-days 7";
    };
  };

  systemd.user.timers.overdue-check = {
    Unit.Description = "Daily overdue check (7d behind pc's)";
    Timer = {
      OnCalendar = "*-*-* 09:30:00";
      Persistent = true;
      RandomizedDelaySec = "15m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Dashboards ---
  # A topic dashboard is one collector script writing one real file into
  # ~/Documents — real, because firejailed Firefox sees that directory and a
  # symlink into ~/.dotfiles dangles inside the jail. --record is what tells the
  # collector to log the run, so only these timed runs reach the watchdog.
  # openssh to read pc's run logs, /usr/bin for this host's own journalctl, jq
  # because bin/run-log builds its line with it.

  systemd.user.services.dashboard-backups = {
    Unit = {
      Description = "Rebuild the backups dashboard from the run logs";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${dashboardPath}:/usr/bin:/bin"
        "SSH_AUTH_SOCK=${sshAuthSock}"
      ];
      ExecStart = "${secrets}/scripts/dashboard-backups --record";
      # oneshot has no start timeout of its own; a wedged ssh would otherwise
      # leave the unit activating forever and every later firing a silent no-op.
      TimeoutStartSec = "10min";
    };
  };

  systemd.user.timers.dashboard-backups = {
    Unit.Description = "Hourly backups dashboard refresh";
    Timer = {
      OnCalendar = "hourly";
      Persistent = true;
      RandomizedDelaySec = "5m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # This one collects from no other host, unlike the backups dashboard: zephylux
  # is the only machine with the DNS archive and a Mullvad exit node, so there
  # is nothing to reach over ssh. /usr/bin for tailscale, the Ubuntu system
  # package, which it asks for the node egress currently goes through.

  systemd.user.services.dashboard-dns-vpn = {
    Unit = {
      Description = "Rebuild the dns/vpn dashboard from the archive and the run logs";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${uvScriptPath}:/usr/bin:/bin" ];
      ExecStart = "${secrets}/scripts/dashboard-dns-vpn --record";
      TimeoutStartSec = "10min";
    };
  };

  systemd.user.timers.dashboard-dns-vpn = {
    Unit.Description = "Hourly dns/vpn dashboard refresh";
    Timer = {
      # Ten past, not on the hour: the backups dashboard already runs then, and
      # both resolve a uv environment on a laptop that has just woken up.
      OnCalendar = "*:10:00";
      Persistent = true;
      RandomizedDelaySec = "5m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # Reads only files under ~/logs — the reports the yapit units save and the run
  # logs they keep — so it needs neither the network nor anything from /usr/bin.

  systemd.user.services.dashboard-yapit = {
    Unit.Description = "Rebuild the yapit dashboard from the saved reports and the run logs";
    Service = {
      Type = "oneshot";
      Environment = [ "PATH=${uvScriptPath}" ];
      ExecStart = "${secrets}/scripts/dashboard-yapit --record";
      TimeoutStartSec = "10min";
    };
  };

  systemd.user.timers.dashboard-yapit = {
    Unit.Description = "Hourly yapit dashboard refresh";
    Timer = {
      # Twenty past: the other two collectors have the hour and ten past it.
      OnCalendar = "*:20:00";
      Persistent = true;
      RandomizedDelaySec = "5m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # The odd one out: it reports on no job, only on when this machine was in use.
  # It re-reads lifelog's views over every source in full, so it runs once a day
  # rather than hourly. The page is a record of years; the last hour of it is not
  # what anyone opens it for, and `systemctl --user start` covers wanting today.

  systemd.user.services.dashboard-activity = {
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

  systemd.user.timers.dashboard-activity = {
    Unit.Description = "Daily activity dashboard refresh";
    Timer = {
      # Late morning: yesterday is complete by then, and the laptop is usually up,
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

  systemd.user.services.dashboard-finance = {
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

  systemd.user.timers.dashboard-finance = {
    Unit.Description = "Finance dashboard refresh (twice a day)";
    Timer = {
      OnCalendar = "09,21:20:00";
      Persistent = true;
      RandomizedDelaySec = "10m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Host recorder ---
  # Runs continuously rather than on a timer: the point is the seconds before a
  # hang or a hard power cut, which a timer's granularity would miss.

  systemd.user.services.host-recorder = {
    Unit.Description = "Record memory, CPU and sensors to CSV";
    Service = {
      Environment = [ "PATH=${recorderPath}" ];
      ExecStart = "${dotfiles}/bin/host-recorder";
      Restart = "always";
      RestartSec = 10;
      Nice = 19;
    };
    Install.WantedBy = [ "default.target" ];
  };

  # The sessions the hub lists as closed unexpectedly. It looks for this unit by its name.
  systemd.user.services.killed-sessions = {
    Unit.Description = "Write down each session that closed unexpectedly";
    Service = {
      ExecStart = "${agents}/mx/services/killed-sessions";
      Environment = [ "PATH=${lib.makeBinPath [ pkgs.python3 pkgs.coreutils ]}:/usr/bin:/bin" ]; # journalctl is Ubuntu's
      Restart = "always";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };

  # A dGPU whose firmware dies on a wake makes every suspend and hibernate hang
  # (docs/zephyrus.md, Traps). The kernel logs it; this tells max to reboot.
  systemd.user.services.dgpu-wedge-watch = {
    Unit.Description = "Tell max when the dGPU has died";
    Service.Environment = "PATH=${home}/.nix-profile/bin:/usr/bin:/bin"; # sops, curl for alert-send
    Service.ExecStart = pkgs.writeShellScript "dgpu-wedge-watch" ''
      read -r line < <(/usr/bin/journalctl -k -b -f -n all -o cat |
        ${pkgs.gnugrep}/bin/grep --line-buffered -m1 -E \
          'GPU may be in a bad state|NVRM: Xid \(PCI:[^)]*\): (119|154),') || exit 1
      msg="Save your work, run 'sudo nvidia-bug-report.sh' and keep the file, then reboot.
Don't hibernate or suspend until then. The kernel logged: $line"
      ${pkgs.libnotify}/bin/notify-send -u critical "The dGPU has died" "$msg"
      ${dotfiles}/bin/alert-send "$(uname -n): the dGPU has died" <<<"$msg"
    '';
    Install.WantedBy = [ "default.target" ];
  };

  # GNOME's own low-battery warning says neither that the laptop hibernates
  # itself at UPower's action level nor when (docs/zephyrus.md, Battery).
  systemd.user.services.battery-hibernate-warning = {
    Unit.Description = "Warn at the low battery level when the laptop will hibernate";
    Service.Environment = "PATH=${pkgs.glib.bin}/bin:${pkgs.libnotify}/bin:/usr/bin:/bin"; # busctl is Ubuntu's
    Service.ExecStart = "${dotfiles}/bin/battery-hibernate-warning";
    # Also retries a missing UPower config until `./setup critical_battery` writes it.
    Service.Restart = "on-failure";
    Service.RestartSec = 60;
    Install.WantedBy = [ "default.target" ];
  };

  systemd.user.services.close-on-battery = {
    Unit.Description = "Close the laptop for agents' work as it goes on battery";
    Service.Environment = "PATH=${pkgs.glib.bin}/bin:${home}/.nix-profile/bin:/usr/bin:/bin"; # room, and the uv it runs by
    Service.ExecStart = "${dotfiles}/bin/close-on-battery";
    Service.Restart = "always";
    Service.RestartSec = 5;
    Install.WantedBy = [ "default.target" ];
  };

  # --- Tailnet Lock: keep Mullvad exit nodes signed ---
  # A user timer suffices here: zephylux grants max the tailscale operator role,
  # which carries the write access `lock sign` needs. pc's equivalent is a system
  # service running as max, in nix/nixos/pc/tailnet-lock.nix.

  systemd.user.services.tailnet-lock-sign = {
    Unit = {
      Description = "Sign Mullvad exit nodes locked out by Tailnet Lock";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      # tailscale is the Ubuntu system package in /usr/bin
      Environment = [ "PATH=${lockSignPath}:/usr/bin:/bin" ];
      ExecStart = "${dotfiles}/bin/tailnet-lock-sign";
    };
  };

  systemd.user.timers.tailnet-lock-sign = {
    Unit.Description = "Periodic Tailnet Lock signing of Mullvad exit nodes";
    Timer = {
      OnBootSec = "2m";
      OnUnitActiveSec = "15m";
      RandomizedDelaySec = "1m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # --- Exit-node watcher ---
  # Cloudflare blocks some Mullvad IPs for Chrome-family clients (Vesktop, any
  # Electron app), invisibly to Tailscale's own failover; and a pinned exit
  # node has no native failover at all. Runs continuously rather than on a
  # timer, reacting to tailscaled's event bus. What it watches and when it
  # acts: `vpn watch --help`.

  systemd.user.services.vpn-watch = {
    Unit = {
      Description = "Keep the Mullvad exit node working: move off a node Cloudflare blocks or that dies";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      # tailscale is the Ubuntu system package in /usr/bin. Unbuffered, or the
      # watcher's lines reach the journal only when a buffer fills.
      Environment = [ "PATH=${uvScriptPath}:/usr/bin:/bin" "PYTHONUNBUFFERED=1" ];
      ExecStart = "${dotfiles}/bin/vpn watch";
      # The state the watcher publishes goes with it, so the top-bar dot shows a
      # watcher that stopped, crashed included, instead of the state it last
      # wrote. Its request socket goes too, so nothing is left behind in %t.
      ExecStopPost = "${pkgs.coreutils}/bin/rm -f %t/vpn-state.json %t/vpn.sock";
      Restart = "on-failure";
      RestartSec = "30s";
    };
    Install.WantedBy = [ "default.target" ];
  };

  # --- DNS audit ---

  systemd.user.services.dns-audit = {
    Unit = {
      Description = "Classify refused DNS lookups and record what is blocked";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      # ${home}/bin for dns-blocked, which dns-audit shells out to
      Environment = [ "PATH=${uvScriptPath}:${home}/bin:/usr/bin:/bin" ];
      ExecStart = "${secrets}/scripts/dns-audit";
      # oneshot defaults to no timeout; without this a wedged run leaves the
      # unit activating forever and every later firing is a silent no-op.
      TimeoutStartSec = "30min";
    };
  };

  systemd.user.timers.dns-audit = {
    Unit.Description = "Daily DNS blocklist audit";
    Timer = {
      OnCalendar = "daily";
      Persistent = true;
      RandomizedDelaySec = "30m";
    };
    Install.WantedBy = [ "timers.target" ];
  };

}
