# disko config for zephylux's root drive, the Samsung PM9A1 1 TB:
#   ESP (2G, the kernels and initrds too) + LUKS + LVM: swap (48G) + root (rest).
# /home is the second drive, the WD SN7100 2 TB. disko never declares it, so no
# disko run can format it; hardware-configuration.nix opens and mounts it.
{
  disko.devices.disk.main = {
    device = "/dev/disk/by-id/nvme-SAMSUNG_MZVL21T0HCLR-00B00_S676NX0T806961";
    type = "disk";
    content = {
      type = "gpt";
      partitions = {
        ESP = {
          size = "2G";
          type = "EF00";
          content = {
            type = "filesystem";
            format = "vfat";
            mountpoint = "/boot";
            mountOptions = [ "umask=0077" ];
          };
        };
        luks = {
          size = "100%";
          content = {
            type = "luks";
            name = "cryptroot";
            settings.allowDiscards = true;
            content = {
              type = "lvm_pv";
              vg = "vg-zephylux";
            };
          };
        };
      };
    };
  };

  disko.devices.lvm_vg.vg-zephylux = {
    type = "lvm_vg";
    lvs = {
      # 48G: 1.5x the 30G of RAM, so a hibernation image fits with half of RAM
      # already swapped out (the reasoning is setup's `hibernation`).
      swap = {
        size = "48G";
        content = {
          type = "swap";
          resumeDevice = true;
        };
      };
      root = {
        size = "100%FREE";
        content = {
          type = "filesystem";
          format = "ext4";
          mountpoint = "/";
        };
      };
    };
  };
}
