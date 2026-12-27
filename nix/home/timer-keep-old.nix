# Every timer-driven oneshot runs on its own schedule, not continuously.
# Without keep-old, sd-switch stops a running one whose unit file changed and
# starts it again synchronously, holding the switch until it finishes or
# sd-switch's 2-minute timeout trips.
# With keep-old, a running one finishes untouched, daemon-reload loads the new
# unit, and the next firing runs it.
{ config, lib, ... }:
let
  timerService = name: timer:
    let unit = timer.Timer.Unit or "${name}.service";
    in if builtins.isString unit && lib.hasSuffix ".service" unit then lib.removeSuffix ".service" unit else null;

  names = lib.unique (lib.filter (n: n != null)
    (lib.mapAttrsToList timerService config.systemd.user.timers));
in
{
  systemd.user.services = lib.genAttrs names (name: {
    Unit.X-SwitchMethod = lib.mkIf
      ((config.systemd.user.services.${name}.Service.Type or null) == "oneshot")
      (lib.mkDefault "keep-old");
  });
}
