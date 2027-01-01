# The machines: every host max runs, and the dispatch worker users on each, in
# the one list below. Home Manager writes it out as ~/.config/machines.json,
# which the host tools read (mx's `hosts --help` says what it reads of an
# entry); MACHINES_FILE points them at another copy.
# A machine the host tools learn of is an entry here. What a host needs beyond
# that lives elsewhere: its ssh alias in ./common.nix, and for a NixOS host
# its config in the flake, with a Home Manager config per worker user
# (./hosts/<host>-<user>.nix) and the hand-written half of that user's record,
# ./hosts/<host>-<user>/HOST.md, whose frontmatter this module writes. @BODY@
# there is the machine's tools and limits, ./hosts/<host>-worker-body.md, one
# file shared by every worker user on it.
#
# The hosts that run max's sessions (`sessions`) each run a container hub, and
# each one's hub relays every other trusted as much as it or less
# (./container-hub.nix), since relaying one means holding max's ssh login to
# it; a host is never handed a login to one it trusts more. The session copies
# follow the same rule (./session-copies.nix). hub.mwolf.dev
# (container-hub-address, in the agents repo's bin/) tries their hubs in the list's order and opens
# the first that answers, so the host up the most comes first.
{ config, lib, ... }:
let
  inherit (lib) mkOption types;

  worker = types.submodule {
    options = {
      user = mkOption {
        type = types.str;
        description = "The worker user's login; user@<machine> is its ssh destination and its name.";
      };
      account = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = ''
          The Claude account its claude is logged into. A user with none (max on
          the laptop) runs a worker on the dispatcher's own profile, so it takes
          a spawn on any account, but only from a dispatcher on that machine.'';
      };
      isolated = mkOption {
        type = types.bool;
        description = "Whether a worker here is kept from the rest of the machine, by a user of its own.";
      };
      has = mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "Capabilities a spawn may ask for that no probe reads off the machine.";
      };
      withholds = mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "Capabilities placement must not offer by itself, though the machine has them.";
      };
      placement = mkOption {
        type = types.nullOr (types.enum [ "first" "last" ]);
        default = null;
        description = "`first`: chosen before the others that can take the spawn; `last`: only when no other can.";
      };
    };
  };

  # One step of an unlock: a command run on the machine over ssh, handed a
  # secret on stdin, or the age key, or nothing.
  step = types.submodule {
    options = {
      run = mkOption {
        type = types.listOf types.str;
        description = "The command, run on the machine as max.";
      };
      secret = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "The secret it reads on stdin, by its name in secrets/creds/raw/.";
      };
      ageKey = mkOption {
        type = types.bool;
        default = false;
        description = "Whether it reads the age key on stdin, from SOPS_AGE_KEY_FILE.";
      };
    };
  };

  machine = types.submodule {
    options = {
      name = mkOption {
        type = types.str;
        description = "The machine's tailnet name, which every tool names it by.";
      };
      ssh = mkOption {
        type = types.str;
        description = "The ssh destination that reaches the machine as max (an alias of common.nix's ssh hosts).";
      };
      trust = mkOption {
        type = types.int;
        description = "How far the machine is trusted, higher being further.";
      };
      sessions = mkOption {
        type = types.bool;
        default = false;
        description = "Whether it runs max's sessions, and so a container hub.";
      };
      unlock = mkOption {
        type = types.listOf step;
        default = [ ];
        description = ''
          What it keeps locked after a boot, as the steps `hosts unlock <name>`
          runs in order to open it; none where nothing is locked. Each host's
          receiving end is its host-unlock-receive.'';
      };
      timers = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "The file of its timers, from the repo's root, whose restic backups it runs (`hosts backups`).";
      };
      queue = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "The path of `queue` there, on each machine that may lead (`leader --help`), which has ./queue.nix, ./drain.nix and ./hypervisor.nix; the first leads until the lead has moved.";
      };
      workers = mkOption {
        type = types.listOf worker;
        default = [ ];
        description = "The users dispatch sends workers to on it.";
      };
    };
  };

  # What no worker host will ever offer. Said of one that is off too, or a check that needs it would wait for that host.
  laptopOnly = [ "claude-shell" "agy-login" ];

  # A worker user's HOST.md frontmatter, every field it sets.
  frontmatter = host: w:
    lib.concatLines ([ "---" "host: ${host}" "user: ${w.user}" "isolated: ${lib.boolToString w.isolated}" ]
      ++ lib.optional (w.placement != null) "placement: ${w.placement}"
      ++ lib.optional (w.has != [ ]) "has: ${lib.concatStringsSep ", " w.has}"
      ++ lib.optional (w.withholds != [ ]) "withholds: ${lib.concatStringsSep ", " w.withholds}"
      ++ lib.optional (w.account != null) "account: ${w.account}"
      ++ [ "---" "" ]);

  names = map (m: m.name) config.machines;

  record = host: w:
    let own = builtins.readFile (./hosts + "/${host}-${w.user}/HOST.md"); in
    frontmatter host w + (if lib.hasInfix "@BODY@\n" own
      then builtins.replaceStrings [ "@BODY@\n" ] [ (builtins.readFile (./hosts + "/${host}-worker-body.md")) ] own
      else own);

  # The restic backups a timer file runs, by the name bin/restic-config-name gives each one's config.
  backups = timers: lib.unique (map (lib.concatStringsSep "-") (builtins.filter builtins.isList
    (builtins.split "backup/restic/([a-z0-9_-]+)/([a-z0-9_-]+)\\.conf" (builtins.readFile (../.. + "/${timers}")))));

  # The list's readers know no path of this repo, so it carries what they would look up here: each worker user's
  # record, printed when its host is down, the file each unlock secret is in, and the backups each machine runs.
  # A secret's path starts with `~`, since every host writes out the same list.
  written = map (m: removeAttrs m [ "timers" ] // {
    unlock = map (st: st // { secret = if st.secret == null then null else "~/.dotfiles/secrets/creds/raw/${st.secret}"; }) m.unlock;
    backups = lib.optionals (m.timers != null) (backups m.timers);
    workers = map (w: w // {
      record = builtins.replaceStrings [ "@TOOLCHAIN@" ] [ "(unknown: the tool list is spliced in on the host)" ] (record m.name w);
    }) m.workers;
  }) config.machines;
