# jarvis: Jarvis's VPS. The bot itself is the jarvis repo's NixOS module, which
# the flake imports; its README says where its data lives.
{ pkgs, agents, ... }:

let
  # The hypervisor's mailbox: the forced command of its ssh key, so that key
  # can leave Jarvis a message and collect Jarvis's, and do nothing else. The
  # script's header says how.
  mailbox = pkgs.writeScript "jarvis-mailbox" (builtins.readFile "${agents}/hypervisor/jarvis-mailbox");
in
{
  imports = [ ../hetzner-vps.nix ];

  networking.hostName = "jarvis";

  swapDevices = [{ device = "/var/lib/swapfile"; size = 4 * 1024; }];

  users.users.root.openssh.authorizedKeys.keys = [
    ''command="${mailbox}",restrict ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMYzQltcACRv5ERjniQHwk49nz83S3iCks9UQweJLBmM hypervisor-jarvis''
  ];

  services.jarvis.enable = true;
  # Logged for four days first; the calls it refuses (node's io_uring, DuckDB's
  # and ffprobe's NUMA calls, runc's new mount API) all have fallbacks.
  services.jarvis.seccomp = "refuse";
}
