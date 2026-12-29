{ config, pkgs, lib, ... }:
let
  hostSlots = import ../../host-slots {
    inherit pkgs lib;
    slots = 4;
    dir = "\${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/host-slots";
  };
in
{
  home.username = "max";
  home.homeDirectory = "/home/max";
  home.stateVersion = "26.05";

  home.sessionVariables.SOPS_AGE_KEY_FILE = "${config.home.homeDirectory}/.local/secrets/age-key.txt";

  # The drain runs on pc; its commands here run there (`drain --help`).
  xdg.configFile."drain/host".text = "pc\n";

  # A monitor on a dGPU port gets its frames copied from the iGPU. mutter's
  # default copy has the iGPU write into a buffer in NVIDIA's video memory,
  # which the open driver cannot share, and gnome-shell aborts on the first
  # frame after a hotplug. This makes mutter read each frame back on the CPU
  # instead; it leaves the iGPU's own monitors alone. Read at gnome-shell's
  # start, so it takes effect at the next login.
  # ../../../agent/tickets/hdmi-hotplug-crashes-gnome-shell.md
  home.sessionVariables.MUTTER_DEBUG_MULTI_GPU_FORCE_COPY_MODE = "primary-gpu-cpu";

  # GTK 4's default Vulkan renderer stops drawing a long-lived window after the
  # monitors change: the window goes fully transparent, only its outline left,
  # its journal ending on VK_SUBOPTIMAL_KHR (gnome-text-editor, GTK 4.22,
  # 2026-11-30). The GL renderer has no such swapchain to lose. A systemd user
  # variable, so it reaches apps GNOME and D-Bus start, not only shells.
  systemd.user.sessionVariables.GSK_RENDERER = "gl";

  claudeToken.mode = "switch";

  # Terminals, agent sessions and browsers run in app.slice, GNOME Shell and
  # D-Bus in session.slice. Past the ceiling the kernel kills inside app.slice,
  # so what fills it cannot take the desktop. About 4 GiB of RAM and 22 GiB of
  # swap stay outside. Unlike pc's (../../nixos/agent-user.nix) it allows swap:
  # the sessions here rested on up to 24 GB of it on 2026-12-29, before the `ps`
  # processes Claude Code leaves behind filled the rest:
  # https://github.com/anthropics/claude-code/issues/111241
  xdg.configFile."systemd/user/app.slice.d/memory.conf".text = ''
    [Slice]
    MemoryMax=27G
    MemorySwapMax=24G
  '';

  # What Claude Code sessions run, apart from the sessions themselves: their Bash
  # calls and jobs share this much, so the desktop stays usable whatever they
  # start. bin/claude-shell/bash puts them here, and refuses suites and builds
  # wherever this file exists.
  xdg.configFile."systemd/user/agentwork.slice".text = ''
    [Slice]
    MemoryMax=8G
    MemorySwapMax=1G
    CPUQuota=500%
    CPUWeight=20
  '';

  systemd.user.services.reap-stale-ps = {
    Unit.Description = "End the ps processes Claude Code leaves behind when the machine is slow";
    Service = {
      ExecStart = "${pkgs.python3}/bin/python3 ${../../../bin/reap-stale-ps}";
      # Outside app.slice, whose memory the pile-up fills.
      Slice = "session.slice";
      CPUWeight = 10000;
      OOMScoreAdjust = 100;
      Restart = "always";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };

  # This machine's capability record, read by a worker running locally and by
  # mx's `hosts` (../machines.nix). No @TOOLCHAIN@ token: what is installed here is spread across
  # common.nix and its imports rather than one list, so the record points at
  # the config instead of enumerating it.
  home.file."HOST.md".text = config.machineRecords."max@zephylux";

  # The slots dispatch's workers here take (`host-slots --help`). Every worker
  # here runs as max, so the slots are his own, in his runtime directory, which
  # these tmpfiles rules make at login and at each switch.
  home.packages = [
    hostSlots
    # On the PATH of an ssh command too, by which `hosts` asks it.
    (pkgs.writeShellScriptBin "room" ''exec ${config.home.homeDirectory}/repos/github/MaxWolf-01/agents/mx/bin/room "$@"'')
  ];
  containerHub.tools = [ hostSlots ]; # the slots the hub tab shows for a move here
  # The heavy runs here (`room --help`), all of them max's. Nothing limits what did not ask: these are his own shells.
  home.sessionVariables.ROOM_DIR = "/run/user/1000/room";
  systemd.user.sessionVariables.ROOM_DIR = config.home.sessionVariables.ROOM_DIR; # for the hub and what a timer runs
  systemd.user.tmpfiles.rules = [
    "d %t/host-slots 0700 - - -"
    "f %t/host-slots/lock 0600 - - -"
  ] ++ lib.optionals config.usesQueue [
    "d %t/room 0700 - - -"
    "f %t/room/lock 0600 - - -"
  ];
  # The laptop joins the queue once it is settled what goes on when pc is lost
  # (the-queue-and-the-hypervisor-survive-a-lost-machine, in the agents tracker).
  usesQueue = false;

  # Every process here is max's, so the hub keeps its loopback port beside the
  # socket, and the laptop's browser and tools reach it with no network at all.
  containerHub = {
    host = "zephylux";
    loopback = true;
    tailnet = "https://zephylux.tail710178.ts.net:8377";
    # the hypervisor's, which runs here (hypervisor/extension/src/queue.ts in the agents repo)
    judgments = "${config.home.homeDirectory}/.local/share/hypervisor/judgments.json";
    # hv starts the hypervisor where it is off, with node, awk and sops, none of which the hub's own PATH has
    rank = "env PATH=${config.home.homeDirectory}/.nix-profile/bin:/usr/bin:/bin ${config.home.homeDirectory}/repos/github/MaxWolf-01/agents/hypervisor/hv rank";
    lifelog = true; # lifelog's sources are here; pc's hub relays the life items from this one
  };

  # The working backups here are the only ones that keep the worker users'
  # transcripts, so the laptop is the host that pulls them.
  sessionCopies.workerHosts = true;

  imports = [
    ../brave.nix
    ../claude-token.nix
    ../container-hub.nix
    ../desktop.nix
    ../display-layout.nix
    ../dotnet.nix
    ../gnome.nix
    ../greyline.nix
    ../helferline-mirror.nix
    ../metered-wifi.nix
    ../proc-load.nix
    ../proton-mail.nix
    ../queue.nix
    ../script-logs.nix
    ../sudo-touch.nix
    ../timers.nix
    ../vibe-typer.nix
    ../wayland.nix
  ];
}
