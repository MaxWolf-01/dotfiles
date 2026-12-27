# Who gets into Jarvis's server over ssh, on whatever machine it is, and what checks there that a wish is max's.
# Root takes a touch of one of max's YubiKeys (nix/home/sudo-touch.nix is the
# laptop's side); sshd counts a signature only where the key was touched.
{ pkgs, ... }:

{
  users.users.root.openssh.authorizedKeys.keyFiles = [ ../../yubikey/sudo-sk-keys.pub ];

  # A refused login would otherwise shut its whole address out for a while, and
  # the laptop's unattended jobs come from the address its untouched logins do.
  # Only the tailnet reaches this sshd, so there are no guesses to slow down.
  services.openssh.settings.PerSourcePenalties = false;

  # Else Ghostty copies it over in a login of its own, which waits for a touch and hides that it does.
  environment.systemPackages = [ pkgs.ghostty.terminfo (pkgs.callPackage ../../touch-receipt.nix { }) ];

  # Shown before the login is decided, so it is what a refused one reads.
  services.openssh.extraConfig = ''
    Match User root
      Banner ${pkgs.writeText "jarvis-root-banner" ''
        jarvis: root logs in by a touch of max's YubiKey. If this login is refused, it needs max at his YubiKey: ask him, then run it again.
      ''}
  '';
}
