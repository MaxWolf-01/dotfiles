# Dotfiles

Dotfiles for Ubuntu desktop (GNOME), NixOS, servers/containers, and Android (Termux).

Managed via [Nix Home Manager](https://github.com/nix-community/home-manager) — standalone on Ubuntu, as a NixOS module on NixOS.

**Setup:** [Ubuntu](#setup-ubuntu) | [NixOS](#setup-nixos) | [Server/Container](#setup-servercontainer) | [Android/Termux](#setup-android--termux)

`./setup host` to list available host configs.

```
dotfiles
├── backup        # restic/rsync backup scripts (run logs; email alert on failure)
├── bin           # custom scripts
├── desktop       # icons, discord theme
├── docs          # dns, monitoring, sftpgo, new NixOS machines, cheatsheets
├── nix
│   ├── home
│   │   ├── common.nix     # CLI tools, git, zsh plugins (all hosts)
│   │   ├── desktop.nix    # GUI apps (workstations)
│   │   ├── firefox.nix    # Firefox config, policies, search engines
│   │   ├── gnome.nix      # GNOME keybindings, extensions, dconf
│   │   ├── tmux.nix       # tmux config + resurrect
│   │   ├── lifelog.nix    # lifelog's jobs, on the machine lifelogOn names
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
restore-working                # restore data from rsync.net backup
./setup get_claude             # after restore to avoid .claude/ conflicts; again for a new private skill
./setup get_agy                # max's instructions, status line and mx in agy
./setup get_pi                 # max's instructions in pi
systemctl --user enable --now working-rsyncnet.timer working-pc.timer working-xmg19.timer # re-enable backups
```

After first run, use `hmswitch` to apply HM changes.

All `./setup` functions are idempotent — safe to re-run.

<details>
<summary>Other setup functions</summary>

```bash
./setup docker
./setup nvidia_container_toolkit
./setup get_vibetyper
./setup hibernation
./setup asus_kbd_light         # ASUS ROG laptops
./setup wifi_powersave         # laptops: Wi-Fi power saving off on AC, on on battery
./setup monitor_inputs         # switch monitor inputs without sudo
./setup dgpu_runtime_pm        # laptops with a dGPU the driver powers off when idle
```
</details>

## Setup (NixOS)

```bash
git clone https://github.com/MaxWolf-01/dotfiles.git ~/.dotfiles
cd ~/.dotfiles
sudo nixos-rebuild switch --flake .#$(hostname)
```

`nswitch` / `hmswitch` default to `$(hostname)`. Use `./setup host <name>` to override when hostname differs from flake config name.

For new NixOS installs via nixos-anywhere, see `docs/nixos-new-machine.md`.

Place age key at `~/.local/secrets/age-key.txt`, then: `./setup secrets`

## Setup (Server/Container)

```bash
apt-get update && apt-get install -y git
git clone --depth 1 https://github.com/MaxWolf-01/dotfiles.git ~/.dotfiles
cd ~/.dotfiles && ./setup minimal
```

Restart shell, then:

```bash
./setup host minimal    # or minimal-root if running as root
nix run home-manager/master -- switch --flake ~/.dotfiles#$NIX_HOST
```

## Setup (Android / Termux)

Install [Termux](https://f-droid.org/en/packages/com.termux/) and [Termux:Boot](https://f-droid.org/en/packages/com.termux.boot/) from F-Droid.

In Termux, grant storage access and set up SSH:
```bash
termux-setup-storage    # grants access to /sdcard
pkg update && pkg upgrade && pkg install openssh
mkdir -p ~/.ssh && curl -sL https://github.com/MaxWolf-01.keys >> ~/.ssh/authorized_keys
chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys
sshd
```

`~/storage/shared` is [symlinked](https://android.stackexchange.com/a/185949) to `/storage/emulated/0` (where Downloads, DCIM, etc. live on Android).

From your laptop (assuming Tailscale): `ssh <phone-tailscale-ip> -p 8022`

Auto-start sshd on boot (requires Termux:Boot + battery optimization exemption for both Termux and Termux:Boot):
```bash
mkdir -p ~/.termux/boot
cat > ~/.termux/boot/start-sshd << 'SCRIPT'
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
sshd
SCRIPT
chmod +x ~/.termux/boot/start-sshd
```

After SSH is working, the rest can be done from the laptop over SSH.

## Credits

- [rime](https://github.com/lukasl-dev/rime) + claude for making nix easy
- [Jovial Theme](https://github.com/zthxxx/jovial)
- [Nix/Home Manager](https://github.com/nix-community/home-manager)
- Various functions and scripts from other dotfiles repos (see top of [functions](zsh/functions))
- [dotfiles.github.io](https://dotfiles.github.io/)

## Eye Candy

<img width="2560" height="1600" alt="Image" src="https://github.com/user-attachments/assets/b1ac8b4f-d2c4-4f55-b77a-1c886e956653" />
