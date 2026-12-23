# The Proton mailbox as a local Maildir: Proton Mail Bridge decrypts it and
# serves it over IMAP on 127.0.0.1:1143, mbsync pulls it into ~/data/proton-mail
# (bin/proton-mail-mirror, on a timer in lifelog.nix), and notmuch indexes it.
# The mirror also writes ~/data/proton-mail.headers.jsonl, the headers lifelog's
# mail view reads, outside the Maildir and so outside the backup: deleting it
# costs the next pull a full read. Beside it, proton-mail.arrivals.jsonl keeps
# when each mail first reached the mirror, which no copy says once a mail has
# moved folders; deleting it makes each mail moved before then arrive anew once,
# and Jarvis read it again as unread. The Maildir is plain files, one per message
# with its attachments inside, so it reads without Proton or Bridge, and restic
# backs it up.
#
# The mirror only pulls: nothing done to the local copy reaches Proton. Bridge
# itself still accepts IMAP writes and SMTP (127.0.0.1:1025) from anything
# holding the Bridge password, which any process running as max can decrypt.
#
# One-time login, while the service is stopped (Bridge refuses to run twice).
# On pc, where there is no desktop, `proton-bridge` stands for `protonmail-bridge`
# (bin/proton-bridge says why), each command runs through `lifelog-home`, and ~ is
# the lifelog home:
#   systemctl --user stop protonmail-bridge
#   protonmail-bridge --cli
#     login                         Proton password, then 2FA
#     info                          prints the Bridge password mbsync logs in with
#     cert export                   into ~/.config/proton-bridge/
#     exit
#   sops secrets/creds/raw/proton-bridge      paste the Bridge password
#   rm ~/.config/proton-bridge/key.pem
#   systemctl --user start protonmail-bridge
#   proton-mail-mirror
#
# mbsync knows a mail by the number this machine's Bridge gave it. A Bridge logged
# in anew numbers them anew, so its first pull goes into an empty Maildir.
#
# Bridge keeps its vault key in the GNOME keyring, on pc in bin/proton-bridge's, and
# its own encrypted cache in ~/.local/share/protonmail/bridge-v3; neither cache nor
# keyring is needed from a backup, since a new machine logs in again.
{ config, lib, pkgs, ... }:
let
  inherit (config.lifelog) here home;
  user = config.home.homeDirectory;
  onPc = config.lifelog.mount != null;
  maildir = "${home}/data/proton-mail";
in
{
  config = lib.mkMerge [
    (lib.mkIf here {
      services.protonmail-bridge.enable = true;

      home.packages = [ pkgs.isync pkgs.notmuch ];

      # Mirror, not archive: a message deleted on Proton leaves the Maildir on the
      # next run, and the restic snapshots keep what the Maildir held. "All Mail"
      # holds every message a second time. Labels/* and Starred do too, for the
      # messages they tag, and stay in because those copies are the labels.
      xdg.configFile."isyncrc".text = ''
        IMAPAccount proton
        Host 127.0.0.1
        Port 1143
        User maxwolf01@protonmail.com
        PassCmd "sops -d ${user}/.dotfiles/secrets/creds/raw/proton-bridge"
        TLSType STARTTLS
        # Bridge's certificate is self-signed; mbsync trusts it by exact match.
        CertificateFile ${home}/.config/proton-bridge/cert.pem

        IMAPStore proton-remote
        Account proton

        MaildirStore proton-local
        Path ${maildir}/
        Inbox ${maildir}/INBOX
        SubFolders Verbatim

        Channel proton
        Far :proton-remote:
        Near :proton-local:
        Patterns * !"All Mail"
        Sync Pull
        Create Near
        Remove Near
        Expunge Near
        SyncState *
      '';

      # The index lives outside the Maildir, so the backup carries mail, not a
      # database `notmuch new` rebuilds.
      xdg.configFile."notmuch/default/config".text = ''
        [database]
        path=${home}/.local/share/notmuch/proton
        mail_root=${maildir}

        [user]
        name=Max Wolf
        primary_email=max@mwolf.dev
        other_email=maxwolf01@protonmail.com

        # No inbox tag: `folder:INBOX` says where a message is, and the tag would
        # land on Sent and Archive too.
        [new]
        tags=unread;
        ignore=.mbsyncstate;.mbsyncstate.journal;.mbsyncstate.new;.mbsyncstate.lock;.uidvalidity

        [search]
        exclude_tags=deleted;spam;
      '';
    })

    (lib.mkIf (here && !onPc) {
      # mbsync creates the folders inside the Maildir but not the Maildir itself.
      # Every message in it is decrypted, so only max may read it. On pc
      # `lifelog-carry move` makes it, the dataset not being there at every switch.
      home.activation.protonMaildir = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        run mkdir -p ${maildir}
        run chmod 700 ${maildir}
      '';
    })

    (lib.mkIf (here && onPc) {
      # Home Manager's unit belongs to a desktop session, which pc has none of.
      systemd.user.services.protonmail-bridge = {
        Unit.After = lib.mkForce [ "network-online.target" ];
        Unit.Wants = [ "network-online.target" ];
        Install.WantedBy = lib.mkForce [ "default.target" ];
        Service = {
          Environment = [ "PATH=${lib.makeBinPath (with pkgs; [ bash coreutils util-linux jq gnupg pass protonmail-bridge ])}" ];
          ExecStart = lib.mkForce "${user}/.dotfiles/bin/lifelog-home -- ${user}/.dotfiles/bin/proton-bridge --noninteractive";
          MemorySwapMax = 0;
          LimitCORE = 0;
        };
      };
      home.packages = [ pkgs.gnupg pkgs.pass ];
    })

    # Where the mail is not, `notmuch` typed there still asks the machine that has it.
    (lib.mkIf (!here) {
      home.packages = lib.optional (config.lifelog.push == config.containerHub.host)
        (pkgs.writeShellScriptBin "notmuch" ''exec "${user}/.dotfiles/bin/lifelog-home" notmuch "$@"'');
    })
  ];
}
