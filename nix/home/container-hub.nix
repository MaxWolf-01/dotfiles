# container-hub: the one server every page an agent opens goes through, and the
# hub tab that shows max's sessions. It listens on a unix socket only max can
# open; `container-hub open` hands it each page there. What a unit is, how a page
# finds its own, and where the hub listens: container-hub --help. Up from
# login, so the hub tab is the way back to every unit after a reboot.
#
# `tailscale serve` puts the hub on the tailnet at
# https://<host>.tail710178.ts.net:8377/, so the phone opens it: the socket
# where a root unit serves it (pc), the loopback port where the hub's own user
# service does (the laptop), since serving a socket takes root. 8377 is a
# port Funnel cannot publish (it serves only 443, 8443 and 10000), so running
# `tailscale funnel` by mistake where `tailscale serve` was meant cannot put
# the hub on the internet. Which devices may open it is the tailnet policy's
# (secrets/tailscale/policy.hujson). pc's system config names the same port and
# socket (nix/nixos/pc/container-hub.nix); the tools find the socket as the
# hub's default, which this one is.
#
# The hub is a uv PEP 723 script, so uv resolves its deps at run. git reads the
# sessions' commits; curl fetches trellis on first use, and asks a page on
# another origin whether it allows framing; the tracker it reads comes from the
# newest mx plugin a base harness installed, and is a uv script too. The hub
# itself, mx's adapters it reads every session through and diffview come from
# the agents checkout. The agent hours its homepage draws are bin/agent-hours'.
#
# The hub types the user's answers into a session's tmux pane. It needs the
# tmux package the sessions' server runs, since a client speaks only its own
# server's protocol, and that server's socket, which tmux.nix puts under
# TMUX_TMPDIR=%t.
#
# Restart=always, not on-failure: any exit, a clean one included, leaves every
# agent's pages opening as plain tabs.
#
# A peer is another host's hub this one relays (the hub's --peer): every other
# host that runs max's sessions (./machines.nix) trusted as much as this one
# or less (that file says why). It is reached over ssh as max: ssh forwards
# the peer's socket to one here that only max can open, since ssh makes it 0600
# (StreamLocalBindMask) in a directory of his. Not over the peer's tailnet
# port: the tailnet policy cannot tell max's processes on pc from the dispatch
# workers beside them, so a grant from pc to that port would let a worker
# drive the peer's sessions, and the workers hold no ssh login to the peer.
# The forward is a unit of its own: a peer asleep or out of reach is ssh
# failing and trying again every 30s, while the hub shows what it last read of
# the peer.
#
# A peer that releases sessions to this host (container-hub --help) has
# them pulled at once by the hub, which starts the session-copies service
# (./session-copies.nix) rather than running a pull of its own: one place
# says how this host pulls, and a run under way is waited out, not doubled.
#
# The profiles the hub's start form offers are declared here, not in the hub:
# a change is a commit and a switch. The hub reads the file at each opening of
# the form, so a switch needs no restart of it.
{ config, pkgs, lib, ... }:
let
  cfg = config.containerHub;
  port = "8377";
  state = "${config.home.homeDirectory}/.local/state/container-hub";
  socket = "${state}/hub.sock";
  peerSocket = name: "${state}/peers/${name}.sock";
  scriptPath = lib.makeBinPath ((with pkgs; [ bash coreutils gnused perl uv git curl bun openssh ]) ++ [ config.programs.tmux.package ] ++ cfg.tools);
  dotfiles = "${config.home.homeDirectory}/.dotfiles";
  peers = cfg.peers;
