# What starts the workers asked for on this machine (`queue --help`, of the mx plugin).
# The machine that leads (`leader --help`), one of those whose entry in ./machines.nix has a `queue`, holds the order of every machine's workers; the others go on without it while it is away.
# The path unit starts `queue run` once there is something to do, and again after a boot; it ends by itself once there is nothing.
{ config, pkgs, lib, ... }:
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
      ExecStart = "${config.home.homeDirectory}/repos/github/MaxWolf-01/agents/mx/bin/queue run";
      # A spawn it makes runs on the PATH of the session that asked for it. The machine it runs on is read without ssh, so
      # what that takes (room, tmux, pgrep) is looked for in the profile and the system.
      Environment = [
        "PATH=${lib.makeBinPath (with pkgs; [ bash coreutils git openssh uv ])}:${config.home.profileDirectory}/bin:/run/current-system/sw/bin:/usr/bin:/bin"
        "SSH_AUTH_SOCK=%t/ssh-agent"
        "TMUX_TMPDIR=%t"
      ];
      # A worker started on this machine may be the first in its tmux, whose server then runs in this unit and outlasts it.
      KillMode = "process";
      Restart = "on-failure";
      RestartSec = 30;
    };
  };
}
