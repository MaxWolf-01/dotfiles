# copyparty serves the media on the encrypted dataset to the tailnet, and runs
# ffmpeg over files downloaded from the web to thumbnail them. The service sees
# only the media (read-only), its own state, and its config, and exchanges
# packets only with tailnet addresses and loopback, so a file that takes over
# copyparty or ffmpeg can neither reach the rest of max's home nor send what it
# reads to the internet.
{ pkgs, lib, ... }:

let
  encrypted = "/home/max/data/encrypted";

  # 100.64.0.0/10 less 100.100.100.100, tailscaled's own DNS resolver, which
  # forwards any name it does not know to the internet: each prefix below is
  # the address with one bit past /10 flipped and the bits after it cleared.
  pow2 = n: if n == 0 then 1 else 2 * pow2 (n - 1);
  quad100 = ((100 * 256 + 100) * 256 + 100) * 256 + 100;
  dotted = a: lib.concatMapStringsSep "." (s: toString (lib.mod (a / pow2 s) 256)) [ 24 16 8 0 ];
  tailnetLessQuad100 = map
    (len: "${dotted (builtins.bitAnd (builtins.bitXor quad100 (pow2 (32 - len))) (pow2 32 - pow2 (32 - len)))}/${toString len}")
    (lib.range 11 32);
in
{
  systemd.services.copyparty = {
    description = "copyparty file server (tailnet-only)";
    after = [ "network-online.target" "tailscaled.service" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    # A locked dataset leaves its mountpoint empty; the unit is skipped then,
    # and `host-unlock-zfs encrypted` (host-unlock.nix) starts it once mounted.
    unitConfig.ConditionPathIsMountPoint = encrypted;
    # copyparty keeps its sessions and salts in $XDG_CONFIG_HOME/copyparty.
    environment.XDG_CONFIG_HOME = "${encrypted}/.copyparty";
    serviceConfig = {
      User = "max";
      Group = "users";
      LoadCredential = "copyparty.conf:/home/max/.dotfiles/secrets/copyparty.conf";
      ExecStart = "${pkgs.copyparty}/bin/copyparty -c %d/copyparty.conf";
      Restart = "on-failure";
      RestartSec = 10;

      ProtectHome = "tmpfs";
      BindReadOnlyPaths = [ "${encrypted}/media" ];
      BindPaths = [ "${encrypted}/.copyparty" ];
      ProtectSystem = "strict";
      PrivateTmp = true;
      PrivateDevices = true;

      # copyparty.conf binds an IPv4 address, so no IPv6 peer is ever needed.
      IPAddressDeny = "any";
      IPAddressAllow = [ "localhost" ] ++ tailnetLessQuad100;
      # No AF_UNIX: IPAddressDeny= does not filter it, and nscd's socket would
      # look a name up for the service, through a resolver that asks the internet.
      RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_NETLINK" ];

      NoNewPrivileges = true;
      CapabilityBoundingSet = "";
      ProtectProc = "invisible";
      ProtectClock = true;
      ProtectHostname = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectKernelLogs = true;
      ProtectControlGroups = true;
      RestrictNamespaces = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      SystemCallArchitectures = "native";
      SystemCallFilter = [ "@system-service" "~@privileged" ];
    };
  };

  # Allow max to manage this service without password
  security.sudo.extraRules = [{
    users = [ "max" ];
    commands = [
      { command = "/run/current-system/sw/bin/systemctl start copyparty.service"; options = [ "NOPASSWD" ]; }
      { command = "/run/current-system/sw/bin/systemctl stop copyparty.service"; options = [ "NOPASSWD" ]; }
      { command = "/run/current-system/sw/bin/systemctl restart copyparty.service"; options = [ "NOPASSWD" ]; }
    ];
  }];
}
