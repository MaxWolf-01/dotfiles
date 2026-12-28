# max's container hub on the tailnet. The hub itself is his user service
# (nix/home/container-hub.nix), listening on a socket only he can open; this
# puts that socket on the tailnet at https://pc.tail710178.ts.net:8377/, the
# address the phone opens, and keeps every other user of pc off it.
#
# tailscaled also listens on pc's own tailnet addresses, for connections from
# pc itself, and those never meet the tailnet policy: without the rule below,
# a dispatch worker (agent-user.nix) reaches max's hub through that address
# and acts in his sessions. max's own processes reach it on the socket, or
# through this address as the rule lets them.
{ pkgs, lib, hostSlots, ... }:
let
  # The hub's port and socket, as nix/home/container-hub.nix gives them.
  port = 8377;
  socket = "/home/max/.local/state/container-hub/hub.sock";
  # Locally sent, to an address of pc's own, from any user but max. tcp-reset:
  # the connection is refused at once rather than left to time out. The
  # firewall's reload re-runs extraCommands, so the delete has the exact shape.
  own = "OUTPUT -p tcp --dport ${toString port} -m addrtype --dst-type LOCAL";
  refuse = "-j REJECT --reject-with tcp-reset";
  rules = [
    "${own} -m owner ! --uid-owner max ${refuse}"
    # Nor from a system unit that runs as max: copyparty and youtube-download open files from the web, and the hub
    # would hand whatever takes one of them over the sessions their sandbox keeps from it.
    "${own} -m cgroup --path system.slice ${refuse}"
  ];
in
{
  # The slots the hub tab shows for a move to pc.
  home-manager.users.max.containerHub.tools = [ hostSlots ];

  # On the serve table tailscale-serve.nix owns. tailscale serve does not check
  # the socket exists, so the line holds from boot, before max's user service
  # makes it.
  systemd.services.tailscale-serve.serviceConfig.ExecStart = [
    "${pkgs.tailscale}/bin/tailscale serve --bg --yes --https=${toString port} unix:${socket}"
  ];

  networking.firewall = {
    extraCommands = lib.concatMapStrings (rule: "ip46tables -A ${rule}\n") rules;
    extraStopCommands = lib.concatMapStrings (rule: "ip46tables -D ${rule} || true\n") rules;
  };
}
