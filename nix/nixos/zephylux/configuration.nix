# zephylux: max's daily-driver laptop, GNOME on Wayland. The system half of what
# `./setup ubuntu` and its sibling functions set up on Ubuntu.
{ config, pkgs, lib, self, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ../journald.nix
    ../uv-python.nix
  ];

  # Boot. The 1G ESP holds every generation's kernel and initrd, hence the limit.
  boot.loader = {
    systemd-boot.enable = true;
    systemd-boot.configurationLimit = 10;
    systemd-boot.memtest86.enable = true;
    efi.canTouchEfiVariables = true;
    efi.efiSysMountPoint = "/boot/efi";
  };

  # asus-power-cap and the dGPU firmware switch read the asus-armoury
  # firmware attributes, a driver that is in 7.0 and missing from 6.18, the LTS
  # nixpkgs would pick.
  boot.kernelPackages = pkgs.linuxPackages_latest;

  boot.kernel.sysctl = {
    # .NET opens an inotify instance per FileSystemWatcher; Roslyn runs up to
    # ~1000 of those on a large solution, and the kernel's default is 128 per user.
    "fs.inotify.max_user_instances" = 8192;
  };

  # A compressed pool in RAM in front of swap; zstd holds roughly three times
  # what the kernel's default compressor does.
  boot.zswap = {
    enable = true;
    compressor = "zstd";
    maxPoolPercent = 25;
  };

  # Network
  networking.hostName = "zephylux";
  networking.networkmanager.enable = true;
  # A stable random MAC per network, so venues cannot follow the hardware address
  # between them; scans use a random one.
  networking.networkmanager.wifi.macAddress = "stable";
  networking.networkmanager.wifi.scanRandMacAddress = true;

  # Nothing answers on a network other than the tailnet, as ufw's deny-incoming
  # did under Ubuntu.
  networking.firewall = {
    enable = true;
    trustedInterfaces = [ "tailscale0" ];
  };

  # Locale
  time.timeZone = "Europe/Vienna";
  i18n.defaultLocale = "en_US.UTF-8";
  console.keyMap = "de-latin1-nodeadkeys";

  # Desktop: GNOME on Wayland, without the apps Ubuntu's install removed.
  services.displayManager.gdm.enable = true;
  services.desktopManager.gnome.enable = true;
  services.orca.enable = false;
  environment.gnome.excludePackages = with pkgs; [ gnome-tour epiphany geary ];
  # Copyous runs inside gnome-shell and reaches these through GObject
  # introspection, which reads only the session's search path.
  services.desktopManager.gnome.sessionPath = with pkgs; [ libgda6 gsound ];

  # NVIDIA RTX 3070 Ti (Ampere): the open kernel module, as Ubuntu runs it, with
  # PRIME offload and runtime D3, so the dGPU powers off when nothing uses it.
  # bin/dgpu keeps it off by locking its device files.
  services.xserver.videoDrivers = [ "modesetting" "nvidia" ];
  hardware.graphics.enable = true;
  hardware.nvidia = {
    open = true;
    modesetting.enable = true;
    nvidiaSettings = false;
    powerManagement.enable = true;
    powerManagement.finegrained = true;
    prime = {
      offload.enable = true;
      offload.enableOffloadCmd = true;
      intelBusId = "PCI:0:2:0";
      nvidiaBusId = "PCI:1:0:0";
    };
  };
  # A root NVIDIA tool (sudo nvidia-smi, the container toolkit) would otherwise
  # put the driver's 0666 back on /dev/nvidia*, which undoes bin/dgpu's lock.
  boot.extraModprobeConfig = ''
    options nvidia NVreg_ModifyDeviceFiles=0
  '';

  # Power
  services.power-profiles-daemon.enable = true;
  services.thermald.enable = true;
  services.upower.enable = true;
  services.fwupd.enable = true;

  # Hibernation to the swap volume (hardware-configuration.nix). bin/hibernate
  # overrides an inhibitor when `hibernate in` fires with nobody there to type a
  # password, hence the third action.
  security.polkit.extraConfig = ''
    polkit.addRule(function(action, subject) {
      if ((action.id == "org.freedesktop.login1.hibernate" ||
           action.id == "org.freedesktop.login1.hibernate-multiple-sessions" ||
           action.id == "org.freedesktop.login1.hibernate-ignore-inhibit") &&
          subject.active && subject.local && subject.isInGroup("wheel")) {
        return polkit.Result.YES;
      }
    });
  '';

  # A process reading an sshfs mount whose server is gone cannot be frozen,
  # which aborts the suspend; the hook drops those mounts first.
  powerManagement.powerDownCommands = ''
    ${pkgs.bash}/bin/bash ${../../../systemd/system-sleep/sshfs} pre
  '';

  # sudo takes a YubiKey touch before the password, the keys registered in
  # ~/.config/Yubico/u2f_keys (nix/home/sudo-touch.nix). Only sudo: login, gdm
  # and polkit keep the password alone. pam_u2f's origin defaults to
  # pam://<hostname>, so the keys registered under Ubuntu still match.
  security.pam.u2f = {
    control = "sufficient";
    settings.cue = true;
  };
  security.pam.services.sudo.u2fAuth = true;

  # bin/bt-audio-fix restarts bluetoothd when audio is stuck without A2DP.
  security.sudo.extraRules = [{
    users = [ "max" ];
    commands = [{
      command = "/run/current-system/sw/bin/systemctl restart bluetooth";
      options = [ "NOPASSWD" ];
    }];
  }];

  hardware.bluetooth.enable = true;

  # Brave's Memory Saver discards a background tab after 2 h, the shortest
  # built-in timer; forced, so greyed out in its settings.
  environment.etc."brave/policies/managed/memory-saver.json".text = builtins.toJSON {
    HighEfficiencyModeEnabled = true;
    MemorySaverModeSavings = 2;
  };

  # Firefox runs under firejail (nix/home/firefox.nix), which needs its setuid wrapper.
  programs.firejail.enable = true;

  # VibeTyper (an AppImage) types the transcript through uinput and watches the
  # keyboard for its hotkey.
  programs.appimage = {
    enable = true;
    binfmt = true;
  };
  services.udev.extraRules = ''
    KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
    KERNEL=="event*", SUBSYSTEM=="input", TAG+="uaccess"
  '';

  # Per-interface traffic totals, kept across reboots.
  services.vnstat.enable = true;

  # Docker, its MTU no larger than the tailnet tunnel's 1280: container packets
  # sized for 1500 stall large downloads routed through an exit node.
  virtualisation.docker = {
    enable = true;
    daemon.settings = {
      features.cdi = true;
      mtu = 1280;
      default-network-opts.bridge."com.docker.network.driver.mtu" = "1280";
    };
    autoPrune.enable = true;
  };
  hardware.nvidia-container-toolkit.enable = true;

  # Tailscale. --operator lets max drive tailscaled without sudo, as the
  # container hub's `tailscale serve` does.
  services.tailscale.enable = true;
  services.tailscale.extraSetFlags = [ "--operator=max" ];

  # SSH: key only, reachable through the tailnet alone (the firewall above).
  services.openssh = {
    enable = true;
    openFirewall = false;
    settings = {
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "no";
    };
  };

  # User
  users.users.max = {
    isNormalUser = true;
    uid = 1000;
    extraGroups = [ "wheel" "docker" "networkmanager" ];
    shell = pkgs.zsh;
    linger = true;
    # The install writes a fresh /etc/shadow; change it with passwd at the first login.
    initialPassword = "max";
  };
  programs.zsh.enable = true;

  # Claude Code, Codex and the Chromium Playwright downloads are built for a
  # conventional Linux; nix-ld gives them a loader and the libraries they expect.
  programs.nix-ld.enable = true;
  programs.nix-ld.libraries = [ config.hardware.nvidia.package ];

  # Nix
  nixpkgs.config.allowUnfree = true;
  nix.settings = {
    experimental-features = [ "nix-command" "flakes" ];
    trusted-users = [ "max" ];
    auto-optimise-store = true;
    # Collect garbage during a build once free space falls under 15G, up to 30G.
    min-free = 15 * 1024 * 1024 * 1024;
    max-free = 30 * 1024 * 1024 * 1024;
  };

  nix.gc = {
    automatic = true;
    dates = "weekly";
    persistent = true;
    options = "--delete-older-than 30d";
  };

  # Applies the commit sitting in the laptop's own checkout, as on pc: the
  # committed lock decides every input, and ?ref=HEAD keeps a half-edited
  # working tree out of the running system. persistent runs a time missed with
  # the lid closed at the next boot. A new kernel is built and made the default
  # but not booted until the next reboot.
  system.autoUpgrade = {
    enable = true;
    flake = "git+file:///home/max/.dotfiles?ref=HEAD";
    upgrade = false;
    dates = "12:30";
    persistent = true;
    allowReboot = false;
  };

  system.configurationRevision = self.rev or self.dirtyRev or "unknown";

  system.stateVersion = "26.11";
}
