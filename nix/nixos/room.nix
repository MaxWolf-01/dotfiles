# The room each machine has for heavy runs and for workers (`room --help`, of the mx plugin): the list every user there
# shares, and the kernel's limit on what a worker runs without asking.
#
# A function of the worker users.
{ workers }:
{ lib, ... }:

let
  # What a worker's shell and each job of its may hold together with what they start, page cache apart, which the kernel
  # takes back. A heavy run has a scope of its own, room-*.scope, with the limit `room` gives it. The policy leaves the
  # worker alive where the kernel ends one of its commands; systemd's default ends the whole scope.
  light = ''
    [Scope]
    MemoryMax=3G
    MemorySwapMax=0
    OOMPolicy=continue
  '';
in
{
  # Sticky, as /tmp is: every user adds entries, and removes only their own. Under /run, so a boot, which has ended every
  # run, starts with it empty.
  systemd.tmpfiles.rules = [
    "d /run/room 1777 root root -"
    "f /run/room/lock 0644 root root -"
  ];

  home-manager.users = lib.genAttrs workers (_: {
    # By the first part of the scope's name: dispatch-* is a worker (mx's run-worker.sh), tmux-spawn-* a pane of tmux,
    # which each `job` has one of.
    xdg.configFile."systemd/user/dispatch-.scope.d/light.conf".text = light;
    xdg.configFile."systemd/user/tmux-spawn-.scope.d/light.conf".text = light;
    # Where a scope is full the kernel ends what a worker's shell started before the worker itself, which is at 500
    # (../home/worker.nix).
    programs.zsh.envExtra = lib.mkAfter ''
      if [[ -n $MX_SPAWNED ]]; then echo 1000 >/proc/self/oom_score_adj; fi
    '';
  });
}
