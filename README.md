# Dotfiles

Dotfiles for Ubuntu desktop (GNOME), NixOS, servers/containers, and Android (Termux).

Managed via [Nix Home Manager](https://github.com/nix-community/home-manager) — standalone on Ubuntu, as a NixOS module on NixOS.

**Setup:** [Ubuntu](#setup-ubuntu) | [NixOS](#setup-nixos) | [Server/Container](#setup-servercontainer) | [Android/Termux](#setup-android--termux)

`./setup host` to list available host configs.

```
dotfiles
├── backup        # restic/rsync backup scripts (run logs; email alert on failure)
├── bin           # custom scripts
├── blood         # programs in Blood, a compiled language: its compiler, the command-line library, proc-load
├── desktop       # icons, discord theme
├── docs          # dns, monitoring, sftpgo, new NixOS machines, cheatsheets
├── nix
│   ├── home
│   │   ├── common.nix     # CLI tools, git, zsh plugins (all hosts)
│   │   ├── desktop.nix    # GUI apps (workstations)
│   │   ├── firefox.nix    # Firefox config, policies, search engines
│   │   ├── gnome.nix      # GNOME keybindings, extensions, dconf
│   │   ├── tmux.nix       # tmux config + resurrect
│   │   ├── lifelog.nix    # lifelog's jobs, on the machine lifelogOn (machines.nix) names
│   │   ├── timers.nix     # systemd timers (zephyrus)
│   │   ├── pc-timers.nix  # backup/sync timers (pc)
│   │   ├── wayland.nix
│   │   └── hosts/         # per-machine: imports + stateVersion
│   └── nixos/             # NixOS system configs
├── nvim          # neovim config (lazy.nvim)
├── zsh
│   ├── aliases       # shell aliases
│   ├── exports       # env vars, PATH
│   ├── functions     # shell functions
│   ├── plugins       # extra zsh plugins
│   └── zshrc         # main config (baked by HM, sources the above)
├── flake.nix     # nix flake (NixOS + HM hosts)
├── secrets/      # private repo (SSH, API keys, backup configs)
└── setup         # bootstrap script
```

## Setup (Ubuntu)

### Fresh install (LUKS + LVM)

Boot a live USB, then:

```bash
sudo apt-get install -y curl debootstrap gdisk
curl -sLO https://raw.githubusercontent.com/MaxWolf-01/dotfiles/master/bin/ubuntu-install
sudo bash ubuntu-install
```

<details>
<summary>If apt doesn't work (pre-release ISO)</summary>

```bash
curl -Lo /tmp/debootstrap.deb http://archive.ubuntu.com/ubuntu/pool/main/d/debootstrap/debootstrap_1.0.142ubuntu1_all.deb
curl -Lo /tmp/gdisk.deb http://archive.ubuntu.com/ubuntu/pool/main/g/gdisk/gdisk_1.0.10-2build1_amd64.deb
sudo dpkg -i /tmp/debootstrap.deb /tmp/gdisk.deb
curl -sLO https://raw.githubusercontent.com/MaxWolf-01/dotfiles/master/bin/ubuntu-install
sudo bash ubuntu-install
```
</details>

<details>
<summary>CLI pastebin (send text between machines without login/git)</summary>

```bash
echo "commands here" | curl --data-binary @- https://paste.rs
cat script.sh | curl --data-binary @- https://paste.rs
```
</details>

Reboot, remove USB.

### Post-install

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/MaxWolf-01/dotfiles.git ~/.dotfiles
cd ~/.dotfiles && ./setup host   # installs nix, runs first HM switch (uses hostname by default)
```

Restart shell (nix needs it on first install), then re-run `./setup host`.
Use `./setup host <name>` if hostname doesn't match the flake config name.

```bash
systemctl --user disable --now working-rsyncnet.timer working-pc.timer working-xmg19.timer # don't accidentally overwrite backups 
./setup ubuntu                 # NVIDIA drivers, codecs, btop, cleanup
sudo reboot
./setup gpu                    # nix GPU driver symlinks
gh auth login -w
./setup secrets                # clones secrets repo, decrypts SSH key + secrets
restore-working                # restore data from rsync.net backup, a YubiKey plugged in
./setup get_claude             # after restore to avoid .claude/ conflicts; again for a new private skill
./setup get_agy                # max's instructions, status line and mx in agy
./setup get_pi                 # max's instructions in pi
