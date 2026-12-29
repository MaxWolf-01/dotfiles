# What starts the workers asked for on this machine (`queue --help`, of the mx plugin). The one whose entry in ./machines.nix
# names a `queue` also keeps the order of every machine's; any other goes on without it while it is away.
# The path unit starts `queue run` once something waits, and again after a boot; it ends by itself once nothing does.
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
      ];
      Restart = "on-failure";
      RestartSec = 30;
    };
  };
}
