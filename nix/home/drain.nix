# The drain runs background jobs out of what each subscription's week has left, inside the limits max sets (`drain --help`).
# It runs continuously on each machine that may lead, and waits until that machine leads (`leader --help`).
{ config, lib, ... }:
let
  home = config.home.homeDirectory;
  agents = "${home}/repos/github/MaxWolf-01/agents";
  onPc = config.containerHub.host == "pc";
in
{
  systemd.user.services.drain = {
    Unit = {
      Description = "The drain: background work out of each subscription's week";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Environment = [
        # The profile's bin comes before ~/.local/bin, so that claude is the wrapper in front of the real one.
        # ~/drain-run/now is the `now` of the job videos while that is a prototype.
        "PATH=${agents}/mx/bin:${home}/drain-run/now:${config.home.profileDirectory}/bin:${home}/.local/bin:/run/wrappers/bin:/run/current-system/sw/bin"
        "PYTHONUNBUFFERED=1"
        "SSH_AUTH_SOCK=/run/user/1000/ssh-agent"
        "CLAUDE_ACCOUNT_SWITCH=ignore"
      ] ++ lib.optionals onPc [
        # agy looks for its login in a file, where it is on pc, only when it takes itself to be run over ssh.
        "\"SSH_CONNECTION=127.0.0.1 0 127.0.0.1 22\""
        # Read until the lead has first moved, while the hypervisor is on the laptop.
        # Quoted whole: systemd splits an unquoted value at its spaces, and the remote PATH= in it would then override
        # this unit's own PATH.
        "\"DRAIN_TELL=ssh -o BatchMode=yes -o ConnectTimeout=20 zephylux PATH=$HOME/.nix-profile/bin:$PATH repos/github/MaxWolf-01/agents/hypervisor/hv tell --ping\""
      ];
      ExecStart = "${agents}/bin/drain run";
      # An item outlives the loop, and the next loop goes on with it.
      KillMode = "process";
      Restart = "on-failure";
      RestartSec = "30s";
    };
    Install.WantedBy = [ "default.target" ];
  };
}
