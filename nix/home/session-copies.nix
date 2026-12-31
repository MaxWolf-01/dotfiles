# session-copies: every 2 minutes, pull max's sessions from each host this
# one's hub relays (containerHub.peers, by the rule ./machines.nix
# states), into ~/.local/share/session-copies/<host>/<user>/. What a pull
# copies: `session-copies --help`, in mx's services/ (the agents checkout).
#
# The copies are what the hub reads of a host that does not answer, and what
# it forks from. On the laptop they also land in its working backup, which is
# how the transcripts of pc and the worker hosts reach a restic snapshot at
# all; so the laptop pulls the worker users too (sessionCopies.workerHosts),
# whom `hosts targets` names, so one whose host publishes a record
# is pulled without an edit here.
#
# Every 2 minutes because the copies stand in for a host while it is down, and
# a run with nothing new costs a file list per source. While the ssh key is
# locked after a reboot, every run is a skip. A host with nothing to pull has
# no unit.
#
# After each run a machine that may lead tidies up (`leader --help`): what it
# led before another took over is moved aside, and deleted after 30 days. The
# timer is Persistent, so a machine that was off that day does it once it boots.
{ config, pkgs, lib, ... }:
let
  cfg = config.sessionCopies;
  peers = config.containerHub.peers;
  home = config.home.homeDirectory;
  # session-copies is a uv script driving rsync over ssh, and asks mx's `hosts`,
  # another, for the worker users; jq for bin/run-log.
  path = lib.makeBinPath (with pkgs; [ bash coreutils uv rsync openssh jq ]);
  agents = "${home}/repos/github/MaxWolf-01/agents";
  mayLead = lib.any (m: m.name == config.containerHub.host && m.queue != null) config.machines;
  sources = lib.attrNames peers ++ lib.optional cfg.workerHosts "the worker hosts";
in
{
  options.sessionCopies.workerHosts = lib.mkEnableOption ''
    pulling every worker host's user as well (`hosts targets`), for
    the host whose backups keep their transcripts'';

  config = lib.mkIf (sources != [ ]) {
    systemd.user.services.session-copies = {
      Unit = {
        Description = "Pull the sessions of ${lib.concatStringsSep " and " sources} into session copies";
        After = [ "network-online.target" "ssh-agent.service" ];
        Wants = [ "network-online.target" "ssh-agent.service" ];
      };
      Service = {
        Type = "oneshot";
        Environment = [ "PATH=${path}" "SSH_AUTH_SOCK=%t/ssh-agent" ];
        ExecStart = lib.escapeShellArgs ([ "${agents}/mx/services/session-copies" ]
          ++ lib.optionals (peers != { }) ([ "--sources" ] ++ lib.mapAttrsToList (name: host: "${name}=${host.ssh}") peers)
          ++ lib.optional cfg.workerHosts "--worker-hosts"
          ++ [ "--run-log" "${home}/.dotfiles/bin/run-log" ]);
        # The first run copies every transcript a source has; later ones send
        # what changed. oneshot has no start timeout of its own, and a hung run
        # would make every later firing a silent no-op.
        TimeoutStartSec = "2h";
        Nice = 10;
        IOSchedulingClass = "idle";
      } // lib.optionalAttrs mayLead {
        # Post-stop, since that runs after a failed pull too: one source that cannot be pulled keeps nothing from its deletion.
        # What it moves is written by the hypervisor, in the tmux of this login, and by the drain, so both have to be found.
        ExecStopPost = "${pkgs.coreutils}/bin/env PATH=${path}:${config.home.profileDirectory}/bin:/run/current-system/sw/bin:/usr/bin:/bin TMUX_TMPDIR=%t ${agents}/bin/leader --tidy";
        # Each of the two has two minutes to end.
        TimeoutStopSec = "5min";
      };
    };

    systemd.user.timers.session-copies = {
      Unit.Description = "Session copies from ${lib.concatStringsSep " and " sources} (every 2 min)";
      Timer = {
        OnCalendar = "*:0/2";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
}
