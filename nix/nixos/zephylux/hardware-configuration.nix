# ASUS ROG Zephyrus M16 GU603ZW: docs/zephyrus.md has the ports, GPUs and heat.
#
# One NVMe disk: the ESP, a 2G partition Ubuntu booted from (ext4 there, FAT with
# the XBOOTLDR type here, named by its partition ID, which the reformat keeps),
# and a LUKS container holding the LVM volume group. The install renames the VG
# from Ubuntu's vg0 and recreates root and swap in it; home is the volume Ubuntu
# had, so it is named by its filesystem UUID, which the rename leaves alone.
{ config, lib, modulesPath, ... }:

{
  imports = [ (modulesPath + "/installer/scan/not-detected.nix") ];

  boot.initrd.availableKernelModules = [ "nvme" "xhci_pci" "thunderbolt" "usb_storage" "sd_mod" "rtsx_pci_sdmmc" ];
  boot.kernelModules = [ "kvm-intel" ];

  boot.initrd.luks.devices.cryptroot = {
    device = "/dev/disk/by-uuid/73050b21-16c9-4af0-8f46-5ee0724ff043";
    allowDiscards = true;
  };

  fileSystems."/" = {
    device = "/dev/vg-zephylux/root";
    fsType = "ext4";
  };

  fileSystems."/home" = {
    device = "/dev/disk/by-uuid/4b7e0a6d-6f9e-4bac-b5f4-78cfe027faaa";
    fsType = "ext4";
  };

  fileSystems."/boot" = {
    device = "/dev/disk/by-partuuid/63e8b2e4-c671-42b1-bfbd-0082d2ad6d17";
    fsType = "vfat";
    options = [ "fmask=0077" "dmask=0077" ];
  };

  fileSystems."/boot/efi" = {
    device = "/dev/disk/by-uuid/7676-F4E6";
    fsType = "vfat";
    options = [ "fmask=0077" "dmask=0077" ];
  };

  # 48G: 1.5x the 30G of RAM, so a hibernation image fits with half of RAM
  # already swapped out (the reasoning is setup's `hibernation`).
  swapDevices = [{ device = "/dev/vg-zephylux/swap"; }];
  boot.resumeDevice = "/dev/vg-zephylux/swap";

  hardware.cpu.intel.updateMicrocode = lib.mkDefault config.hardware.enableRedistributableFirmware;
  hardware.enableRedistributableFirmware = true;
  nixpkgs.hostPlatform = lib.mkDefault "x86_64-linux";
}
