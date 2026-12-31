# VibeTyper — dictation app, shipped as an AppImage, self-updating.
#
# APPIMAGE_EXTRACT_AND_RUN makes the AppImage runtime unpack its squashfs payload
# to a directory instead of mounting it over FUSE. The mount is why suspend used
# to fail: the app runs its code straight off that mount, the kernel
# freezes processes in an arbitrary order before sleep, and a thread that page
# faults on its own code after the FUSE server is frozen waits for a reply that
# cannot come. The kernel gives up on the whole suspend after 20 seconds. This
# blocked roughly half of all suspend attempts, on six days out of eleven.
# The flag is undocumented in --appimage-help but present in the runtime.
#
# NO_CLEANUP: every copy of one AppImage version unpacks into the same directory,
# named after the file's hash, and without this flag deletes it on exit. A second
# launch while the app runs would take the running app's files with it.
#
# TMPDIR is where the runtime unpacks, under appimage_extracted_<md5 of the file>,
# and the only setting that moves it; the app inherits it too. The tree (~300 MB)
# lives in ~/.cache, which holds what an app can rebuild and which the backups
# skip. Not /tmp, a tmpfs here that would hold it in RAM, nor /var/tmp, whose
# daily clean deletes files the running app has not read for 30 days, so the app
# crashes when it later needs one. Nothing deletes from ~/.cache, so the unit
# removes the trees of replaced versions before it starts the app, a copy
# launched from the grid still running an old version included.
# The naming: https://github.com/AppImage/type2-runtime/blob/main/src/runtime/runtime.c
# (search appimage_extracted_).
#
# Startup lives here, not in ~/.config/autostart: the app rewrites its own
# .desktop file whenever its "start on login" setting changes, which would drop
# the environment above. Leave that setting off in the app.
#
# The app grid entry is the app's own: the app rewrites it about a second after
# every start, with an Exec line that lacks the environment above. The
# vibe-typer-entry path unit puts the environment back each time the file
# changes, so a launch from the grid with the unit down still unpacks. Launched
# while the unit runs, that copy only brings the running app's window forward
# and quits.
#
# The app holds its last 1,000 recordings and deletes the oldest with each new
# one. The vibe-typer-keep path unit runs at each change of the app's list and
# keeps every recording and transcript in ~/Documents/dictation/vibe-typer. A
# kept recording is a hard link, so it takes no space of its own while the app
# still has it. Each run writes its job run log line, which the overdue watchdog
# reads (docs/monitoring.md).
#
# X-SwitchMethod: a switch leaves the running app alone rather than restart it
# mid-dictation. A changed unit applies at the next start.
{ config, lib, pkgs, ... }:
let
  appImage = "${config.home.homeDirectory}/applications/VibeTyper.AppImage";
  unpacked = "${config.xdg.cacheHome}/vibe-typer";
  environment = [
    "APPIMAGE_EXTRACT_AND_RUN=1"
    "NO_CLEANUP=1"
    "TMPDIR=${unpacked}"
  ];
  # $1 the AppImage, $2 the directory it unpacks into.
  pruneTrees = pkgs.writeShellScript "vibe-typer-prune" ''
    set -eu
    current=appimage_extracted_$(${pkgs.coreutils}/bin/md5sum <"$1" | ${pkgs.coreutils}/bin/cut -d' ' -f1)
    [ -d "$2" ] || exit 0
    ${pkgs.findutils}/bin/find "$2" -mindepth 1 -maxdepth 1 -type d -name 'appimage_extracted_*' \
      ! -name "$current" -exec ${pkgs.coreutils}/bin/rm -rf {} +
  '';
  appData = "${config.xdg.configHome}/vibe-typer";
  # $1 the app's directory, $2 the archive.
  # What the archive has is skipped without a look at the app's copy, which the app may be deleting right then.
  keep = pkgs.writeShellScript "vibe-typer-keep" ''
    set -uo pipefail
    said=$(
      set -e
      exec 2>&1
      shopt -s nullglob
      ${pkgs.coreutils}/bin/mkdir -p "$2/recordings"
      ${pkgs.coreutils}/bin/touch "$2/history.jsonl"
      for wav in "$1"/recordings/*.wav; do
        [ -e "$2/recordings/''${wav##*/}" ] ||
          ${pkgs.coreutils}/bin/ln "$wav" "$2/recordings/" 2>/dev/null ||
          ${pkgs.coreutils}/bin/cp "$wav" "$2/recordings/"
      done
      # Of two entries with one ts, unique_by keeps the first it read: the app's.
      ${pkgs.jq}/bin/jq -sc '.[0] + .[1:] | unique_by(.ts)[]' \
        "$1/history.json" "$2/history.jsonl" >"$2/.history.part"
      ${pkgs.coreutils}/bin/mv "$2/.history.part" "$2/history.jsonl"
      # Last, so that a run it fails has kept everything there was.
      newest=$(${pkgs.jq}/bin/jq -r 'map(select(.audioFile)) | max_by(.ts).audioFile // empty' "$1/history.json")
      if [ -n "$newest" ] && [ ! -e "$2/recordings/$newest.wav" ]; then
        echo "$newest, the newest recording in $1/history.json, is not in $2/recordings: does the app store its recordings elsewhere than $1/recordings?"
        exit 1
      fi
    )
    status=$?
    log() { ${config.home.homeDirectory}/.dotfiles/bin/run-log vibe-typer-keep "$@"; }
    if [ "$status" -ne 0 ]; then
      echo "$said" >&2
      log fail --reason "''${said:-it ended with status $status and said nothing}"
      exit "$status"
    fi
    log ok
  '';
  entry = "${config.home.homeDirectory}/.local/share/applications/com.vibetyper.app.desktop";
  exec = "Exec=env ${lib.concatStringsSep " " environment} ${appImage}";
  # Writes only when the line differs: a write is itself a change the path unit sees.
  patchEntry = pkgs.writeShellScript "vibe-typer-entry" ''
    [ -f "${entry}" ] || exit 0
    ${pkgs.gnugrep}/bin/grep -qxF '${exec}' "${entry}" && exit 0
    ${pkgs.gnused}/bin/sed -i 's|^Exec=.*|${exec}|' "${entry}"
  '';
