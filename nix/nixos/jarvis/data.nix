# Everything of Jarvis's that is private, on one volume mounted at /data, and
# nothing of his running until it is there. Whatever mounts /data starts
# jarvis.target after it: on the Hetzner server that is the unlock (disk.nix).
# jarvis-data.target alone mounts his data and leaves him down.
#
# The services keep the paths they know, each bound to its directory on /data,
# so what reaches them from another machine (the push of the documents, the
# hypervisor's mailbox) needs to know nothing of the volume.
{ config, pkgs, lib, utils, ... }:

let
  # Path the services use -> its directory on /data and that directory's mode.
  # Docker's covers the workspace volume, the images and the containers' logs.
  bound = {
    "/var/lib/docker" = { from = "/data/docker"; mode = "0710"; };
    "/var/lib/jarvis" = { from = "/data/jarvis"; mode = "0700"; };
    "/opt/jarvis-data" = { from = "/data/documents-mirror"; mode = "0755"; };
    "/var/log/journal" = { from = "/data/journal"; mode = "2755"; };
  };
  needsData = { unitConfig.RequiresMountsFor = lib.attrNames bound; };
in
{
  fileSystems = lib.mapAttrs (_: dir: {
    device = dir.from;
    fsType = "none";
    options = [ "bind" "noauto" ];
  }) bound;

  systemd.targets.jarvis-data = {
    description = "Jarvis's data is mounted";
    unitConfig.RequiresMountsFor = lib.attrNames bound;
  };
  systemd.targets.jarvis = {
    description = "Jarvis is up";
    requires = [ "jarvis-data.target" ];
    after = [ "jarvis-data.target" ];
  };

  # Their services start Docker, which a restore needs down.
  systemd.timers.docker-prune.wantedBy = lib.mkForce [ "jarvis.target" ];
  systemd.timers.docker-builder-prune.wantedBy = lib.mkForce [ "jarvis.target" ];

  # With its socket up on a locked server, `docker` would hang on it.
  systemd.sockets.docker = needsData // { wantedBy = lib.mkForce [ "jarvis.target" ]; };

  systemd.services = {
    jarvis-data-dirs = {
      description = "The directories of Jarvis's data volume";
      requiredBy = [ "jarvis-data.target" ];
      before = [ "jarvis-data.target" ] ++ map (path: "${utils.escapeSystemdPath path}.mount") (lib.attrNames bound);
      unitConfig.RequiresMountsFor = "/data";
      serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
      script = lib.concatLines (lib.mapAttrsToList (_: dir: "${pkgs.coreutils}/bin/install -d -m ${dir.mode} ${dir.from}") bound);
    };

    docker = needsData // { wantedBy = lib.mkForce [ "jarvis.target" ]; };
    jarvis = needsData // { wantedBy = lib.mkForce [ "jarvis.target" ]; };

    # The journal stays in memory until its directory on /data is mounted.
    # systemd's own unit asks for the move at every boot, volume or no volume.
    systemd-journal-flush.enable = false;
    jarvis-journal = needsData // {
      description = "Move the journal from memory onto Jarvis's data volume";
      wantedBy = [ "jarvis-data.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${config.systemd.package}/bin/journalctl --flush";
        ExecStop = "${config.systemd.package}/bin/journalctl --smart-relinquish-var";
      };
    };
  };

  # The other two ways memory or scratch files of his reach a disk.
  systemd.coredump.settings.Coredump.Storage = "none";
  boot.tmp.useTmpfs = true;
}
