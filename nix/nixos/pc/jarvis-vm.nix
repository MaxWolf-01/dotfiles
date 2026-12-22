# Jarvis's VM, and the wall between it and the rest of pc. What runs inside is
# ../jarvis/configuration.nix.
#
# Its disk is one LUKS image on the NVMe, whose key is on zephylux
# (secrets/creds/raw/jarvis-vm-luks). `hosts unlock pc` sends it to `jarvis-vm
# unlock` below, which opens the image and starts the VM; until then he is down
# and the image is ciphertext. /home and swap are not encrypted, so nothing the
# VM holds may reach them: its memory is never swapped nor dumped, and its
# console goes to a socket and not to pc's journal.
#
# What an escape would take is a bug in KVM or QEMU. The two ways the known ones
# went are closed: nested virtualization is off, and the VM's packets never enter
# pc's kernel as packets. QEMU has no network at all; it hands them to passt, which
# opens an ordinary socket of its own user for each connection, and the address
# filter on passt's unit decides where those may go.
{ pkgs, ... }:

let
  image = "/var/lib/jarvis-vm/disk.img";
  # Sparse: it takes the space the VM has written and not discarded.
  size = "60G";

  jarvis-vm = pkgs.writeShellApplication {
    name = "jarvis-vm";
    runtimeInputs = with pkgs; [ cryptsetup coreutils systemd socat ];
    text = ''
      usage() {
        cat <<'EOF'
      Jarvis's VM on this machine: its encrypted disk and its console. Runs as root.

      Usage: jarvis-vm create SYSTEM < KEY
             jarvis-vm unlock < KEY
             jarvis-vm console

        create   makes the disk, ${size} at most, encrypted with KEY, and writes
                 the raw disk image SYSTEM onto it. Refuses where a disk exists.
                 The disk is left open, and the VM down.
        unlock   opens the disk and starts the VM. What is already open or
                 running is left as it is.
        console  a root shell on the VM's serial console; Ctrl-] leaves it.

      KEY is read from stdin, as it is: a newline at its end is part of it.

      Example:
        sops -d creds/raw/jarvis-vm-luks | sudo jarvis-vm create main.raw
      EOF
      }
      die() { echo "jarvis-vm: $*" >&2; exit 1; }

      case "''${1:-} $#" in
        "create 2")
          [ -r "$2" ] || die "cannot read $2"
          [ ! -e ${image} ] || die "${image} exists already; nothing was changed"
          [ ! -e /dev/mapper/jarvis ] || die "a disk is open as /dev/mapper/jarvis; nothing was changed"
          key=$(cat; echo .) && key=''${key%.}
          [ -n "$key" ] || die "no key on stdin; nothing was changed"
          umask 077
          mkdir -p ${dirOf image}
          new=${image}.new
          rm -f "$new"
          undo() { cryptsetup close jarvis 2>/dev/null || true; rm -f "$new"; }
          trap undo EXIT
          truncate -s ${size} "$new"
          printf %s "$key" | cryptsetup luksFormat --batch-mode --type luks2 --key-file=- "$new"
          printf %s "$key" | cryptsetup open --key-file=- --allow-discards "$new" jarvis
          dd if="$2" of=/dev/mapper/jarvis bs=4M conv=fsync status=none
          mv "$new" ${image}
          trap - EXIT
          echo "jarvis-vm: made ${image}"
          ;;
        "unlock 1")
          [ -e ${image} ] || die "there is no ${image} to unlock; jarvis-vm create makes it"
          if [ -e /dev/mapper/jarvis ]; then
            cat > /dev/null
          else
            cryptsetup open --key-file=- --allow-discards ${image} jarvis
          fi
          systemctl start jarvis-vm.service
          echo "jarvis: disk unlocked, his VM is running"
          ;;
        "console 1")
          echo "jarvis-vm: Ctrl-] leaves the console; Enter shows its prompt" >&2
          exec socat -,raw,echo=0,escape=0x1d UNIX-CONNECT:/run/jarvis-vm/console
          ;;
        "-h 1"|"--help 1") usage ;;
        *) usage >&2; exit 2 ;;
      esac
    '';
  };

  # What both of the VM's processes are held to.
  confined = {
    User = "jarvis-vm";
    Group = "jarvis-vm";
    # What they hold is his: it stays out of pc's swap and out of core dumps.
    MemorySwapMax = 0;
    LimitCORE = 0;
    ProtectHome = true;
    InaccessiblePaths = [ "-/tank" ];
    ProtectSystem = "strict";
    ProtectProc = "invisible";
    PrivateTmp = true;
    NoNewPrivileges = true;
    CapabilityBoundingSet = "";
    ProtectKernelModules = true;
    ProtectKernelLogs = true;
    ProtectClock = true;
    LockPersonality = true;
  };
