# What pc's system gives lifelog: its volume, one LUKS image on the NVMe, with
# lifelog's store, the mail and WhatsApp copies and the picture store in it.
# Which jobs run on it, and where they find it: ../../home/lifelog.nix.
#
# Its key is on zephylux (secrets/creds/raw/lifelog-volume-luks). `hosts unlock
# pc` sends it to `lifelog-volume unlock` below; until then the image is
# ciphertext, and the mountpoint an empty folder of root's, which systemd made
# and no job can write a second store into. /home and swap are not encrypted, so nothing the
# volume holds may reach them.
{ pkgs, utils, ... }:

let
  image = "/var/lib/lifelog/volume.img";
  # Sparse: it takes the space lifelog has written and not deleted.
  size = "100G";
  mapped = "/dev/mapper/lifelog";
  mountpoint = "/home/max/lifelog";
  mountUnit = "${utils.escapeSystemdPath mountpoint}.mount";

  lifelog-volume = pkgs.writeShellApplication {
    name = "lifelog-volume";
    runtimeInputs = with pkgs; [ cryptsetup coreutils e2fsprogs systemd util-linux ];
    text = ''
      usage() {
        cat <<'EOF'
      Lifelog's encrypted volume on this machine, mounted at ${mountpoint}. Runs as root.

      Usage: lifelog-volume create < KEY
             lifelog-volume unlock < KEY

        create  makes the volume, ${size} at most, encrypted with KEY, and leaves
                it open and mounted. Refuses where one exists.
        unlock  opens the volume and mounts it. What is already open or mounted
                is left as it is.

      KEY is read from stdin, as it is: a newline at its end is part of it.

      Example:
        sops -d creds/raw/lifelog-volume-luks | sudo lifelog-volume create
      EOF
      }
      die() { echo "lifelog-volume: $*" >&2; exit 1; }

      case "''${1:-} $#" in
        "create 1")
          [ ! -e ${image} ] || die "${image} exists already; nothing was changed"
          [ ! -e ${mapped} ] || die "${mapped} is open already, with no ${image}; close it first: cryptsetup close lifelog"
          key=$(cat; echo .) && key=''${key%.}
          [ -n "$key" ] || die "no key on stdin; nothing was made"
          umask 077
          mkdir -p ${dirOf image}
          new=${image}.new
          rm -f "$new"
          undo() {
            umount ${mapped} 2>/dev/null || true
            cryptsetup close lifelog 2>/dev/null || true
            rm -f "$new"
          }
          trap undo EXIT
          truncate -s ${size} "$new"
          printf %s "$key" | cryptsetup luksFormat --batch-mode --type luks2 --key-file=- "$new"
          printf %s "$key" | cryptsetup open --key-file=- --allow-discards "$new" lifelog
          mkfs.ext4 -q -m 0 -L lifelog ${mapped}
          inside=$(mktemp -d)
          mount ${mapped} "$inside"
          chown max:users "$inside"
          chmod 700 "$inside"
          umount "$inside"
          rmdir "$inside"
          mv "$new" ${image}
          trap - EXIT
          systemctl start ${mountUnit}
          echo "lifelog-volume: made ${image}, mounted at ${mountpoint}"
          ;;
        "unlock 1")
          [ -e ${image} ] || die "there is no ${image} to unlock; lifelog-volume create makes it"
          if [ -e ${mapped} ]; then
            cat > /dev/null
          else
            cryptsetup open --key-file=- --allow-discards ${image} lifelog
          fi
          systemctl start ${mountUnit}
          ;;
        "-h 1"|"--help 1") usage ;;
        *) usage >&2; exit 2 ;;
      esac
    '';
  };
in
{
  environment.systemPackages = [ lifelog-volume ];
  security.sudo.extraRules = [{
    users = [ "max" ];
    commands = [{
      command = "/run/current-system/sw/bin/lifelog-volume unlock";
      options = [ "NOPASSWD" ];
    }];
  }];

  # noauto: no boot waits for the key. Its fsck and its clean unmount are systemd's.
  fileSystems.${mountpoint} = {
    device = mapped;
    fsType = "ext4";
    options = [ "noauto" "noatime" "discard" "nodev" "nosuid" ];
  };
}
