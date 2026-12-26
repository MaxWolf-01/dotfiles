# When Jarvis starts. A VM fresh from its image comes up with him down, Docker
# included, so that his files can be copied in before he first runs on them.
# Once /var/lib/jarvis holds his `.env`, he starts with the VM.
{ pkgs, lib, ... }:

let
  withJarvis = { wantedBy = lib.mkForce [ "jarvis.target" ]; };
in
{
  systemd.targets.jarvis.description = "Jarvis is up";

  # A condition on jarvis.target itself would still start what the target wants.
  systemd.services.jarvis-start = {
    description = "Start Jarvis where his data is";
    wantedBy = [ "multi-user.target" ];
    unitConfig.ConditionPathExists = "/var/lib/jarvis/.env";
    serviceConfig = { Type = "oneshot"; ExecStart = "${pkgs.systemd}/bin/systemctl start --no-block jarvis.target"; };
  };

  systemd.services.docker = withJarvis;
  systemd.services.jarvis = withJarvis;
  # Its socket starts Docker, and so do the services of these timers.
  systemd.sockets.docker = withJarvis;
  systemd.timers.docker-prune = withJarvis;
  systemd.timers.docker-builder-prune = withJarvis;
}
