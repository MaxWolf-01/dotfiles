# The queue of workers for every machine (`queue --help`, of the mx plugin), on the one machine whose entry in
# ./machines.nix names it. The path unit starts `queue run` once something waits, and again after a boot; it ends by
# itself once nothing does.
{ config, pkgs, lib, ... }:
let
  queue = (lib.findFirst (m: m.queue != null) null config.machines).queue;
in
{
  systemd.user.paths.mx-queue = {
    Unit.Description = "Workers wait in the queue";
    Path.PathExists = "%S/mx/queue/open";
    Install.WantedBy = [ "default.target" ];
  };

  systemd.user.services.mx-queue = {
    Unit = {
      Description = "Start the workers that wait, as machines have room";
      # A switch in the middle of a start would end it.
      X-SwitchMethod = "keep-old";
      After = [ "ssh-agent.service" ];
      Wants = [ "ssh-agent.service" ];
      StartLimitIntervalSec = 0;
    };
    Service = {
      ExecStart = "${queue} run";
      # A spawn it makes runs on the PATH of the session that asked for it.
      Environment = [
        "PATH=${lib.makeBinPath (with pkgs; [ bash coreutils git openssh uv ])}"
        "SSH_AUTH_SOCK=%t/ssh-agent"
      ];
      Restart = "on-failure";
      RestartSec = 30;
    };
  };
}