in
{
  options.lifelogOn = mkOption {
    type = types.enum [ "zephylux" "pc" ];
    default = "pc";
    description = "The machine that holds lifelog's store and runs its jobs (./lifelog.nix), one word for every host.";
  };

  options.machines = mkOption {
    type = types.listOf machine;
    description = "Every machine, in the order hub.mwolf.dev tries their hubs.";
    default = [
      {
        name = "pc";
        ssh = "pc";
        trust = 2;
        sessions = true;
        # The age key, the SSH key in the agent, the ZFS datasets, lifelog's volume while
        # lifelog is there, then the backups' catch-up (../nixos/pc/host-unlock.nix), and
        # Jarvis's VM.
        unlock = [
          { run = [ "host-unlock-receive" "age-key" ]; ageKey = true; }
          { run = [ "host-unlock-receive" "ssh-key" ]; secret = "ssh-passphrase-pc"; }
          { run = [ "host-unlock-receive" "zfs" "phone" ]; secret = "zfs-phone-general"; }
          { run = [ "host-unlock-receive" "zfs" "general" ]; secret = "zfs-phone-general"; }
          { run = [ "host-unlock-receive" "zfs" "encrypted" ]; secret = "zfs-encrypted"; }
        ] ++ lib.optional (config.lifelogOn == "pc")
          { run = [ "host-unlock-receive" "lifelog" ]; secret = "lifelog-volume-luks"; }
        ++ [
          { run = [ "host-unlock-receive" "finish" ]; }
          # Last, so that his VM failing to open holds nothing else up.
          { run = [ "host-unlock-receive" "jarvis" ]; secret = "jarvis-vm-luks"; }
        ];
        timers = "nix/home/pc-timers.nix";
        queue = "/home/max/repos/github/MaxWolf-01/agents/mx/bin/queue";
        workers = [
          { user = "agent"; account = "personal"; isolated = true; withholds = [ "gpu" ] ++ laptopOnly; }
          { user = "agent-hl"; account = "helferline"; isolated = true; withholds = [ "gpu" ] ++ laptopOnly; }
        ];
      }
      {
        name = "zephylux";
        ssh = "zephylux";
        trust = 2;
        sessions = true;
        timers = "nix/home/timers.nix";
        queue = "/home/max/repos/github/MaxWolf-01/agents/mx/bin/queue";
        # The laptop's GPU overheats under load.
        workers = [ { user = "max"; isolated = false; placement = "last"; has = [ "claude-shell" "agy-login" ]; withholds = [ "gpu" ]; } ];
      }
      {
        name = "xmg19";
        ssh = "xmg";
        trust = 1;
        # Its /home (../nixos/xmg19/home-unlock.nix).
        unlock = [ { run = [ "sudo" "host-unlock-receive" ]; secret = "xmg19-home-luks"; } ];
        workers = [
          { user = "agent"; account = "personal"; isolated = true; placement = "first"; withholds = laptopOnly; }
          { user = "agent-hl"; account = "helferline"; isolated = true; placement = "first"; withholds = laptopOnly; }
        ];
      }
    ];
  };

  options.machineRecords = mkOption {
    type = types.attrsOf types.str;
    readOnly = true;
    default = lib.listToAttrs (lib.concatMap
      (m: map (w: { name = "${w.user}@${m.name}"; value = record m.name w; }) m.workers)
      config.machines);
    description = "Each worker user's HOST.md, by user@host, its tool list still @TOOLCHAIN@.";
  };

  config = {
    assertions = [
      {
        assertion = lib.allUnique names;
        message = "machines names a machine more than once: ${lib.concatStringsSep ", " names}";
      }
    ] ++ map (m: {
      assertion = lib.allUnique (map (w: w.user) m.workers);
      message = "machines: ${m.name} lists a worker user more than once";
    }) config.machines
    ++ lib.concatMap (m: map (st: {
      assertion = st.secret == null || !st.ageKey;
      message = "machines: a step of ${m.name}'s unlock takes both a secret and the age key on stdin; it can read one";
    }) m.unlock) config.machines;

    xdg.configFile."machines.json".text = builtins.toJSON written;
  };
}
