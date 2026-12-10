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
# launch while the app runs would take the running app's files with it. The
# trees stay in /var/tmp, where systemd-tmpfiles deletes files unread for 30
# days (Ubuntu's default): whole trees of replaced versions, and in the current
# one the files the app never loaded. The next launch unpacks what is missing.
# A running app that later needs such a file fails; under the unit,
# Restart=on-failure brings it back.
#
# TMPDIR: /tmp is tmpfs here, so the default would hold the unpacked tree in RAM.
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
# X-SwitchMethod: a switch leaves the running app alone rather than restart it
# mid-dictation. A changed unit applies at the next start.
{ config, lib, pkgs, ... }:
let
  appImage = "${config.home.homeDirectory}/applications/VibeTyper.AppImage";
  environment = [
    "APPIMAGE_EXTRACT_AND_RUN=1"
    "NO_CLEANUP=1"
    "TMPDIR=/var/tmp"
  ];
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
}