in
{
  imports = [ ./machines.nix ./session-copies.nix ];

  options.containerHub = {
    loopback = lib.mkEnableOption ''
      the hub on 127.0.0.1:8377 as well, for a browser on this host. Every
      user of the host can open that port, so it is only for a host where all
      of them are max'';
    lifelog = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = ''
        The lifelog package the life items in the queue of what waits on max
        are read with (the hub's --lifelog). ./lifelog.nix sets it on the host
        that holds lifelog's store: a hub that relays this one lists them from here.'';
    };
    judgments = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "The file the queue of what waits on max is ranked by (the hub's --judgments).";
    };
    rank = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "The command that has what waits on max ranked now (the hub's --rank).";
    };
    url = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "The hub tab's address the tools open and link (the hub's --url); its loopback port where unset.";
    };
    tailnet = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = ''
        Where the hub's own service has `tailscale serve` put its loopback
        port on the tailnet (the hub's --tailnet). A host whose serve table a
        system unit owns (pc) serves the socket from there instead.'';
    };
    origins = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      readOnly = true;
      default = lib.optional cfg.loopback "http://127.0.0.1:${port}" ++ lib.filter (o: o != null) [ cfg.url cfg.tailnet ];
      description = "Every origin a browser on this host may have the hub's tab at, the one to open it at first.";
    };
    host = lib.mkOption {
      type = lib.types.str;
      description = "This host's name in `hosts`, which the hub tab shows its sessions under (the hub's --host).";
    };
    hosts = lib.mkOption {
      type = lib.types.attrsOf (lib.types.submodule {
        options = {
          ssh = lib.mkOption {
            type = lib.types.str;
            description = "Its `ssh` in ./machines.nix. Its hub listens where this host's does, under the same home.";
          };
          trust = lib.mkOption {
            type = lib.types.int;
            description = "Its `trust` in ./machines.nix.";
          };
        };
      });
      default = lib.listToAttrs (map (m: { inherit (m) name; value = { inherit (m) ssh trust; }; })
        (lib.filter (m: m.sessions) config.machines));
      description = "The hosts that run max's sessions, by name: the machines of ./machines.nix that run them.";
    };
    profiles = lib.mkOption {
      type = lib.types.attrsOf (lib.types.submodule {
        options = {
          dir = lib.mkOption {
            type = lib.types.str;
            description = "Its directory, `~` the home directory. One this host lacks is not offered here.";
          };
          paths = lib.mkOption {
            type = lib.types.listOf lib.types.str;
            default = [ ];
            description = "The directories it owns: a project under one starts under it, the longest one winning.";
          };
          colour = lib.mkOption {
            type = lib.types.enum [ "blue" "violet" "cyan" "rose" "olive" ];
            description = "Its colour in the hub tab.";
          };
          shared = lib.mkOption {
            type = lib.types.bool;
            default = false;
            description = "Its plan is others' too: the rail never says that what is left of it is about to lapse.";
          };
          hidden = lib.mkOption {
            type = lib.types.bool;
            default = false;
            description = "Retired: never offered when starting a session, its sessions still on the rail.";
          };
        };
      });
      default = {
        personal = { dir = "~/.claude"; colour = "blue"; };
        helferline = { dir = "~/.claude-helferline"; paths = [ "~/work/helferline" ]; colour = "violet"; shared = true; };
      };
      description = "The profiles a session starts under, by name.";
    };
    tools = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [ ];
      description = "This host's own tools the hub runs beside its own: `host-slots`, where the host counts worker slots, for the slots a move to it shows.";
    };
    defaultProfile = lib.mkOption {
      type = lib.types.str;
      default = "personal";
      description = "The profile a project no profile owns starts under.";
    };
    peers = lib.mkOption {
      type = lib.types.attrs;
      readOnly = true;
      default = lib.filterAttrs (name: peer: name != cfg.host && peer.trust <= cfg.hosts.${cfg.host}.trust) cfg.hosts;
      description = "The hosts of `hosts` this one relays and pulls session copies of (./session-copies.nix): every other one trusted as much as this one or less.";
    };
  };

  config.assertions = [
    {
      assertion = cfg.hosts ? ${cfg.host};
      message = "containerHub: host ${cfg.host} is none of containerHub.hosts (${lib.concatStringsSep ", " (lib.attrNames cfg.hosts)})";
    }
    {
      assertion = cfg.loopback || cfg.url != null;
      message = "containerHub: the hub needs an address a browser opens it at, its loopback port or a url";
    }
    {
      assertion = cfg.tailnet == null || cfg.loopback;
      message = "containerHub: tailnet serves the loopback port, so it needs loopback";
    }
    {
      assertion = cfg.profiles ? ${cfg.defaultProfile} && !cfg.profiles.${cfg.defaultProfile}.hidden;
      message = "containerHub: defaultProfile ${cfg.defaultProfile} is none of the shown profiles (${lib.concatStringsSep ", " (lib.attrNames cfg.profiles)})";
    }
  ];

  # where the hub reads them (PROFILES in container-hub)
  config.xdg.configFile."container-hub/profiles.json".text = builtins.toJSON {
    default = cfg.defaultProfile;
    inherit (cfg) profiles;
  };

  config.systemd.user.services = {
    container-hub = {
      Unit.Description = "The container hub: every page an agent opens, in its orchestrator's unit";
      Service = {
        ExecStart = lib.escapeShellArgs ([ "${config.home.homeDirectory}/repos/github/MaxWolf-01/agents/mx/bin/container-hub" "--socket" socket "--host" cfg.host
          "--agent-hours" "${dotfiles}/bin/agent-hours --json"
          "--drain" "env SSH_AUTH_SOCK=%t/ssh-agent ${config.home.homeDirectory}/repos/github/MaxWolf-01/agents/bin/drain" ]
          ++ lib.optionals cfg.loopback [ "--port" port ]
          ++ lib.optionals (cfg.url != null) [ "--url" cfg.url ]
          ++ lib.optionals (cfg.tailnet != null) [ "--tailnet" cfg.tailnet ]
          ++ lib.optionals (cfg.lifelog != null) [ "--lifelog" cfg.lifelog ]
          ++ lib.optionals (cfg.judgments != null) [ "--judgments" cfg.judgments ]
          ++ lib.optionals (cfg.rank != null) [ "--rank" cfg.rank ]
          ++ lib.optionals (peers != { }) ([ "--peer" ] ++ lib.mapAttrsToList (name: _: "${name}=${peerSocket name}") peers)
          ++ lib.optionals (peers != { }) [ "--pull" "${config.systemd.user.systemctlPath} --user start session-copies.service" ]
          ++ lib.optionals config.sessionCopies.workerHosts [ "--sort-purposes" "${config.systemd.user.systemctlPath} --user start --no-block sort-purposes.service" ]);
        # "-": the hub never waits on tailscale, so a laptop offline or with
        # tailscaled stopped keeps its hub. tailscale is the Ubuntu system
        # package in /usr/bin. max is its operator, which lets him proxy a port
        # without sudo, though not serve a socket.
        ExecStartPost = lib.optional (cfg.tailnet != null)
          "-/usr/bin/tailscale serve --bg --yes --https=${port} http://127.0.0.1:${port}";
        Environment = [ "PATH=${scriptPath}" "TMUX_TMPDIR=%t" ];
        Restart = "always";
        RestartSec = 2;
      };
      Install.WantedBy = [ "default.target" ];
    };
  } // lib.mapAttrs' (name: peer: lib.nameValuePair "container-hub-peer-${name}" {
    Unit = {
      Description = "The container hub's way to ${name}'s hub: its socket, forwarded over ssh";
      After = [ "ssh-agent.service" ];
      Wants = [ "ssh-agent.service" ];
      StartLimitIntervalSec = 0; # a peer asleep for a week is tried all week
    };
    Service = {
      ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p -m 700 ${state}/peers";
      # BatchMode: no prompt waits on nobody, so a key still locked after a
      # reboot is a failure tried again. ExitOnForwardFailure: an ssh that
      # could not make the socket exits rather than holding nothing.
      # StreamLocalBindUnlink: the socket a killed ssh left is made anew.
      # ForwardAgent twice: ssh checks that the agent socket path from
      # ./sudo-touch.nix exists even with forwarding off, and that check always
      # fails, which ExitOnForwardFailure turns into an exit. The first option
      # turns forwarding off, the second takes the path's place with one that
      # exists; for each, the first value ssh reads wins over the config's.
      ExecStart = lib.escapeShellArgs [ "${pkgs.openssh}/bin/ssh" "-N" "-oBatchMode=yes" "-oConnectTimeout=10"
        "-oServerAliveInterval=15" "-oServerAliveCountMax=3" "-oExitOnForwardFailure=yes"
        "-oForwardAgent=no" "-oForwardAgent=/dev/null"
        "-oStreamLocalBindUnlink=yes" "-L" "${peerSocket name}:${socket}" peer.ssh ];
      Environment = [ "SSH_AUTH_SOCK=%t/ssh-agent" ];
      Restart = "always";
      RestartSec = 30;
    };
    Install.WantedBy = [ "default.target" ];
  }) peers;
}
