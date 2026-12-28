# Without keep-old, sd-switch stops a running timer-driven oneshot whose unit
# file changed and starts it again synchronously, holding the switch until it
# finishes or sd-switch's 2-minute timeout trips.
# With keep-old, a running one finishes untouched, daemon-reload loads the new
# unit, and the next firing runs it.
{ config, lib, ... }:
{
  systemd.user.services = lib.mapAttrs (name: _: {
    Unit.X-SwitchMethod = lib.mkIf
      ((config.systemd.user.services.${name}.Service.Type or null) == "oneshot")
      (lib.mkDefault "keep-old");
  }) config.systemd.user.timers;
}
