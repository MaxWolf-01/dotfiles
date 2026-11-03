# jarvis: Jarvis's VPS. The bot runs in Docker Compose from /opt/jarvis (a clone
# of MaxWolf-01/jarvis), its workspace in Docker volumes and /opt/jarvis-data;
# the jarvis repo's README says how it is deployed. This file is the host.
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

  # BuildKit lets its build cache grow to 75% of the disk before it reclaims
  # anything, so every `docker compose up --build` piles up. The cap is the only
  # lever that evicts, least recently used first, which keeps the newest
  # build's layers warm.
  systemd.services.docker-builder-prune = {
    description = "Cap Docker build cache at 5GB";
    requires = [ "docker.service" ];
    after = [ "docker.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.docker}/bin/docker builder prune --force --max-used-space 5GB";
    };
  };
  systemd.timers.docker-builder-prune = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "daily"; Persistent = true; };
  };
}
