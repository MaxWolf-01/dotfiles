{ pkgs, config, lib, ... }:
let
  dotfiles = "${config.home.homeDirectory}/.dotfiles";
in
{
  imports = [ ./firefox.nix ./ghostty.nix ./newsboat.nix ./tabs.nix ];

  home.file.".icons".source = ../../desktop/icons;

  programs.mpv = {
    enable = true;
    scripts = [ pkgs.mpvScripts.autoload ];
  };

  programs.vesktop = {
    enable = true;
    # Nix-pinned Vencord: no runtime self-download to go stale. Forgoes the
    # binary cache; vesktop builds from source on every bump.
    vencord.useSystem = true;
    # Vencord only loads userplugins that were in src/ at build time, so the
    # plugins under desktop/discord/plugins are spliced into the nixpkgs
    # Vencord source. Their settings (API keys included) live in the plugin
    # settings UI, never here.
    package = pkgs.vesktop.override {
      vencord = pkgs.vencord.overrideAttrs (old: {
        postPatch = (old.postPatch or "") + ''
          cp -r ${../../desktop/discord/plugins} src/userplugins
        '';
      });
    };
    settings = {
      discordBranch = "stable";
      minimizeToTray = true;
      arRPC = false;
      hardwareAcceleration = true;
      splashColor = "rgb(220, 220, 223)";
      splashBackground = "rgba(0, 0, 0, 0)";
      splashTheming = true;
      spellCheckLanguages = [ "en-US" "en" ];
    };
    vencord.themes."custom.theme" =
      config.lib.file.mkOutOfStoreSymlink "${dotfiles}/desktop/discord/themes/custom.theme.css";
  };

  home.packages = with pkgs; [
    bitwarden-cli # bw
    ddcutil # display-layout input
    # PS5 Remote Play; its state, registration keys included, is backed up, not declared.
    # Sony's PSN push server sends no intermediate certificate, so chiaki-ng
    # fetches it and verifies the chain against the CA bundle libcurl names.
    # Nixpkgs' libcurl names none (it falls back to OpenSSL's default paths), so
    # the chain had no root and remote play over PSN failed; this one names
    # nixpkgs' own bundle.
    (chiaki-ng.override {
      curlFull = curlFull.overrideAttrs (old: {
        configureFlags = (old.configureFlags or [ ]) ++ [ "--with-ca-bundle=${cacert}/etc/ssl/certs/ca-bundle.crt" ];
      });
    })
    dconf2nix
    # Ubuntu's AppArmor profile for /usr/bin/notify-send lets it call only Notify
    # and GetServerInformation: it cannot ask whether the server has actions, so
    # it drops every --action, and `notify`'s button never shows. This one, ahead
    # of /usr/bin on PATH, runs unconfined.
    libnotify
    # canberra-gtk-play, which bin/rec plays the theme's warning sound with, and the theme that has it
    libcanberra-gtk3
    sound-theme-freedesktop
    loupe
    obsidian
    qdirstat
    signal-desktop
    slack
    slackdump # bin/slack-archive keeps a searchable copy of a workspace with it
    sshfs
    zathura
    texliveFull
    pandoc
    qpdf # merge, split, encrypt PDFs
    yubikey-manager # ykman
    yubioath-flutter # Yubico Authenticator: the keys' FIDO2 PIN and passkeys
  ];

  xdg.configFile."xdg-terminals.list".text = "com.mitchellh.ghostty.desktop\n";

  # GNOME watches the profile's applications directory through the symlink it
  # resolved at login, and a switch repoints that symlink, so entries added by
  # the switch stay out of the app grid and search until the next login. Links
  # in ~/.local/share/applications, a plain directory, show up at the switch.
  xdg.dataFile."applications" = {
    source = pkgs.runCommand "desktop-entries" { } ''
      mkdir $out
      ln -s ${config.home.path}/share/applications/*.desktop $out/
    '';
    recursive = true;
  };

  # GIO reads which apps handle a MIME type from each applications directory's
  # mimeinfo.cache, never from the entries' own MimeType lines. The links above
  # shadow the profile's entries, so without a cache here of their own they
  # drop out of Nautilus's "Open With".
  home.activation.updateDesktopDatabase = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    run ${pkgs.desktop-file-utils}/bin/update-desktop-database ${config.xdg.dataHome}/applications
  '';

  # Vesktop replaces this symlink with a file of its own whenever it saves its
  # settings, which would make every later switch refuse to clobber it.
  home.file."${config.xdg.configHome}/vesktop/settings.json".force = true;

  xdg.desktopEntries.vesktop = {
    name = "Vesktop";
    genericName = "Discord Client";
    exec = "vesktop --enable-gpu-rasterization --enable-zero-copy --ignore-gpu-blocklist %U";
    icon = toString ../../desktop/icons/vesktop.svg;
    type = "Application";
    categories = [ "Network" "InstantMessaging" ];
    terminal = false;
  };

  xdg.desktopEntries.nvim = {
    name = "Neovim";
    comment = "Edit files with Neovim";
    exec = "nvim %F";
    icon = toString ../../desktop/icons/nvim.svg;
    type = "Application";
    categories = [ "Utility" "Development" "TextEditor" ];
    mimeType = [ "text/markdown" "text/plain" "text/csv" "text/tab-separated-values" ];
    terminal = true;
    settings.Path = "${config.home.homeDirectory}/Downloads";
  };

  xdg.desktopEntries.csvlens = {
    name = "csvlens";
    comment = "View CSV and TSV files as a table";
    exec = "${config.home.homeDirectory}/bin/csvlens-open %f";
    type = "Application";
    categories = [ "Utility" "Viewer" ];
    mimeType = [ "text/csv" "text/tab-separated-values" ];
    terminal = true;
  };

  xdg.mimeApps = {
    enable = true;
    defaultApplications = {
      "text/plain" = "nvim.desktop";
      "text/markdown" = "nvim.desktop";
      "text/x-python" = "nvim.desktop";
      "text/x-shellscript" = "nvim.desktop";
      "text/x-yaml" = "nvim.desktop";
      "text/x-toml" = "nvim.desktop";
      "text/csv" = "csvlens.desktop";
      "text/tab-separated-values" = "csvlens.desktop";
      "application/json" = "nvim.desktop";
      "application/javascript" = "nvim.desktop";
      "application/x-shellscript" = "nvim.desktop";
      "audio/mpeg" = "org.gnome.Showtime.desktop";
      "audio/vnd.wave" = "mpv.desktop";
      "audio/wav" = "mpv.desktop";
      "audio/x-wav" = "mpv.desktop";
      "video/mp4" = "mpv.desktop";
      "video/webm" = "mpv.desktop";
      "video/x-matroska" = "mpv.desktop";
      "video/quicktime" = "mpv.desktop";
      "video/x-msvideo" = "mpv.desktop";
      "video/mpeg" = "mpv.desktop";
      "x-scheme-handler/obsidian" = "obsidian.desktop";
      "x-scheme-handler/http" = "firefox.desktop";
      "x-scheme-handler/https" = "firefox.desktop";
    };
  };
}
