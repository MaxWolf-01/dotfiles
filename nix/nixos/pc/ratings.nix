# max's ratings pages on pc (bin/ratings, and picture-filter label, which serves
# his picture check set with it), kept from every other user of pc.
#
# ratings has no login: it trusts whoever reaches its port by one of the
# machine's own names. A connection from pc to an address of its own (loopback
# or its tailnet address) never meets the tailnet policy, so without the rule
# below a dispatch worker (agent-user.nix) opens max's pictures and writes his
# labels. Other machines on the tailnet still reach a page served on pc's
# tailnet address, as the tailnet policy lets them.
{ ... }:
let
  # ratings serve's default port, which picture-filter label uses.
  port = 8790;
  # Locally sent, to an address of pc's own, from any user but max; the same
  # shape as container-hub.nix's rule, whose comments say why.
  rule = "OUTPUT -p tcp --dport ${toString port} -m addrtype --dst-type LOCAL -m owner ! --uid-owner max -j REJECT --reject-with tcp-reset";
in
{
  networking.firewall = {
    extraCommands = "ip46tables -A ${rule}";
    extraStopCommands = "ip46tables -D ${rule} || true";
  };
}
