# jarvis: Jarvis's machine, a VM on pc (../pc/jarvis-vm.nix). The bot itself is
# the jarvis repo's NixOS module, which the flake imports; its README says where
# its data lives.
{ pkgs, agents, ... }:

let
  # The hypervisor's mailbox: the forced command of its ssh key, so that key
  # can leave Jarvis a message and collect Jarvis's, and do nothing else. The
  # script's header says how.
  mailbox = pkgs.writeScript "jarvis-mailbox" (builtins.readFile "${agents}/hypervisor/jarvis-mailbox");
in
{
  imports = [ ../server-vm.nix ./start.nix ./access.nix ./sync.nix ./backup.nix ];

  networking.hostName = "jarvis";

  users.users.root.openssh.authorizedKeys.keys = [
    ''command="${mailbox}",restrict ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMYzQltcACRv5ERjniQHwk49nz83S3iCks9UQweJLBmM hypervisor-jarvis''
  ];

  services.jarvis.enable = true;
  # Logged for four days first; the calls it refuses (node's io_uring, DuckDB's
  # and ffprobe's NUMA calls, runc's new mount API) all have fallbacks.
  services.jarvis.seccomp = "refuse";

  # The disk is built as an image (system.build.diskoImages) that holds the
  # system alone, and grows into the one pc gives it at the first boot.
  disko.devices.disk.main.imageSize = "12G";
  boot.growPartition = true;
  fileSystems."/".autoResize = true;
  swapDevices = [{ device = "/var/lib/swapfile"; size = 2 * 1024; }];

  # passt sends the VM's UDP from the same port on pc, where pc's own tailscaled
  # holds the default one.
  services.tailscale.port = 41642;

  # The VM's console is a socket on pc that only pc's root opens (`jarvis-vm
  # console`). It is the way in when the tailnet is not, so it asks for no login.
  boot.kernelParams = [ "console=ttyS0" ];
  services.getty.autologinUser = "root";
}
