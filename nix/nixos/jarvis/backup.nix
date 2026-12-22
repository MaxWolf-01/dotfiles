# Jarvis backs himself up: his workspace, daily, into the restic repository
# restic-jarvis on rsync.net. The account there gives his key nothing but
#
#   restrict,command="rclone serve restic --stdio --append-only ./restic-jarvis"
#
# so whoever takes this server over can add snapshots and read them, and can
# neither delete nor overwrite one. pc copies the repository from there
# (backup/jarvis_repo_copy.sh) and notices when no new snapshot comes;
# pruning and restoring: secrets/backup/README.md.
#
# /data/backup holds what the job needs and nothing else does: `key`, made on
# this server and on no other machine, `password`, the repository's, and
# `known_hosts`, the storage's.
{ config, pkgs, lib, ... }:

let
  dir = "/data/backup";
  workspace = "/var/lib/docker/volumes/jarvis_jarvis-workspace/_data";
  # Restic reads the rest of a line as part of the pattern.
  excludes = pkgs.writeText "jarvis-backup-excludes" (lib.concatLines [
    # Model weights and uv's caches, Pythons and tools: all fetched again.
    "/workspace/.xdg/cache/*"
    "/workspace/.xdg/data/uv/python/*"
    "/workspace/.xdg/data/uv/tools/*"
    # What any project's tools make again.
    ".cache/*"
    "node_modules/*"
    ".venv/*"
    "venv/*"
    "__pycache__/*"
    ".mypy_cache/*"
    ".pytest_cache/*"
    ".ruff_cache/*"
  ]);
in
{
  options.jarvisBackup.to = lib.mkOption {
    type = lib.types.str;
    default = "zh5684@zh5684.rsync.net";
    description = "The ssh login whose forced command serves the repository.";
  };

  config = {
    systemd.services.jarvis-backup = {
      description = "Back up Jarvis's workspace, append-only";
      unitConfig.RequiresMountsFor = [ dir workspace ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      path = [ pkgs.restic pkgs.openssh ];
      environment = {
        RESTIC_REPOSITORY = "rclone:";
        RESTIC_PASSWORD_FILE = "${dir}/password";
        RESTIC_CACHE_DIR = "${dir}/cache";
      };
      # sshd runs the key's forced command whatever `serve` asks for. A link
      # that stops answering ends the run rather than hold it for ever.
      script = ''
        restic backup --host jarvis --compression max --exclude-file ${excludes} \
          -o rclone.program="ssh -F none -i ${dir}/key -o IdentitiesOnly=yes -o BatchMode=yes -o UserKnownHostsFile=${dir}/known_hosts -o ServerAliveInterval=60 ${config.jarvisBackup.to} serve" \
          /workspace
      '';
      serviceConfig = {
        Type = "oneshot";
        TimeoutStartSec = "6h";
        # The snapshots' path is Jarvis's own name for it, wherever Docker keeps it.
        BindReadOnlyPaths = [ "${workspace}:/workspace" ];
        ProtectSystem = "strict";
        ReadWritePaths = [ dir ];
        PrivateTmp = true;
      };
    };
    systemd.timers.jarvis-backup = {
      description = "Daily backup of Jarvis's workspace";
      wantedBy = [ "jarvis.target" ];
      timerConfig = { OnCalendar = "03:00"; Persistent = true; RandomizedDelaySec = "30m"; };
    };
  };
}
