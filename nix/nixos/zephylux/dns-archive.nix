# The DNS archive's collector, run from the secrets checkout as its own user,
# so that code running as max cannot tap resolved's query stream. What it
# records and why: secrets/dns-archive.md. On Ubuntu,
# secrets/scripts/dns-archive-install sets up the same unit.
{ config, pkgs, ... }:

let
  state = "/var/lib/dns-archive";
  collector = "${config.users.users.max.home}/.dotfiles/secrets/scripts/dns-archive";
  # Where the unit sees the collector. ProtectSystem=strict leaves / read-only
  # inside the unit, so the mount point has to exist beforehand.
  mountPoint = "/opt/dns-archive/dns-archive";
in
{
  users.users.dns-archive = {
    isSystemUser = true;
    group = "dns-archive";
  };
  users.groups.dns-archive = { };

  # Setgid to group max, so max reads the archive and dns-audit writes its
  # verdicts there without sudo.
  systemd.tmpfiles.rules = [
    "d ${state} 2770 dns-archive max -"
    "d /opt/dns-archive 0755 root root -"
    "f ${mountPoint} 0644 root root -"
  ];

  # The action otherwise falls back to auth_admin_keep, which needs a polkit
  # agent no unattended service has.
  security.polkit.extraConfig = ''
    polkit.addRule(function(action, subject) {
      if (action.id == "org.freedesktop.resolve1.subscribe-query-results" &&
          subject.user == "dns-archive") {
        return polkit.Result.YES;
      }
    });
  '';

  systemd.services.dns-archive = {
    description = "Record DNS lookups into the archive";
    after = [ "systemd-resolved.service" ];
    wants = [ "systemd-resolved.service" ];
    wantedBy = [ "multi-user.target" ];
    environment.DNS_ARCHIVE_DB = "${state}/archive.sqlite";
    serviceConfig = {
      User = "dns-archive";
      Group = "dns-archive";
      UMask = "0007";
      ExecStart = "${pkgs.python3}/bin/python3 ${mountPoint}";
      # systemd binds it as root before dropping to dns-archive, so the unit
      # reads the live script without /home/max becoming traversable to it.
      BindReadOnlyPaths = "${collector}:${mountPoint}";
      Restart = "always";
      RestartSec = "10s";
      # Exit 2 is the polkit refusal, which restarting cannot fix.
      RestartPreventExitStatus = 2;
      NoNewPrivileges = true;
      PrivateTmp = true;
      ProtectSystem = "strict";
      ReadWritePaths = state;
    };
  };
}
