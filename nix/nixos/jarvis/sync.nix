# The laptop's push of max's documents, with nobody there to touch a key: a
# login of its own, which a forced command holds to writing the documents
# mirror. It reads nothing back and reaches nothing else.
#
# The key belongs to no machine: whichever runs secrets/scripts/jarvis-sync holds
# the private half, from secrets/creds/raw/ssh-jarvis-sync, at ~/.ssh/jarvis-sync.
{ config, pkgs, lib, ... }:

let
  documents = "/opt/jarvis-data/documents";
  # The user whose files the documents are in Jarvis's container (its Dockerfile),
  # and max on the machine they come from.
  uid = 1000;
in
{
  options.jarvisSync.key = lib.mkOption {
    type = lib.types.str;
    default = lib.trim (builtins.readFile ./sync.pub);
    defaultText = "sync.pub, beside this file";
    description = "The public key of the push.";
  };

  config = {
    users.users.jarvis-sync = {
      isSystemUser = true;
      inherit uid;
      group = "jarvis-sync";
      # sshd runs the forced command through the user's shell.
      useDefaultShell = true;
      # A push of the open tabs may land while the half-hourly push runs, and
      # rrsync's lock would refuse whichever came second.
      openssh.authorizedKeys.keys = [ ''command="${pkgs.rrsync}/bin/rrsync -wo -no-lock ${documents}",restrict ${config.jarvisSync.key}'' ];
    };
    users.groups.jarvis-sync.gid = uid;
    systemd.services.jarvis-data-dirs.script = lib.mkAfter ''
      ${pkgs.coreutils}/bin/install -d -m 755 -o ${toString uid} -g ${toString uid} /data/documents-mirror/documents
    '';
  };
}
