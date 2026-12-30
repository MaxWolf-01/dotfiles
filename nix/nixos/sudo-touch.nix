# sudo by a YubiKey touch, the server half: pam_rssh asks the ssh agent max
# forwards from the laptop (nix/home/sudo-touch.nix) to sign with one of the
# YubiKeys' ed25519-sk keys. `sufficient`, ahead of the password: no agent, no
# key in it, or no touch, and sudo asks for the password as before.
{ config, lib, pkgs, ... }:
let
  # A key left untouched gives up after its own wait, which nothing here can
  # lengthen, so sudo asks this many times in a row: a missed touch is asked for
  # again, and the password comes only after the last ask. The asks of one sudo
  # share a notification on the laptop (ssh-sk-askpass.sh).
  asks = 5;
  rssh = config.security.pam.services.sudo.rules.auth.rssh;
in
{
  security.pam.rssh = {
    enable = true;
    settings = {
      # Written here, so root-owned, and holding the sk keys alone: no file max
      # can write decides sudo. $ruser is the user who ran sudo.
      auth_key_file = "/etc/ssh/sudo-touch/$ruser";
      # The relay below, which passes the ask to the agent of the login that sudo
      # runs in. No way in for max's processes: whatever agent answers still has
      # to sign with a key auth_key_file lists.
      ssh_agent_addr = "/run/sudo-touch/$ruser";
      cue = true;
    };
  };
  security.pam.services.sudo.rssh = true;
  security.pam.services.sudo.rules.auth = lib.listToAttrs (map
    (i: lib.nameValuePair "rssh-again-${toString i}" {
      inherit (rssh) control modulePath settings;
      order = rssh.order + i;
    })
    (lib.range 1 (asks - 1)));
  # pam_rssh takes one address for every sudo, and each login has an agent socket
  # of its own. systemd holds this socket and starts the relay per connection.
  systemd.sockets.sudo-touch-relay = {
    description = "Where sudo asks for a YubiKey touch";
    wantedBy = [ "sockets.target" ];
    listenStreams = [ "/run/sudo-touch/max" ];
    socketConfig = {
      Accept = true;
      SocketUser = "max";
      SocketMode = "0600";
    };
  };
  systemd.services."sudo-touch-relay@" = {
    description = "Relay a sudo to the YubiKey agent of its login";
    # A relay that failed leaves no failed unit behind: its sudo went on without it.
    unitConfig.CollectMode = "inactive-or-failed";
    serviceConfig = {
      User = "max";
      ExecStart = "${pkgs.python3}/bin/python3 -I ${./sudo-touch-relay.py}";
      StandardInput = "socket";
      StandardOutput = "journal";
    };
  };
  programs.zsh.shellInit = builtins.readFile ./sudo-touch-login.zsh;

  environment.etc."ssh/sudo-touch/max".source = ../yubikey/sudo-sk-keys.pub;
}
