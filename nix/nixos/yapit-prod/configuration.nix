# yapit-prod: yapit.md's production server. The app runs as a single-node
# Docker Swarm stack behind Traefik and Cloudflare, deployed from the yapit
# repo (`make deploy`); its docs/vps-setup.md says how. This file is
# the host.
{ pkgs, ... }:

{
  imports = [ ../server-vm.nix ];

  networking.hostName = "yapit-prod";

  users.users.root.openssh.authorizedKeys.keys = [
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPyy5xWC5my4ZPkc7mUEPKi/SfqdUEeq12pMKo5D/D4p" # zephyrus
  ];

  # The stack idles at about 6.5 of the 8 GB.
  swapDevices = [{ device = "/var/lib/swapfile"; size = 8 * 1024; }];

  # Swarm ignores per-service security_opt, so no-new-privileges is set for every
  # container here instead.
  virtualisation.docker.daemon.settings.no-new-privileges = true;

  # Traefik, which Cloudflare reaches. Redis and Swarm's other published ports
  # stay on the tailnet, where the GPU workers reach Redis.
  dockerPublicFilter.allowedTCPPorts = [ 80 443 ];

  # sqlite3 reads the metrics DB.
  environment.systemPackages = with pkgs; [ sqlite ];

  # Keeps the Hetzner firewall's 80/443 rules to Cloudflare's address ranges.
  # deploy.sh copies the script to /opt/yapit; the env file beside it holds the
  # Hetzner token, the firewall's name and the alert mail settings.
  systemd.services.sync-cf-firewall = {
    description = "Sync Cloudflare's IP ranges into the Hetzner firewall";
    path = with pkgs; [ bash coreutils curl jq hcloud util-linux ];
    restartIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.bash}/bin/bash /opt/yapit/sync-cf-firewall.sh /opt/yapit/.env.firewall";
    };
  };
  systemd.timers.sync-cf-firewall = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "hourly"; Persistent = true; };
  };
}
