# The jobs of other machines that reach Jarvis's data with nobody there to touch
# a key. Each has a key of its own, which a forced command holds to that job:
#
#   sync     secrets/scripts/jarvis-sync writes the documents mirror; it reads
#            nothing back and reaches nothing else.
#   backup   backup/sshfs_backup.sh reads Jarvis's workspace; it writes nothing
#            and sees no other file.
#
# A key belongs to no machine: whichever runs the job holds the private half,
# from secrets/creds/raw/ssh-jarvis-<job>, at ~/.ssh/jarvis-<job>. The public
# halves are sync.pub and backup.pub beside this file. The hypervisor's mailbox
# (configuration.nix) is a third such key.
{ config, pkgs, lib, ... }:

let
  cfg = config.jarvisJobs;
  documents = "/opt/jarvis-data/documents";
  workspace = "/var/lib/docker/volumes/jarvis_jarvis-workspace/_data";

  # The user whose files the documents are in Jarvis's container (its Dockerfile),
  # and max on the machine they come from.
  uid = 1000;

  only = command: map (key: ''command="${command}",restrict ${key}'');

  # Root's reach over a file's mode, since the files are the container's users',
  # in a sandbox holding the workspace, read-only, and sftp-server's own closure.
  readWorkspace = pkgs.writeShellScript "jarvis-read-workspace" ''
    store=()
    while read -r path; do store+=(--ro-bind "$path" "$path"); done < ${pkgs.closureInfo { rootPaths = [ pkgs.openssh ]; }}/store-paths
    exec ${pkgs.bubblewrap}/bin/bwrap "''${store[@]}" \
      --ro-bind ${workspace} /workspace \
      --ro-bind ${pkgs.writeText "passwd" "root:x:0:0:::\n"} /etc/passwd \
      --dev /dev --unshare-ipc --unshare-pid --unshare-net --unshare-uts --unshare-cgroup \
      --cap-drop ALL --cap-add CAP_DAC_READ_SEARCH --die-with-parent --clearenv \
      ${pkgs.openssh}/libexec/sftp-server -R
  '';

  publicKey = name: lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = lib.optional (lib.pathExists (./. + "/${name}.pub")) (lib.trim (builtins.readFile (./. + "/${name}.pub")));
    description = "The public keys that may run the ${name} job.";
  };
in
{
  options.jarvisJobs = { sync = publicKey "sync"; backup = publicKey "backup"; };

  config = {
    users.users.jarvis-sync = {
      isSystemUser = true;
      inherit uid;
      group = "jarvis-sync";
      # sshd runs the forced command through the user's shell.
      useDefaultShell = true;
      openssh.authorizedKeys.keys = only "${pkgs.rrsync}/bin/rrsync -wo ${documents}" cfg.sync;
    };
    users.groups.jarvis-sync.gid = uid;
    systemd.services.jarvis-data-dirs.script = lib.mkAfter ''
      ${pkgs.coreutils}/bin/install -d -m 755 -o ${toString uid} -g ${toString uid} /data/documents-mirror/documents
    '';

    users.users.root.openssh.authorizedKeys.keys = only readWorkspace cfg.backup;
  };
}
