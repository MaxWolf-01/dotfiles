{ config, pkgs, lib, self, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./youtube-download.nix
    ./copyparty.nix
    ./sftpgo.nix
    ./tailscale-serve.nix
    ./tailnet-lock.nix
    ./hd-idle.nix
    ./qingping.nix
    (import ../agent-user.nix {
      memoryMax = "10G";
      sessionsReserve = "2G";
      slots = 6;
      closedPorts = [
        2022 8080 8081 # SFTPGo (sftpgo.nix), which never bans an address on loopback
        1883 # the air monitors' broker (qingping.nix)
        4416 # yt-dlp's PO token server
        8930 1143 1025 # lifelog's daemons (nix/home/lifelog.nix): the browsing page, which asks nobody who they are, and Proton Bridge
      ];
      dispatcherKeys = [
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPyy5xWC5my4ZPkc7mUEPKi/SfqdUEeq12pMKo5D/D4p" # zephyrus
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHZifXbOmWESRCVMJmThjlFD3gdBrVH5ydol1Eo7EU9/" # pc
      ];
    })
    ./container-hub.nix
    ./ratings.nix
    ./host-unlock.nix
    ./jarvis-vm.nix
    ./lifelog.nix
    ../host-recorder.nix
    ./hardware-alerts.nix
    ./cold-backup.nix
    ../journald.nix
    ../temp-dirs.nix
    ../uv-python.nix
    ../gpu-queue.nix
    ../sudo-touch.nix
    ../yapit-workers.nix
  ];

  # Boot
  boot.loader.systemd-boot.enable = true;
  boot.loader.efi.canTouchEfiVariables = true;
  # A boot entry, not a default: one boot into it is
  # `sudo systemctl reboot --boot-loader-entry=memtest86.conf`, and its results
  # show only on a screen attached to pc.
  boot.loader.systemd-boot.memtest86.enable = true;

  boot.supportedFilesystems = [ "zfs" ];
  boot.zfs = {
    forceImportRoot = false;
    extraPools = [ "tank" ];
    requestEncryptionCredentials = false;
  };
  # No cgroup counts the ARC; the cap bounds how much of what the workers'
  # ceiling (memoryMax, above; GPU jobs count under it) leaves the rest of pc it can take. Of pc's 15.5G
  # that is 5.5G, and Jarvis's VM takes up to 3.5G of it, unswappable.
  boot.kernelParams = [ "zfs.zfs_arc_max=${toString (1024 * 1024 * 1024)}" ];

  # Network
  networking.hostName = "pc";
  networking.hostId = "92d38672"; # required for ZFS — from /etc/machine-id

  # DHCP on the wired port only. dhcpcd watching every interface crashes when
  # a container's veth goes away within 17 s of appearing (dhcpcd 10.3.x,
  # fixed upstream in 10.5.1).
  networking.useDHCP = false;
  networking.interfaces.enp4s0.useDHCP = true;

  networking.firewall = {
    enable = true;
    allowedTCPPorts = [ 22 ];
    trustedInterfaces = [ "tailscale0" ];
  };

  # NVIDIA (GTX 1650 = Turing)
  services.xserver.videoDrivers = [ "nvidia" ];
  hardware.graphics.enable = true;

  hardware.nvidia = {
    open = true;
    nvidiaSettings = false;
    nvidiaPersistenced = true;
  };

  # NVIDIA MPS — concurrent GPU sharing across containers
  systemd.services.nvidia-mps = {
    description = "NVIDIA CUDA Multi-Process Service";
    after = [ "nvidia-persistenced.service" ];
    requires = [ "nvidia-persistenced.service" ];
    wantedBy = [ "multi-user.target" ];
    path = [ config.hardware.nvidia.package.bin ];
    serviceConfig = {
      Type = "forking";
      ExecStart = "${config.hardware.nvidia.package.bin}/bin/nvidia-cuda-mps-control -d";
      ExecStop = "${pkgs.writeShellScript "nvidia-mps-stop" ''
        echo quit | ${config.hardware.nvidia.package.bin}/bin/nvidia-cuda-mps-control
      ''}";
      Restart = "on-failure";
      RestartSec = 5;
    };
  };

  # Docker + GPU passthrough (CDI)
  virtualisation.docker = {
    enable = true;
    daemon.settings.features.cdi = true;
    autoPrune.enable = true;
  };

  hardware.nvidia-container-toolkit.enable = true;

  # PO token server for yt-dlp (anti-bot verification for YouTube)
  virtualisation.oci-containers.containers.bgutil-pot = {
    image = "brainicism/bgutil-ytdlp-pot-provider:latest";
    ports = [ "127.0.0.1:4416:4416" ];
    autoStart = true;
  };

  # ZFS maintenance (pool on HDDs, auto-imported)
  services.zfs = {
    autoScrub.enable = true;
    trim.enable = true;
  };

  # Tailscale
  services.tailscale.enable = true;
  # --operator lets max (and agents acting as max) drive tailscaled without sudo.
  # --accept-dns=false keeps pc off the tailnet's ad-blocking resolver: pc runs no
  # browser, so the blocklists are pure downside here — a blocked domain is a
  # silent NXDOMAIN. It costs tailnet names in the system resolver: nothing
  # resolving through glibc on pc, containers included, can look up a tailnet
  # host. tailscaled's own resolver still answers them. See docs/dns.md.
  services.tailscale.extraSetFlags = [ "--operator=max" "--accept-dns=false" ];

  # SSH
  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "prohibit-password";
    };
  };

  # User
  users.users.max = {
    isNormalUser = true;
    # Not docker, whose members are root without a touch: `sudo docker` takes one.
    extraGroups = [ "wheel" ];
    shell = pkgs.zsh;
    linger = true;
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAjII9WXpRDSR9Ac8M2ajf/DsQbBReeI3q7V9FSsXIlO"
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPyy5xWC5my4ZPkc7mUEPKi/SfqdUEeq12pMKo5D/D4p"
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIE9y4XD7AHJ9PbUTMtUhS3VzTewwbE/zNZkrlywwrdnL max@zephylux"
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKwAGkyVkoOglSel/XaqaVMqm6FBatAq9LJxsoPq1BFa max@a55-phone"
    ];
  };
  programs.zsh.enable = true;

  programs.nix-ld.enable = true;
  programs.nix-ld.libraries = [ config.hardware.nvidia.package ];

  # Nix
  nixpkgs.config.allowUnfree = true;
  nix.settings = {
    experimental-features = [ "nix-command" "flakes" ];
    # No trusted-users: the daemon runs what a trusted user tells it to as root,
    # without the touch sudo asks for.
    auto-optimise-store = true;
  };

  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 30d";
  };

  # Disable deprecated udev-settle (times out waiting for NVIDIA/ZFS events, nothing needs it)
  systemd.services.systemd-udev-settle.serviceConfig.ExecStart = [ "" "${pkgs.coreutils}/bin/true" ];

  system.configurationRevision = self.rev or self.dirtyRev or "unknown";

  system.stateVersion = "26.05";
}
