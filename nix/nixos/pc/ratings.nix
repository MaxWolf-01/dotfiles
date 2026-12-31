# max's ratings pages on pc (mx/bin/ratings in the agents repo, and
# picture-filter label, which serves his picture check set with it), kept from every other user of pc.
#
# ratings has no login: it trusts whoever reaches its port by one of the
# machine's own names. A connection from pc to an address of its own (loopback
# or its tailnet address) never meets the tailnet policy, so without the rule
# below a dispatch worker (agent-user.nix) opens max's pictures and writes his
# labels. Other machines on the tailnet still reach a page served on pc's
# tailnet address, as the tailnet policy lets them.
{ lib, ... }:
let
  # ratings serve's default port, which picture-filter label uses.
  port = 8790;
  # container-hub.nix's two rules, whose comments say why.
  own = "OUTPUT -p tcp --dport ${toString port} -m addrtype --dst-type LOCAL";
  refuse = "-j REJECT --reject-with tcp-reset";
  rules = [
    "${own} -m owner ! --uid-owner max ${refuse}"
    "${own} -m cgroup --path system.slice ${refuse}"
  ];
in
{
  networking.firewall = {
    extraCommands = lib.concatMapStrings (rule: "ip46tables -A ${rule}\n") rules;
    extraStopCommands = lib.concatMapStrings (rule: "ip46tables -D ${rule} || true\n") rules;
  };
}
