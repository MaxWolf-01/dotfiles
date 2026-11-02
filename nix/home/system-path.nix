# Where the host's own programs live, for the PATHs HM units and scripts set:
# tailscale, journalctl, systemctl, gdctl and the like come with the system,
# not with Home Manager. Ubuntu keeps them in /usr; NixOS in its current system
# profile, with setuid programs (firejail, sudo) as wrappers in front of it.
{ config, lib, ... }:
{
  options.systemPath = lib.mkOption {
    type = lib.types.str;
    readOnly = true;
    description = "The host's system program directories, joined like PATH.";
    default =
      if config.targets.genericLinux.enable
      then "/usr/local/bin:/usr/bin"
      else "/run/wrappers/bin:/run/current-system/sw/bin";
  };
}
