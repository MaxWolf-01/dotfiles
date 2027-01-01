# The hypervisor (`hv --help`, in the agents repo) on each machine that may lead. Every unit here runs on all of them, and hv itself
# sees to it that one machine has it: the one that leads (`leader --help`).
{ config, pkgs, lib, ... }:
let
  home = config.home.homeDirectory;
  hv = "${home}/repos/github/MaxWolf-01/agents/hypervisor/hv";
  environment = [
    # What starts hv; it finds the rest in the profile and the system by itself.
    "PATH=${lib.makeBinPath (with pkgs; [ bash coreutils openssh ])}"
    "SSH_AUTH_SOCK=%t/ssh-agent"
  ];
in
{
  # Where the hypervisor runs until the lead has first moved.
  xdg.configFile."hypervisor/host".text = "zephylux\n";

  containerHub.judgments = "${home}/.local/share/hypervisor/judgments.json"; # hypervisor/extension/src/queue.ts in the agents repo
  containerHub.rank = "${hv} rank";

  systemd.user.services.hv-keep = {
    Unit = {
      Description = "Start the hypervisor again after a boot and after a crash";
      After = [ "ssh-agent.service" "tmux-server.service" ];
      Wants = [ "ssh-agent.service" ];
    };
    Service = {
      Environment = environment ++ [ "TMUX_TMPDIR=%t" ];
      ExecStart = "${hv} keep";
      # The hypervisor runs in the tmux server, which outlasts this unit even where it was started from here.
      KillMode = "process";
      Restart = "on-failure";
      RestartSec = 30;
    };
    Install.WantedBy = [ "default.target" ];
  };

  # Jarvis's machine cannot open a connection to these, so he leaves the hypervisor's messages in an outbox there, and this
  # brings them into its inbox.
  systemd.user.services.hv-fetch = {
    Unit = {
      Description = "Bring Jarvis's messages into the hypervisor's inbox";
      After = [ "network-online.target" "ssh-agent.service" ];
      Wants = [ "network-online.target" "ssh-agent.service" ];
    };
    Service = {
      Type = "oneshot";
      Environment = environment;
      ExecStart = "${hv} fetch";
      TimeoutStartSec = "3min";
    };
  };

  systemd.user.timers.hv-fetch = {
    Unit.Description = "Jarvis's messages to the hypervisor (every 5 min)";
    Timer.OnCalendar = "*:0/5";
    Install.WantedBy = [ "timers.target" ];
  };
}
