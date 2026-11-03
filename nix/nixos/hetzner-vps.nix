# What jarvis and yapit-prod share: a Hetzner Cloud VM running Docker, reached
# over the tailnet only. Each host's own configuration.nix adds what runs on it.
#
# The disk is laid out for either boot mode: Hetzner's x86 servers boot by BIOS
# or by UEFI depending on when they were made (jarvis BIOS, yapit-prod UEFI), so
# GRUB goes into a BIOS boot partition and onto the ESP as the removable-media
# loader, and whichever the firmware uses finds one. One virtio disk per server,
# so /dev/sda is stable here, unlike the NVMe names docs/nixos-new-machine.md
# warns of.
{ config, pkgs, lib, modulesPath, self, ... }:

{
  imports = [
    (modulesPath + "/profiles/qemu-guest.nix")
    ./journald.nix
  ];

  disko.devices.disk.main = {
    type = "disk";
    device = "/dev/sda";
    content = {
      type = "gpt";
      partitions = {
        bios = { size = "1M"; type = "EF02"; };
        esp = {
          size = "512M";
          type = "EF00";
          content = {
            type = "filesystem";
            format = "vfat";
            mountpoint = "/boot";
            mountOptions = [ "umask=0077" ];
          };
        };
        root = {
          size = "100%";
          content = { type = "filesystem"; format = "ext4"; mountpoint = "/"; };
        };
      };
    };
  };

  boot.loader.grub = {
    enable = true;
    efiSupport = true;
    efiInstallAsRemovable = true;
    configurationLimit = 10;
  };
  boot.initrd.availableKernelModules = [ "ahci" "xhci_pci" "virtio_pci" "virtio_scsi" "sd_mod" "sr_mod" ];

  # Hetzner hands out the IPv4 address by DHCP. IPv6 would need the server's /64
  # written in by hand; nothing here serves or needs it.
  networking.useDHCP = true;

  # The tailnet is the only way in: the Hetzner firewall in front of each server
  # is the real gate, and Docker's published ports bypass this one anyway.
  networking.firewall = {
    enable = true;
    trustedInterfaces = [ "tailscale0" ];
  };

  # --accept-dns=false: servers stay off the tailnet's filtering resolver
  # (docs/dns.md). Tagged tag:server, so they open no connection into the tailnet.
  services.tailscale.enable = true;
  services.tailscale.extraSetFlags = [ "--accept-dns=false" ];

  services.openssh = {
    enable = true;
    openFirewall = false;
    settings = {
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "prohibit-password";
      X11Forwarding = false;
    };
  };
  users.users.root.openssh.authorizedKeys.keys = [
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPyy5xWC5my4ZPkc7mUEPKi/SfqdUEeq12pMKo5D/D4p" # zephyrus
  ];

  virtualisation.docker = {
    enable = true;
    autoPrune.enable = true;
    daemon.settings = {
      log-driver = "json-file";
      log-opts = { max-size = "50m"; max-file = "3"; };
    };
  };

  # Hetzner's images come without swap; this is headroom against the OOM killer,
  # not working memory.
  boot.kernel.sysctl."vm.swappiness" = 10;

  environment.systemPackages = with pkgs; [ git jq rsync htop ];

  time.timeZone = "Europe/Vienna";
  i18n.defaultLocale = "en_US.UTF-8";

  nix.settings = {
    experimental-features = [ "nix-command" "flakes" ];
    auto-optimise-store = true;
  };
  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 30d";
  };

  # Each night the server switches to what master on GitHub says, lock included,
  # and reboots into a new kernel inside the window: under Ubuntu,
  # unattended-upgrades did the same. A config that fails to build leaves the
  # running system as it is.
  system.autoUpgrade = {
    enable = true;
    flake = "github:MaxWolf-01/dotfiles";
    upgrade = false;
    dates = "03:40";
    randomizedDelaySec = "30min";
    allowReboot = true;
    rebootWindow = { lower = "03:30"; upper = "05:30"; };
  };

  system.configurationRevision = self.rev or self.dirtyRev or "unknown";
  system.stateVersion = "26.11";
}
