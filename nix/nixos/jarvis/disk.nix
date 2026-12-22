# Jarvis's disk on Hetzner, whose console, rescue system, snapshots and disk
# images all read it. /data (data.nix) is a LUKS partition no boot opens: the
# key is on zephylux alone, in secrets/creds/raw/jarvis-data-luks, and
# `hosts unlock jarvis` (bin/hosts) pipes it into host-unlock-receive below.
# Until then the server runs tailscale and sshd, and Jarvis is down.
{ pkgs, ... }:

let
  luks = "/dev/disk/by-partlabel/disk-main-data";
  receive = pkgs.writeShellApplication {
    name = "host-unlock-receive";
    runtimeInputs = with pkgs; [ cryptsetup coreutils systemd ];
    text = ''
      # The key arrives on stdin and goes straight to cryptsetup.
      if [ -e /dev/mapper/data ]; then
        cat > /dev/null
      else
        cryptsetup open --key-file=- ${luks} data
      fi
      systemctl start data.mount jarvis-data.target
      # For a restore, before he runs on what it brings back.
      if [ "''${1:-}" = --mount-only ]; then
        echo "jarvis: /data unlocked, Jarvis left down"
        exit 0
      fi
      systemctl start --no-block jarvis.target
      echo "jarvis: /data unlocked, Jarvis is starting"
    '';
  };
in
{
  disko.devices.disk.main.content.partitions = {
    root.size = "20G";
    # A fresh key each boot, so memory swapped out does not outlive it.
    swap = {
      size = "4G";
      content = { type = "swap"; randomEncryption = true; };
    };
    data = {
      size = "100%";
      content = {
        type = "luks";
        name = "data";
        initrdUnlock = false;
        settings.allowDiscards = true;
        # Where the install finds the key (nixos-anywhere --disk-encryption-keys).
        passwordFile = "/tmp/jarvis-data-luks";
        content = {
          type = "filesystem";
          format = "ext4";
          extraArgs = [ "-m" "1" ];
          mountpoint = "/data";
          # A start of anything that needs /data while it is locked fails after
          # this second, where systemd's default waits ninety.
          mountOptions = [ "noauto" "nofail" "x-systemd.device-timeout=1s" ];
        };
      };
    };
  };

  environment.systemPackages = [ receive ];

  # Only a fresh install lays the disk out, so a server without the volume
  # refuses this config rather than lose Jarvis to it.
  system.preSwitchChecks.jarvis-data-volume = ''
    if [ ! -e ${luks} ]; then
      echo "this server has no encrypted data volume (${luks}); this config is for one installed with it"
      exit 1
    fi
  '';
}
