{ pkgs, ... }:

{
  # A system unit, not a user one: fewest moving parts on a headless host (no
  # user-manager lingering, no ordering against tailscaled-set). It runs as max,
  # whose account can write the script: as root it would give that account root
  # without the touch sudo asks for. The operator grant (configuration.nix) covers `lock sign`.
  systemd.services.tailnet-lock-sign = {
    description = "Sign Mullvad exit nodes locked out by Tailnet Lock";
    after = [ "tailscaled.service" "network-online.target" ];
    wants = [ "network-online.target" ];
    path = [ pkgs.tailscale pkgs.jq pkgs.bash pkgs.coreutils ];
    restartIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      User = "max";
      ExecStart = "/home/max/.dotfiles/bin/tailnet-lock-sign";
    };
  };

  systemd.timers.tailnet-lock-sign = {
    description = "Periodic Tailnet Lock signing of Mullvad exit nodes";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "2m";
      OnUnitActiveSec = "15m";
      RandomizedDelaySec = "1m";
    };
  };
}
