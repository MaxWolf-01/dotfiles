# Where everything of Jarvis's that is private sits in his VM, and when he
# starts. It is all under /data. The services keep the paths they know, each
# bound to its directory there, so what reaches them from another machine (the
# push of the documents, the hypervisor's mailbox) needs to know nothing of it.
#
# A VM fresh from its image comes up with these directories empty and with him
# down, Docker included, so that his files can be copied in before he first runs
# on them. Once /data holds his `.env`, he starts with the VM.
{ pkgs, lib, ... }:

let
  # Path the services use -> its directory on /data and that directory's mode.
  # Docker's covers the workspace volume, the images and the containers' logs.
  bound = {
    "/var/lib/docker" = { from = "/data/docker"; mode = "0710"; };
    "/var/lib/jarvis" = { from = "/data/jarvis"; mode = "0700"; };
    "/opt/jarvis-data" = { from = "/data/documents-mirror"; mode = "0755"; };
  };
  needsData = { unitConfig.RequiresMountsFor = lib.attrNames bound; };
in
{
  fileSystems = lib.mapAttrs (_: dir: {
    device = dir.from;
    fsType = "none";
    options = [ "bind" "noauto" "x-systemd.requires=jarvis-data-dirs.service" ];
  }) bound;

  systemd.targets.jarvis-data = {
    description = "Jarvis's data is mounted";
    wantedBy = [ "multi-user.target" ];
    unitConfig.RequiresMountsFor = lib.attrNames bound;
  };
  systemd.targets.jarvis = {
    description = "Jarvis is up";
    requires = [ "jarvis-data.target" ];
    after = [ "jarvis-data.target" ];
  };

  # Their services start Docker, which a restore needs down, and so would its socket.
  systemd.timers.docker-prune.wantedBy = lib.mkForce [ "jarvis.target" ];
  systemd.timers.docker-builder-prune.wantedBy = lib.mkForce [ "jarvis.target" ];
  systemd.sockets.docker = needsData // { wantedBy = lib.mkForce [ "jarvis.target" ]; };

  systemd.services = {
    jarvis-data-dirs = {
      description = "The directories of Jarvis's data";
      # Mounts are part of early boot, before what a service waits for by default.
      unitConfig.DefaultDependencies = false;
      after = [ "systemd-remount-fs.service" ];
      serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
      script = lib.concatLines (lib.mapAttrsToList (_: dir: "${pkgs.coreutils}/bin/install -d -m ${dir.mode} ${dir.from}") bound);
    };

    # A condition on jarvis.target itself would still start what the target wants.
    jarvis-start = {
      description = "Start Jarvis where his data is";
      wantedBy = [ "multi-user.target" ];
      unitConfig.ConditionPathExists = "/data/jarvis/.env";
      serviceConfig = { Type = "oneshot"; ExecStart = "${pkgs.systemd}/bin/systemctl start --no-block jarvis.target"; };
    };

    docker = needsData // { wantedBy = lib.mkForce [ "jarvis.target" ]; };
    jarvis = needsData // { wantedBy = lib.mkForce [ "jarvis.target" ]; };
  };
}
