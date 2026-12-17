# The DNS failover chain: resolved hands every name to dnsproxy-front, which
# asks Mullvad's filtering resolver through the exit node and falls back per
# query to dnsproxy-direct, the same resolver past the tunnel. What each piece
# is for and why each flag: bin/dns-failover-install, which installs the same
# chain on Ubuntu; docs/dns.md.
{ pkgs, lib, ... }:

let
  mullvad = "https://base.dns.mullvad.net/dns-query";
  bootstrap = "194.242.2.4:53";
  dnsproxy = "${pkgs.dnsproxy}/bin/dnsproxy";
  ip = "${pkgs.iproute2}/bin/ip";
  hardening = {
    Restart = "always";
    RestartSec = "2s";
    NoNewPrivileges = true;
    PrivateTmp = true;
    ProtectSystem = "strict";
    ProtectHome = true;
  };
  # The uid NixOS gave dnsproxy-direct is known only at run time.
  bypassOn = pkgs.writeShellScript "dnsproxy-direct-bypass" ''
    set -eu
    uid=$(${pkgs.coreutils}/bin/id -u dnsproxy-direct)
    ${ip} rule add uidrange $uid-$uid lookup main pref 5000
    ${ip} -6 rule add uidrange $uid-$uid lookup main pref 5000
  '';
  bypassOff = [
    "-+${ip} rule del pref 5000"
    "-+${ip} -6 rule del pref 5000"
  ];
in
{
  users.users.dnsproxy-direct = {
    isSystemUser = true;
    group = "dnsproxy-direct";
  };
  users.groups.dnsproxy-direct = { };

  systemd.services.dnsproxy-direct = {
    description = "Mullvad DoH forwarder that bypasses the tailscale tunnel";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = hardening // {
      User = "dnsproxy-direct";
      ExecStartPre = bypassOff ++ [ "+${bypassOn}" ];
      ExecStopPost = bypassOff;
      Environment = "DNS_UPSTREAM=${mullvad}";
      ExecStart = "${dnsproxy} -l 127.0.0.1 -p 5301 -u \${DNS_UPSTREAM} -b ${bootstrap} -f udp://194.242.2.4:53 --timeout=2s -v";
    };
  };

  systemd.services.dnsproxy-front = {
    description = "DNS front: Mullvad DoH via tunnel, per-query fallback to direct path";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = hardening // {
      DynamicUser = true;
      # In serviceConfig, which renders it unquoted: `dns-filter off` looks for
      # that line before it overrides it (bin/dns-filter).
      Environment = "DNS_UPSTREAM=${mullvad}";
      ExecStart = lib.concatStringsSep " " [
        "${dnsproxy} -l 127.0.0.1 -p 5300"
        "-u \${DNS_UPSTREAM}"
        "-u [/ts.net/]100.100.100.100:53"
        "-b ${bootstrap}"
        "-f 127.0.0.1:5301"
        "-f [/ts.net/]100.100.100.100:53"
        "--cache --timeout=1s"
      ];
    };
  };

  # The global ~. sends every name to the front alone; with no fallback
  # resolver, nothing unfiltered stands behind it.
  services.resolved = {
    enable = true;
    settings.Resolve = {
      DNS = [ "127.0.0.1:5300" ];
      Domains = [ "~." ];
      FallbackDNS = [ ];
    };
  };
  networking.networkmanager.dns = "systemd-resolved";

  # tailscaled stays out of the DNS path; MagicDNS names reach it through the front.
  services.tailscale.extraSetFlags = [ "--accept-dns=false" ];
}