in
{
  users.users.jarvis-vm = { isSystemUser = true; group = "jarvis-vm"; };
  users.groups.jarvis-vm = { };

  environment.systemPackages = [ jarvis-vm ];
  security.sudo.extraRules = [{
    users = [ "max" ];
    commands = [{
      command = "/run/current-system/sw/bin/jarvis-vm unlock";
      options = [ "NOPASSWD" ];
    }];
  }];

  # /dev/kvm is the VM's alone: a KVM bug is a way to root for whoever may open it.
  # udevd sets a static node's mode anew whenever it starts, from every rule that
  # names the node, so this one names it as systemd's own (0666) does.
  services.udev.extraRules = ''
    KERNEL=="kvm", OWNER="jarvis-vm", GROUP="root", MODE="0600", OPTIONS+="static_node=kvm"
    ENV{DM_NAME}=="jarvis", OWNER="jarvis-vm", GROUP="root", MODE="0600"
  '';
  boot.extraModprobeConfig = "options kvm_amd nested=0";
  # The nix daemon, being root, would still offer its builders KVM, and a VM test
  # would fail half way instead of being refused.
  nix.settings.system-features = [ "nixos-test" "benchmark" "big-parallel" ];

  systemd.services.jarvis-vm = {
    description = "Jarvis's VM";
    requires = [ "jarvis-vm-net.service" ];
    after = [ "jarvis-vm-net.service" ];
    serviceConfig = confined // {
      ExecStart = toString [
        "${pkgs.qemu_kvm}/bin/qemu-system-x86_64 -name jarvis -no-user-config -nodefaults -display none"
        "-machine q35,accel=kvm,dump-guest-core=off -cpu host -smp 2 -m 3G"
        "-sandbox on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"
        "-drive if=none,id=disk,file=/dev/mapper/jarvis,format=raw,cache=none,aio=native,discard=unmap"
        "-device virtio-scsi-pci -device scsi-hd,drive=disk,logical_block_size=512"
        "-netdev stream,id=net,server=off,addr.type=unix,addr.path=/run/jarvis-vm-net/socket,reconnect-ms=1000"
        "-device virtio-net-pci,netdev=net"
        "-device virtio-rng-pci"
        "-chardev socket,id=console,path=/run/jarvis-vm/console,server=on,wait=off -serial chardev:console"
        "-qmp unix:/run/jarvis-vm/qmp,server=on,wait=off"
      ];
      # As a press of its power button, so that his containers stop in order.
      ExecStop = pkgs.writeShellScript "jarvis-vm-stop" ''
        printf '%s\n' '{"execute":"qmp_capabilities"}' '{"execute":"system_powerdown"}' \
          | ${pkgs.socat}/bin/socat -t 1 - UNIX-CONNECT:/run/jarvis-vm/qmp > /dev/null
        exec ${pkgs.util-linux}/bin/waitpid -e "$MAINPID"
      '';
      TimeoutStopSec = "3min";
      Restart = "on-failure";
      RuntimeDirectory = "jarvis-vm";
      RuntimeDirectoryMode = "0700";
      PrivateNetwork = true;
      RestrictAddressFamilies = "AF_UNIX";
      RestrictNamespaces = true;
      DevicePolicy = "closed";
      DeviceAllow = [ "/dev/kvm rw" "/dev/mapper/jarvis rw" ];
    };
  };

  systemd.services.jarvis-vm-net = {
    description = "The network of Jarvis's VM";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    serviceConfig = confined // {
      Type = "forking";
      # The addresses are QEMU's customary ones, rather than pc's own, which passt
      # would hand on. No port is forwarded in, and none leads to pc's loopback.
      # The resolver is Quad9's without a filter: the home's is behind the wall.
      ExecStart = toString [
        "${pkgs.passt}/bin/passt --socket /run/jarvis-vm-net/socket"
        "--ipv4-only --address 10.0.2.15 --netmask 24 --gateway 10.0.2.2 --dns 9.9.9.10"
        "--map-host-loopback none --map-guest-addr none --tcp-ports none --udp-ports none"
      ];
      Restart = "on-failure";
      RuntimeDirectory = "jarvis-vm-net";
      RuntimeDirectoryMode = "0700";
      PrivateDevices = true;
      # Every address that is not the internet's: pc itself, its containers, the
      # home network, the tailnet, multicast. IPv6 whole, since the home's
      # devices would have public addresses there.
      IPAddressDeny = [
        "0.0.0.0/8" "10.0.0.0/8" "100.64.0.0/10" "127.0.0.0/8" "169.254.0.0/16"
        "172.16.0.0/12" "192.168.0.0/16" "224.0.0.0/3" "::/0"
      ];
    };
  };
}