in
{
  systemd.user.services.vibe-typer = {
    Unit = {
      Description = "VibeTyper dictation";
      PartOf = [ "graphical-session.target" ];
      After = [ "graphical-session.target" ];
      X-SwitchMethod = "keep-old";
    };
    Service = {
      Environment = environment;
      ExecStartPre = "${pruneTrees} ${appImage} ${unpacked}";
      ExecStart = "${appImage} --autostart";
      Restart = "on-failure";
      RestartSec = 5;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };

  systemd.user.paths.vibe-typer-entry = {
    Unit.Description = "Put the unpack environment into VibeTyper's own app grid entry";
    Path.PathChanged = entry;
    Install.WantedBy = [ "paths.target" ];
  };

  systemd.user.services.vibe-typer-entry = {
    Unit.Description = "Put the unpack environment into VibeTyper's own app grid entry";
    Service = {
      Type = "oneshot";
      ExecStart = "${patchEntry}";
    };
  };

  systemd.user.paths.vibe-typer-keep = {
    Unit.Description = "Keep every VibeTyper recording and transcript";
    Path.PathChanged = "${appData}/history.json";
    Install.WantedBy = [ "paths.target" ];
  };

  systemd.user.services.vibe-typer-keep = {
    Unit = {
      Description = "Keep every VibeTyper recording and transcript";
      # Past the default limit, 5 starts in 10 s, the path unit fails too and
      # nothing is kept until the next login.
      StartLimitIntervalSec = 0;
    };
    Service = {
      Type = "oneshot";
      # For bin/run-log: the script names its own tools by store path.
      Environment = [ "PATH=${lib.makeBinPath (with pkgs; [ bash coreutils jq ])}" ];
      ExecStart = "${keep} ${appData} ${config.home.homeDirectory}/Documents/dictation/vibe-typer";
    };
  };
}
