{ pkgs, lib, config, ... }:
{
  home.packages = with pkgs; [
    gnomeExtensions.tiling-shell
  ];

  # GNOME doesn't see ~/.nix-profile in XDG_DATA_DIRS, so symlink extensions here
  xdg.dataFile."gnome-shell/extensions/tilingshell@ferrarodomenico.com".source =
    config.lib.file.mkOutOfStoreSymlink
      "${config.home.homeDirectory}/.nix-profile/share/gnome-shell/extensions/tilingshell@ferrarodomenico.com";

  # systemd-oomd relieves memory pressure by killing one whole unit, and killing
  # the shell ends every other program in the session with it.
  xdg.configFile."systemd/user/org.gnome.Shell@.service.d/oomd.conf".text = ''
    [Service]
    ManagedOOMPreference=omit
  '';

  # The VPN state dot. Wayland loads a changed extension only at the next login.
  xdg.dataFile."gnome-shell/extensions/vpn-dot@maxwolf-01".source = ../../desktop/vpn-dot;
  # The update dot: a reviewed flake lock bump waiting (bin/update-review).
  xdg.dataFile."gnome-shell/extensions/update-dot@maxwolf-01".source = ../../desktop/update-dot;
  # The quota spender on pc (the agents repo's bin/quota-spender), followed over ssh.
  xdg.dataFile."gnome-shell/extensions/spender-dot@maxwolf-01".source = ../../desktop/spender-dot;
  # What is blocked on max (mx's `notify`), as a card.
  xdg.dataFile."gnome-shell/extensions/ask-card@maxwolf-01".source = ../../desktop/ask-card;
  # The laptop mode switch (bin/mode).
  xdg.dataFile."gnome-shell/extensions/mode-switch@maxwolf-01".source = ../../desktop/mode-switch;
  # Dictation (bin/dictate) and recording from the bar (bin/rec), and the latest recordings' way to a shared report (bin/scribe).
  xdg.dataFile."gnome-shell/extensions/record-bar@maxwolf-01".source = ../../desktop/record-bar;

  # The hub's list of what waits on max, from any window (the key: custom4 below).
  xdg.dataFile."gnome-shell/extensions/hub-key@maxwolf-01".source = ../../desktop/hub-key;

  dconf.settings = {
    "org/gnome/shell/keybindings" = {
      screenshot = [ "<Primary><Super>s" ];
      screenshot-window = [ "<Shift><Super>s" ];
      show-screenshot-ui = [ "<Primary><Shift><Super>s" ];
      toggle-message-tray = [ "<Super>n" ];
      toggle-overview = [];
      # Application 1 is the first of favorite-apps, Ghostty: Ctrl+Alt+T brings its
      # most recent window to the front, or opens one when none is open. A further
      # window is Ctrl+Alt+Shift+T (media-keys terminal) or Ctrl+Shift+N inside Ghostty.
      switch-to-application-1 = [ "<Primary><Alt>t" ];
      switch-to-application-2 = [];
      switch-to-application-3 = [];
      switch-to-application-4 = [];
      switch-to-application-5 = [];
      switch-to-application-6 = [];
      switch-to-application-7 = [];
      switch-to-application-8 = [];
      switch-to-application-9 = [];
    };

    "org/gnome/shell" = {
      enabled-extensions = [
        "copyous@boerdereinar.dev"
        "tilingshell@ferrarodomenico.com"
        "vpn-dot@maxwolf-01"
        "update-dot@maxwolf-01"
        "spender-dot@maxwolf-01"
        "ask-card@maxwolf-01"
        "hub-key@maxwolf-01"
        # Last: each of these goes to the left end of the bar's right side, so the two strips stay apart from the dots.
        "mode-switch@maxwolf-01"
        "record-bar@maxwolf-01"
      ];
      # The order is what switch-to-application-N counts; Ghostty stays first.
      favorite-apps = [
        "com.mitchellh.ghostty.desktop"
        "org.gnome.Nautilus.desktop"
      ];
    };

    # Ubuntu Dock's hot keys take over switch-to-application-N.
    "org/gnome/shell/extensions/dash-to-dock" = {
      hot-keys = false;
    };

    # Path is .../applications/, not .../default-applications/ as the schema id
    # suggests. dconf.settings keys are raw paths and are never validated against
    # a schema, so a wrong path is written and silently read by nobody.
    "org/gnome/desktop/applications/terminal" = {
      exec = "ghostty";
    };

    # localsearch (GNOME's file indexer) ships indexing $HOME recursively. It
    # read 22.7 GB of files a day here to serve a search nobody opens -- yazi
    # and fd are how files get found on this machine. An empty root list leaves
    # the daemon running with nothing to crawl.
    #
    # The path is /tracker/, not /tracker3/, and lowercase, even though the
    # schema id is org.freedesktop.Tracker3.Miner.Files. Read it back with
    # `gsettings get org.freedesktop.Tracker3.Miner.Files index-recursive-directories`
    # after a switch -- a wrong path here writes a key nobody reads.
    "org/freedesktop/tracker/miner/files" = {
      index-recursive-directories = [];
    };

    "org/gnome/desktop/input-sources" = {
      sources = [ (lib.hm.gvariant.mkTuple [ "xkb" "de+nodeadkeys" ]) ];
    };

    # GNOME has a single blank delay; there is no AC/battery split for it.
    "org/gnome/desktop/session" = {
      idle-delay = lib.hm.gvariant.mkUint32 1800;
    };

    # lock-delay counts from blanking, so this locks at 1h -- same moment as
    # the AC suspend below. Suspend locks on its own, but a `nosleep` job
    # inhibits it, and then this is what still locks the session.
    "org/gnome/desktop/screensaver" = {
      lock-enabled = true;
      lock-delay = lib.hm.gvariant.mkUint32 1800;
    };

    # These timeouts are int32 (plain ints), unlike the uint32 delays above.
    # mkUint32 here writes a variant GSettings rejects on read, falling back to
    # the schema default with no error anywhere. Check `gsettings range` first.
    "org/gnome/settings-daemon/plugins/power" = {
      sleep-inactive-ac-type = "suspend";
      sleep-inactive-ac-timeout = 3600;
      sleep-inactive-battery-type = "suspend";
      sleep-inactive-battery-timeout = 1800;
      idle-dim = false;
      power-button-action = "interactive";
      # On, it switches the firmware profile at low battery, which `mode` reads as the fan key choosing silent.
      power-saver-profile-on-low-battery = false;
    };

    # gsd-housekeeping notifies about a filesystem only once it is under both
    # bounds: the default pair (5%, 1 GB) speaks when a large disk is all but full.
    "org/gnome/settings-daemon/plugins/housekeeping" = {
      free-percent-notify = 0.1;
      free-size-gb-no-notify = 25;
    };

    # Window management keybindings
    "org/gnome/desktop/wm/keybindings" = {
      minimize = [ "<Super>m" ];
      maximize = [ "<Shift><Super>m" "<Super>Up" ];
      unmaximize = [ "<Super>Down" ];
      # Ubuntu's default adds <Primary><Alt>d, left out so the hub tab's ctrl+alt keys can have it.
      show-desktop = [ "<Primary><Super>d" "<Super>d" ];
      # Workspaces go unused here, so Super+N stays free.
      switch-to-workspace-1 = [];
      switch-to-workspace-2 = [];
      switch-to-workspace-3 = [];
      # Alt+Tab for windows, Super+Tab for apps
      switch-windows = [ "<Alt>Tab" ];
      switch-windows-backward = [ "<Shift><Alt>Tab" ];
      switch-applications = [ "<Super>Tab" ];
      switch-applications-backward = [ "<Shift><Super>Tab" ];
      # Disable workspace move/switch defaults that conflict with tiling-shell
      cycle-windows = [];
      move-to-workspace-1 = [];
      move-to-workspace-down = [];
      move-to-workspace-up = [];
      move-to-workspace-last = [];
      switch-to-workspace-down = [];
      switch-to-workspace-up = [];
      switch-to-workspace-last = [];
    };

    # Media/shortcut keys
    "org/gnome/settings-daemon/plugins/media-keys" = {
      control-center = [ "<Super>s" ];
      search = [ "<Super>f" ];
      www = [ "<Super>c" ];
      screensaver = [ "<Super>l" ];
      terminal = [ "<Primary><Alt><Shift>t" ];
      # Custom keybindings list
      custom-keybindings = [
        "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"
        "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/"
        "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom2/"
        "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom3/"
        "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom4/"
      ];
    };

    # Custom: file manager
    "org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0" = {
      name = "Open file manager";
      command = "ghostty -e yazi";
      binding = "<Super>e";
    };

    # Custom: nightlight toggle
    "org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1" = {
      name = "Toggle nightlight";
      command = "toggle_nightlight";
      binding = "<Primary><Super>n";
    };

    # Custom: what "Go to prompt" of the newest ask does (notify, one of mx's commands). By its path: GNOME's own PATH has no mx on it.
    "org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom2" = {
      name = "Go to what waits on me";
      command = "${config.home.homeDirectory}/repos/github/MaxWolf-01/agents/mx/bin/notify go";
      binding = "<Super>g";
    };

    # Custom: dictate; pressed again, the text goes to the clipboard. GNOME's own PATH lacks what bin/dictate runs.
    "org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom3" = {
      name = "Dictate";
      command = let home = config.home.homeDirectory; in
        "env PATH=${home}/.nix-profile/bin:${home}/.local/bin:${home}/bin:/usr/local/bin:/usr/bin:/bin ${home}/bin/dictate toggle";
      binding = "<Primary><Super>space";
    };

    # Custom: what waits on max, in the hub's tab (desktop/hub-key), and away again. The hub tab's own key for that list, which GNOME
    # takes before the browser sees it, so the extension answers it in the tab too.
    "org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom4" = {
      name = "What waits on me";
      command = lib.escapeShellArgs [ "/usr/bin/gdbus" "call" "--session" "--dest" "dev.mwolf.HubKey" "--object-path" "/dev/mwolf/HubKey"
        "--method" "dev.mwolf.HubKey.Press" (builtins.toJSON config.containerHub.origins) ];
      binding = "<Primary><Alt>space";
    };

    # ibus lives under /desktop/ibus/, not /org/freedesktop/ibus/.
    "desktop/ibus/panel/emoji" = {
      hotkey = [ "" ];
      unicode-hotkey = [ "" ];
      load-emoji-at-startup = false;
    };

    # Tiling Shell extension
    "org/gnome/shell/extensions/tilingshell" = {
      enable-autotiling = true;
      enable-screen-edges-windows-suggestions = true;
      enable-snap-assistant-windows-suggestions = true;
      enable-tiling-system-windows-suggestions = true;
      enable-window-border = true;
      # Drawn outside the window and multiplied by the monitor scale (1.33 here),
      # so the effective line is noticeably thicker than this number.
      window-border-width = lib.hm.gvariant.mkUint32 2;
      # Upstream measures the real corner by screenshotting a strip of the window's
      # left edge; on GNOME 50 it samples the wrong strip and reports ~90px instead
      # of ~17px. Off means the fixed 11px + border width, which matches libadwaita.
      enable-smart-window-border-radius = false;
      top-edge-maximize = false;
      inner-gaps = lib.hm.gvariant.mkUint32 0;
      outer-gaps = lib.hm.gvariant.mkUint32 0;
      quarter-tiling-threshold = lib.hm.gvariant.mkUint32 40;
      # Keybindings
      cycle-layouts = [ "<Control><Super>p" ];
      move-window-center = [ "<Control><Super>c" ];
      span-window-all-tiles = [ "<Control><Super>f" ];
      span-window-down = [ "<Control><Super>Down" ];
      span-window-left = [ "<Control><Super>Left" ];
      span-window-right = [ "<Control><Super>Right" ];
      span-window-up = [ "<Control><Super>Up" ];
      # Directional focus is off: Ctrl+Alt+hjkl and their Shift forms belong to the
      # hub tab in the browser (container-hub.html).
      focus-window-down = [];
      focus-window-left = [];
      focus-window-right = [];
      focus-window-up = [];
      focus-window-next = [ "<Super>j" ];
      focus-window-prev = [ "<Super>k" ];
      # Order matters: the extension pads missing per-monitor entries with the
      # first layout, so entry 0 is what an external monitor gets on every
      # reconnect (utils/globalState.js, validate_selected_layouts).
      layouts-json = ''[{"id":"Layout 3","tiles":[{"x":0,"y":0,"width":0.33,"height":1,"groups":[1]},{"x":0.33,"y":0,"width":0.67,"height":1,"groups":[1]}]},{"id":"Layout 4","tiles":[{"x":0,"y":0,"width":0.67,"height":1,"groups":[1]},{"x":0.67,"y":0,"width":0.33,"height":1,"groups":[1]}]},{"id":"Layout 1","tiles":[{"x":0,"y":0,"width":0.22,"height":0.5,"groups":[1,2]},{"x":0,"y":0.5,"width":0.22,"height":0.5,"groups":[1,2]},{"x":0.22,"y":0,"width":0.56,"height":1,"groups":[2,3]},{"x":0.78,"y":0,"width":0.22,"height":0.5,"groups":[3,4]},{"x":0.78,"y":0.5,"width":0.22,"height":0.5,"groups":[3,4]}]},{"id":"Layout 2","tiles":[{"x":0,"y":0,"width":0.22,"height":1,"groups":[1]},{"x":0.22,"y":0,"width":0.56,"height":1,"groups":[1,2]},{"x":0.78,"y":0,"width":0.22,"height":1,"groups":[2]}]},{"id":"13597114","tiles":[{"x":0,"y":0,"width":0.36770833333333336,"height":0.5,"groups":[1,2]},{"x":0.36770833333333336,"y":0,"width":0.6322916666666674,"height":1,"groups":[1]},{"x":0,"y":0.5,"width":0.36770833333333336,"height":0.5,"groups":[2,1]}]},{"id":"13201446","tiles":[{"x":0,"y":0,"width":0.29069767441860467,"height":1,"groups":[1]},{"x":0.29069767441860467,"y":0,"width":0.5087209302325582,"height":1,"groups":[2,1]},{"x":0.7994186046511628,"y":0,"width":0.20058139534883718,"height":1,"groups":[2]}]},{"id":"13300092","tiles":[{"x":0,"y":0,"width":0.5,"height":1,"groups":[1]},{"x":0.5,"y":0,"width":0.4999999999999982,"height":1,"groups":[1]}]}]'';
      # Settings tiling-shell overrides in GNOME
      overridden-settings = ''{"org.gnome.mutter.keybindings":{"toggle-tiled-right":"['<Super>Right']","toggle-tiled-left":"['<Super>Left']"},"org.gnome.desktop.wm.keybindings":{"maximize":"['<Super>Up']","unmaximize":"['<Super>Down', '<Alt>F5']"},"org.gnome.mutter":{"edge-tiling":"true"}}'';
    };

    # Copyous clipboard manager (installed imperatively via ./setup copyous).
    # Only non-default settings are tracked here; everything else uses schema defaults.
    "org/gnome/shell/extensions/copyous" = {
      # Persist full history across restart/logout (default only keeps pinned/tagged)
      clipboard-history = "keep-all";
      database-backend = "sqlite";
      history-length = 300;
      # Layout / appearance
      clipboard-orientation = "vertical";
      clipboard-position-horizontal = "top";
      clipboard-position-vertical = "fill";
      clipboard-size = 600;
      item-width = 512;
      item-height = 128;
      dynamic-item-height = true;
      auto-hide-search = true;
      show-header = false;
      header-controls-visibility = "visible-on-hover";
      show-at-pointer = true;
      open-clipboard-dialog-shortcut = [ "<Super>v" ];
    };
    "org/gnome/shell/extensions/copyous/file-item" = {
      file-preview-visibility = "file-info";
    };
    "org/gnome/shell/extensions/copyous/image-item" = {
      show-image-info = true;
    };
    "org/gnome/shell/extensions/copyous/link-item" = {
      link-preview-orientation = "horizontal";
    };
  };
}
