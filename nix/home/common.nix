{ config, pkgs, lib, rime, system, ... }:
let
  jarvisAddress = "100.66.144.19";
in
{
  imports = [
    ./session-trailer.nix
    ./machines.nix
    ./terminal-colors.nix
    ./timer-keep-old.nix
    ./tmux.nix
  ];

  programs.home-manager.enable = true;
  news.display = "silent";

  nix.gc = {
    automatic = true;
    options = "--delete-older-than 14d";
  };

  # Non-NixOS: add ~/.nix-profile/share to XDG_DATA_DIRS so GNOME finds desktop entries
  targets.genericLinux.enable = lib.mkDefault true;

  xdg.enable = true;

  # Config symlinks (impure — hot-reload without hmswitch)
  xdg.configFile."nvim".source =
    config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/nvim";
  xdg.configFile."ruff".source =
    config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/ruff";
  xdg.configFile."oyo/config.toml".source =
    config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/oyo/config.toml";
  # uv's Python for a script or project that pins none of its own. Left to itself uv
  # takes the newest it has, which can be newer than a compiled package's wheels: with
  # no wheel for that version, uv builds the package against Nix's glibc, and on
  # Ubuntu the result fails to load (DuckDB has no 3.15 wheel). Raise it once
  # DuckDB publishes wheels for the next version.
  xdg.configFile."uv/.python-version".text = "3.14\n";
  # A release reaches uv two days after it is uploaded, as with npm below. uv writes
  # the cooldown into every uv.lock it resolves, so a CI job that runs `uv sync
  # --locked` without the same cooldown refuses that lock, unless the project's own
  # pyproject.toml sets it too. One call skips it with `--exclude-newer 0d`.
  xdg.configFile."uv/uv.toml".text = ''
    exclude-newer = "2 days"
  '';
  home.file.".vimrc".source =
    config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/vim/vimrc";
  home.file.".pythonrc".source =
    config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/python/pythonrc";
  home.file."bin".source =
    config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.dotfiles/bin";

  # npm writes its auth token to the user config, so that file must stay writable —
  # never a home.file (read-only nix store symlink), or `npm login` fails with EACCES.
  # Supply chain protection (quarantine newly published packages) goes in the env
  # layer instead, which outranks the user config anyway.
  home.sessionVariables = {
    NPM_CONFIG_USERCONFIG = "${config.xdg.configHome}/npm/npmrc";
    NPM_CONFIG_MIN_RELEASE_AGE = "2";
    # Global installs and `npm link` need a writable prefix; the default derives
    # from node's location, which is the read-only nix store.
    NPM_CONFIG_PREFIX = "${config.home.homeDirectory}/.local";
  };

  # For a shell that reads no zshrc: a login shell that runs one command, and an
  # ssh command's. Behind ./claude-token.nix's, as in zsh/exports.
  home.sessionPath = lib.mkAfter (map (at: "${config.home.homeDirectory}/${at}") [
    "bin"
    ".dotfiles/secrets/scripts"
    "repos/github/MaxWolf-01/agents/bin"
  ]);

  # The age key's path, set by the host's own config, reaches every user unit
  # and every app GNOME starts, not only shells: none of the scripts that call
  # sops guesses it.
  systemd.user.sessionVariables = lib.optionalAttrs
    (config.home.sessionVariables ? SOPS_AGE_KEY_FILE)
    { inherit (config.home.sessionVariables) SOPS_AGE_KEY_FILE; };

  # Ensure common dirs exist
  home.activation.createDirs = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    mkdir -p ~/tmp ~/logs
  '';

  # agy's terminal sandbox mounts the system directories, the workspace and the paths its
  # read_file rules allow, nothing else. A nix-built agy re-executes itself inside it through
  # its /nix/store loader, and every nix-installed command resolves through the profiles, so
  # without these rules no sandboxed command starts (google-antigravity/antigravity-cli#1753).
  # agy runs every tool call without asking (`toolPermission`, max's ruling of 2026-12-22 in the agents tracker,
  # a-permission-classifier-for-agy-measured D3). agy rewrites this file itself, so the step merges both in.
  home.activation.agySettings = let
    jq = "${pkgs.jq}/bin/jq";
    mounts = builtins.toJSON [
      "read_file(/nix/store)"
      "read_file(/run/current-system)"
      "read_file(${config.home.homeDirectory}/.nix-profile)"
    ];
  in lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    settings="$HOME/.gemini/antigravity-cli/settings.json"
    if ! ${jq} -e --argjson mounts '${mounts}' '$mounts - (.permissions.allow // []) == [] and .toolPermission == "always-proceed"' "$settings" > /dev/null 2>&1; then
      if [[ -v DRY_RUN ]]; then
        echo "would add agy's sandbox rules and tool permission to $settings"
      else
        mkdir -p "$(dirname "$settings")"
        [[ -s $settings ]] || echo '{}' > "$settings"
        tmp=$(mktemp "$settings.hm-XXXXXX")
        if ${jq} --argjson mounts '${mounts}' \
          '(.permissions.allow // []) as $allow | .permissions.allow = $allow + ($mounts - $allow) | .toolPermission = "always-proceed"' "$settings" > "$tmp"; then
          mv "$tmp" "$settings"
        else
          rm -f "$tmp"
          echo "agy: $settings is not JSON jq can read, so agy's sandboxed commands may not start" >&2
        fi
      fi
    fi
  '';

  # Home Manager loads its session variables once per login, and every process
  # the login starts inherits the guard that says so. A GNOME session that began
  # before a switch therefore hands each new terminal the guard but not the
  # variables the switch added. Loaded here, ahead of Home Manager's own line,
  # wherever they came from another generation; a variable a parent shell set by
  # hand still reaches its children, since they share its generation.
  home.file."${lib.removePrefix "${config.home.homeDirectory}/" config.programs.zsh.dotDir}/.zshenv".text = lib.mkBefore ''
    if [[ ''${__HM_SESS_VARS_FROM-} != ${config.home.sessionVariablesPackage} ]]; then
      unset __HM_SESS_VARS_SOURCED
      . "${config.home.sessionVariablesPackage}/etc/profile.d/hm-session-vars.sh"
      export __HM_SESS_VARS_FROM=${config.home.sessionVariablesPackage}
    fi
  '';

  programs.zsh = {
    enable = true;
    dotDir = "${config.xdg.configHome}/zsh";
    initContent = builtins.readFile ../../zsh/zshrc;
    syntaxHighlighting.enable = true;
    autosuggestion.enable = true;
    history = {
      size = 1000000;
      save = 1000000;
      ignoreAllDups = true;
      extended = true;  # timestamp and duration per entry; zsh reads the old format too
    };
  };

  programs.git = {
    enable = true;
    lfs.enable = true;
    signing = {
      format = "ssh";
      signByDefault = true;
      signer = "${pkgs.openssh}/bin/ssh-keygen";
      key = "~/.ssh/id_ed25519.pub";
    };
    ignores = [
      ".env"
      "node_modules"
      "repomix-output.*"
      ".idea"
      ".vscode"
      "*.swp"
      "*.class"
      "*.dll"
      "*.exe"
      "*.o"
      "*.so"
      "*.pyc"
      ".pytest_cache"
      ".mypy_cache"
      ".ruff_cache"
      ".venv"
      "build"
      "*.log"
      "*.sqlite"
      "*.db"
      "*.zip"
      "*.gz"
      "*.tar"
      "*.tar.gz"
      "*.7z"
      "*.pdf"
      "**/notebooks/*"
      ".sessions"
      ".codex"
      "**/.ignored/*"
    ];
    attributes = [
      "*.lockb binary diff=lockb"
    ];
    includes = [
      { path = "~/.gitconfig_local"; }
    ];
    settings = {
      user.name = "Maximilian Wolf";
      user.email = "69987866+MaxWolf-01@users.noreply.github.com";
      init.defaultBranch = "master";
      push.default = "current";
      push.autoSetupRemote = true;
      credential."https://github.com".helper = "!gh auth git-credential";
      diff.lockb = { textconv = "bun"; binary = true; };
      help.autocorrect = 2;
      branch.sort = "-committerdate";
      transfer.fsckobjects = true;
      fetch.fsckobjects = true;
      receive.fsckObjects = true;
      pull.rebase = false;
    };
  };

  programs.fzf = {
    enable = true;
    enableZshIntegration = true;
  };

  programs.zoxide = {
    enable = true;
    enableZshIntegration = true;
  };

  programs.direnv = {
    enable = true;
    enableZshIntegration = true;
    nix-direnv.enable = true;
    config.global.hide_env_diff = true;
  };

  programs.yazi = {
    enable = true;
    enableZshIntegration = true;
    shellWrapperName = "_yazi";
    extraPackages = with pkgs; [ trash-cli dragon-drop ];
    settings.preview.cache_dir = "${config.xdg.cacheHome}/yazi";
    settings.opener.mpv = [
      { run = ''mpv --force-window "$@"''; orphan = true; for = "unix"; }
    ];
    settings.open.prepend_rules = [
      { mime = "{audio,video}/*"; use = [ "mpv" "reveal" ]; }
    ];
    initLua = ''
      -- Override built-in size linemode to also show mtime
      function Linemode:size()
        local time = math.floor(self._file.cha.mtime or 0)
        local time_str
        if time == 0 then
          time_str = ""
        elseif os.date("%Y", time) == os.date("%Y") then
          time_str = os.date("%m/%d %H:%M", time)
        else
          time_str = os.date("%m/%d  %Y", time)
        end

        local size = self._file:size()
        local size_str
        if size then
          size_str = ya.readable_size(size)
        else
          local folder = cx.active:history(self._file.url)
          size_str = folder and tostring(#folder.files) or ""
        end

        return string.format("%s %s", size_str, time_str)
      end
    '';
    plugins = {
      smart-enter = pkgs.writeTextDir "main.lua" ''
        --- @sync entry
        local function entry(self)
          local h = cx.active.current.hovered
          if h and h.cha.is_dir then
            ya.emit("enter", {})
          else
            ya.emit("open", { hovered = true })
          end
        end
        return { entry = entry }
      '';
      dragon-drop = pkgs.writeTextDir "main.lua" ''
        local selected_files = ya.sync(function()
          local tab, paths = cx.active, {}
          for _, u in pairs(tab.selected) do
            paths[#paths + 1] = tostring(u)
          end
          if #paths == 0 and tab.current.hovered then
            paths[1] = tostring(tab.current.hovered.url)
          end
          return paths
        end)

        return {
          entry = function()
            local files = selected_files()
            if #files == 0 then return end

            local child, err = Command("dragon-drop"):arg("--all"):arg(files):spawn()
            if not child then
              ya.notify({ title = "dragon-drop", content = "spawn failed: " .. tostring(err), timeout = 3, level = "error" })
              return
            end
            child:wait()
          end,
        }
      '';
    };
    keymap = {
      mgr.prepend_keymap = let
        imageExt = "jpe?g|png|gif|webp|svg|avif|bmp|tiff?|heic";
        videoExt = "mp4|mkv|webm|mov|avi|m4v";
        audioExt = "mp3|flac|ogg|opus|wav|m4a|aac";
        # An fd search lists every matching file below the cwd as one directory; <Esc> leaves it.
        # Files only, so symlinks and directories stay out. fd shows hidden files because
        # yazi passes show_hidden on to it, and skips gitignored ones.
        fdSearch = pattern: ''search_do --via=fd --args="--type file --ignore-case" "${pattern}"'';
        extSearch = exts: fdSearch "\\.(${exts})$";
      in [
        { on = [ "<Enter>" ]; run = "plugin smart-enter"; desc = "Enter directory / open file"; }
        { on = [ "<C-n>" ]; run = "plugin dragon-drop"; desc = "Drag and drop selected files"; }
        { on = [ "N" ]; run = "shell 'nautilus . &' --confirm"; desc = "Open nautilus here"; }
        { on = [ "T" ]; run = "shell 'ghostty &' --confirm"; desc = "Open terminal here"; }
        { on = [ "F" "i" ]; run = extSearch imageExt; desc = "Images below"; }
        { on = [ "F" "v" ]; run = extSearch videoExt; desc = "Video below"; }
        { on = [ "F" "a" ]; run = extSearch audioExt; desc = "Audio below"; }
        { on = [ "F" "m" ]; run = extSearch "${imageExt}|${videoExt}|${audioExt}"; desc = "All media below"; }
        { on = [ "F" "f" ]; run = fdSearch ""; desc = "Every file below"; }
      ];
    };
    settings = {
      mgr = {
        show_hidden = true;
        sort_by = "mtime";
        sort_reverse = true;
        linemode = "size";
      };
    };
    theme = {
      mgr = {
        cwd = { fg = "yellow"; };
        marker_copied = { fg = "green"; bg = "green"; };
        marker_cut = { fg = "red"; bg = "red"; };
        marker_marked = { fg = "magenta"; bg = "magenta"; };
        marker_selected = { fg = "yellow"; bg = "yellow"; };
        count_copied = { fg = "black"; bg = "green"; };
        count_cut = { fg = "black"; bg = "red"; };
        count_selected = { fg = "black"; bg = "yellow"; };
        border_style = { fg = "darkgray"; };
      };
      tabs = {
        active = { fg = "black"; bg = "yellow"; bold = true; };
        inactive = { fg = "lightgray"; bg = "darkgray"; };
      };
      mode = {
        normal_main = { fg = "black"; bg = "green"; bold = true; };
        normal_alt = { fg = "green"; bg = "darkgray"; };
        select_main = { fg = "black"; bg = "red"; bold = true; };
        select_alt = { fg = "red"; bg = "darkgray"; };
        unset_main = { fg = "black"; bg = "magenta"; bold = true; };
        unset_alt = { fg = "magenta"; bg = "darkgray"; };
      };
      status = {
        perm_type = { fg = "green"; };
        perm_read = { fg = "yellow"; };
        perm_write = { fg = "red"; };
        perm_exec = { fg = "magenta"; };
        progress_normal = { fg = "green"; bg = "black"; };
        progress_error = { fg = "yellow"; bg = "red"; };
      };
      filetype.rules = [
        { mime = "image/*"; fg = "yellow"; }
        { mime = "{audio,video}/*"; fg = "magenta"; }
        { mime = "application/{zip,rar,7z*,tar,gzip,xz,zstd,bzip*,lzma,compress,archive,cpio,arj,xar,ms-cab*}"; fg = "red"; }
        { mime = "application/{pdf,doc,rtf}"; fg = "lightcyan"; }
        { url = "*"; is = "orphan"; fg = "red"; }
        { url = "*/"; fg = "green"; bold = true; }
      ];
    };
  };

  services.ssh-agent.enable = true;
  # A restarted agent is empty, and nothing here could sign, push or log in until max types the key's passphrase.
  systemd.user.services.ssh-agent.Unit.X-SwitchMethod = "keep-old";

  programs.ssh = {
    enable = true;
    enableDefaultConfig = false;
    settings = {
      "github.com" = {
        HostName = "github.com";
        User = "git";
      };
      "rsyncnet zh5684.rsync.net" = {
        HostName = "zh5684.rsync.net";
        User = "zh5684";
        BatchMode = "yes";
        StrictHostKeyChecking = "accept-new";
        # The whole account, one touch per connection. Keys of their own, since
        # the ones sudo takes sit in an agent forwarded to pc and xmg19.
        IdentityFile = [ "~/.ssh/id_ed25519_sk_rsyncnet_keychain" "~/.ssh/id_ed25519_sk_rsyncnet_backup" ];
        AddKeysToAgent = "no";
      };
      # A machine's own logins there, each held to one repository or to a
      # listing: rsyncnet-<name> logs in with ~/.ssh/rsyncnet-<name>, which
      # `rsyncnet-keys make` makes. Never into the agent: the backups over sftp
      # skip while it is empty, and a key in it that opens nothing for them
      # would turn that skip into a failure and a mail.
      "rsyncnet-*" = {
        HostName = "zh5684.rsync.net";
        User = "zh5684";
        BatchMode = "yes";
        StrictHostKeyChecking = "accept-new";
        IdentityFile = "~/.ssh/%n";
        AddKeysToAgent = "no";
        # Below the minute restic waits for a repository, so a network that drops
        # packets still gets its reason into restic's log.
        ConnectTimeout = 10;
      };
      "a55 phone" = {
        HostName = "100.65.181.6";
        Port = 8022;
      };
      jarvis = {
        HostName = jarvisAddress;
        User = "root";
      };
      # Logins of jobs nobody is there for, each by a key of its own that can do
      # nothing but the job: the push of the documents (nix/nixos/jarvis/sync.nix),
      # and pc's reading of Jarvis's backup repository (backup/jarvis_repo_copy.sh).
      jarvis-sync = {
        HostName = jarvisAddress;
        User = "jarvis-sync";
        IdentityFile = "~/.ssh/jarvis-sync";
        IdentityAgent = "none";
        BatchMode = "yes";
        StrictHostKeyChecking = "accept-new";
      };
      jarvis-repo = {
        HostName = "zh5684.rsync.net";
        User = "zh5684";
        IdentityFile = "~/.ssh/jarvis-repo";
        IdentityAgent = "none";
        BatchMode = "yes";
        StrictHostKeyChecking = "accept-new";
      };
      yapit-prod = {
        HostName = "100.64.187.19";
        User = "root";
      };
      # accept-new for the reason given at zephylux below: the backups pc writes
      # here as `backup@xmg19` are its first connection to this host.
      "xmg xmg19" = {
        HostName = "100.97.152.25";
        User = "max";
        StrictHostKeyChecking = "accept-new";
      };
      # accept-new so an unattended job can reach here on a machine that has
      # never had an interactive ssh to it — pc's overdue-check reads this
      # host's run logs, and BatchMode turns an unknown host key into a silent
      # skip that looks exactly like a closed laptop. Trust-on-first-use is no
      # weaker than it looks: the address is a tailnet one, so the first
      # connection is already inside WireGuard.
      "zephylux main" = {
        HostName = "100.104.165.39";
        User = "max";
        StrictHostKeyChecking = "accept-new";
      };
      # The tailnet address, not the name: on the home LAN the router answers
      # for `pc` with a LAN address that resolves nowhere else, so dispatch or a
      # backup running from another network would have no host at all.
      pc = {
        HostName = "100.122.146.47";
        User = "max";
      };
      # SFTPGo's own SSH server, not pc's sshd: `sftp drop` reaches the file
      # drop, `ssh pc` the machine. Port 2022 is let through on tailscale0 only.
      drop = {
        HostName = "100.122.146.47";
        Port = 2022;
        User = "max";
      };
      "*" = {
        AddKeysToAgent = "yes";
        IdentitiesOnly = "yes";
        IdentityFile = "~/.ssh/id_ed25519";
        # ssh has no timeout on a link that goes away mid-transfer; it waits
        # forever. Three missed probes 15s apart tear the connection down after
        # 45s, so a reader gets an error instead of blocking. restic's sftp
        # backend and sshfs both inherit this — neither has a timeout of its own.
        ServerAliveInterval = 15;
      };
    };
  };

  # The terminal background while sshed into a host (bin/ssh-tint), keyed by
  # host block above; `*` is every host without a tint of its own.
  xdg.configFile."ssh-tint/hosts".text =
    let
      tints = {
        pc = "#20233a"; # indigo
        "xmg xmg19" = "#1c2a2a"; # teal
        "zephylux main" = "#2a2130"; # plum
        "a55 phone" = "#232b1e"; # moss
        jarvis = "#2e2818"; # ochre
        yapit-prod = "#35201c"; # clay, the warmest: production
        "*" = "#302a24"; # warm grey
      };
      hostName = block: if block == "*" then "*" else config.programs.ssh.settings.${block}.data.HostName;
    in
    lib.concatLines (lib.mapAttrsToList (block: tint: "${hostName block} ${tint}") tints);

  home.packages = with pkgs; [
    age
    # sops encrypts every secret to the YubiKeys' age recipients too, which needs
    # the plugin wherever a secret is written; decrypting with a key needs pcscd.
    age-plugin-yubikey
    antigravity-cli # agy
    ast-grep
    bubblewrap # what a test run is contained in
    bun
    cargo
    csvlens
    curl
    duckdb
    dust
    dysk
    fastfetch
    fastmod
    fd
    ffmpeg
    gcc
    gh
    gnumake
    go
    jq
    manix
    ncdu
    neovim
    nerd-fonts.hack
    nodejs
    nvd
    nixos-rebuild-ng # bin/deploy, which switches remote hosts from here
    nvtop
    openssh
    poppler-utils
    python3Packages.ipdb
    restic
    ripgrep
    rsync
    rime.packages.${system}.default
    sqlite
    sops
    stripe-cli
    tree
    uv
    vim
    # util-linux's waitpid alone, for mx's `notify`: Ubuntu's util-linux leaves it
    # out, and the whole package would put a mount without setuid ahead of the
    # system's.
    (runCommand "waitpid" { } "mkdir -p $out/bin && ln -s ${util-linux}/bin/waitpid $out/bin/")
    wakatime-cli
    yt-dlp

    # neovim toolchain: language servers enabled in nvim/lua/plugins/lspconfig.lua
    # and formatters referenced by nvim/lua/fmts/*.lua. Keep both in sync with
    # this list -- a server enabled without its binary here fails at spawn time.
    angular-language-server
    bash-language-server
    biome
    clang-tools # clangd + clang-format
    cmake-language-server
    docker-compose-language-service
    dockerfile-language-server
    gofumpt
    gopls
    gotools # goimports
    just
    lua-language-server
    markdown-oxide
    nixd
    nixfmt
    prettier
    rust-analyzer
    rustfmt
    shfmt
    stylua
    tailwindcss-language-server
    taplo
    tree-sitter # parser builds for nvim-treesitter
    typescript-language-server
    vscode-langservers-extracted # html, cssls, jsonls, eslint
  ]
  # A non-NixOS host has its own python3, and system tools such as gdctl import
  # its apt-installed modules (gi), which a nix python3 ahead of it on PATH lacks.
  ++ lib.optional (!config.targets.genericLinux.enable) python3;

}
