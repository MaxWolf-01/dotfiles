# ASUS ROG Zephyrus M16 GU603ZW: docs/zephyrus.md has the ports, GPUs and heat.
#
# Two NVMe drives. The root drive is disk-config.nix's. /home is the WD SN7100
# in the second M.2 slot: one GPT partition named zephylux-home holding a LUKS
# container with ext4 in it, made by hand when /home was copied onto it.
{ config, lib, modulesPath, ... }:

{
  imports = [ (modulesPath + "/installer/scan/not-detected.nix") ];

  boot.initrd.availableKernelModules = [ "nvme" "xhci_pci" "thunderbolt" "usb_storage" "sd_mod" "rtsx_pci_sdmmc" ];
  boot.kernelModules = [ "kvm-intel" ];

  # The initrd's systemd tries a passphrase it was given on every LUKS device it
  # opens next (crypttab's password-cache), so both drives, given the same
  # passphrase, open at one prompt.
  boot.initrd.luks.devices.home = {
    device = "/dev/disk/by-partlabel/zephylux-home";
    allowDiscards = true;
  };
  fileSystems."/home" = {
    device = "/dev/mapper/home";
    fsType = "ext4";
  };

  hardware.cpu.intel.updateMicrocode = lib.mkDefault config.hardware.enableRedistributableFirmware;
  hardware.enableRedistributableFirmware = true;
  nixpkgs.hostPlatform = lib.mkDefault "x86_64-linux";
}
