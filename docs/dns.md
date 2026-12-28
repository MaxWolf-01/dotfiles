# DNS

Filtered hosts resolve through Quad9 (`dns.quad9.net`, `9.9.9.9`), which refuses
malware and phishing domains; ads are left to the browsers' blockers (uBlock
Origin in Firefox, Shields in Brave). Mullvad ran the resolver
before it, which also blocked ads, and [shut it down](https://mullvad.net/en/blog/2026/9/3/shutting-down-our-public-encrypted-dns-servers-and-sponsoring-quad9-instead);
it stopped answering on 2026-12-14. Two mechanisms deliver it:

| Host | Path |
| --- | --- |
| zephylux | local failover chain, `bin/dns-failover-install` |
| phone | tailnet DNS: tailscaled forwards to Quad9 over DoH |
| xmg19 | unfiltered beyond Quad9's malware list: Quad9 over opportunistic DoT, and the LAN router |
| pc | unfiltered: the LAN router, via dhcpcd + resolvconf |
| jarvis | unfiltered: Quad9's `9.9.9.10`, which pc's `jarvis-vm-net` hands his VM |
| yapit-prod | unfiltered: the VPS's own resolver |

Quad9's services: <https://quad9.net/service/service-addresses-and-features>. The tailnet
config lives in `secrets/tailscale/dns.json`, pushed with `tailnet dns push`
(`bin/tailnet`); the failover chain names the same resolver in
`bin/dns-failover-install`.

## zephylux: the failover chain

systemd-resolved hands every name to a local dnsproxy front
(`127.0.0.1:5300`). It asks Quad9 over DoH through the exit node, and when that
fails, per query, two others at once: Quad9 past the tunnel, and Control D's
malware-blocking resolver, a different company. Mechanics and rationale: the
comments in `bin/dns-failover-install`.

What follows from the shape:

- A dead tunnel costs ~3 s per uncached lookup instead of an outage. The chain
  exists because tailnet DNS died three times in one day of tunnel trouble:
  `agent/tickets/dns-fails-closed-on-flaky-link.md`.
- A dead provider costs the same ~3 s per uncached lookup, answered by Control D.
- Every failure path still blocks malware domains.
- Queries carry the real source IP only while the tunnel path is failing.
- `~/logs/runs/vpn-line.jsonl` is the record of when the tunnel failed: the loss
  through the exit node and past it, a line per measurement (`vpn watch --help`).
  `journalctl -u dnsproxy-direct` holds only the lookups that failed past the
  tunnel too.
- tailscaled runs `--accept-dns=false` (a stored preference, survives
  reboots). MagicDNS still works: the front routes `ts.net` to tailscaled's
  internal resolver, which answers regardless of that preference.

## Tailnet DNS (phone)

tailscaled claims all DNS on a device that accepts tailnet DNS: applications
talk to the local stub, the stub hands everything to `100.100.100.100`, and
tailscaled forwards to Quad9 over DoH — the plain IPs in `dns.json` are
upgraded via its table of well-known DoH endpoints
(`net/dns/publicdns/publicdns.go`). On Android the same config arrives through
the Tailscale app; nothing is set in the phone's own Private DNS.

The nameserver is tailnet-wide because per-host does not work under a Mullvad
exit node. Every Mullvad exit node advertises the *unfiltered* resolver
`194.242.2.2` in the netmap:

```
tailscale debug netmap | jq '.Peers[] | select(.Name|test("mullvad")) | {Name, ExitNodeDNSResolvers}'
```

and tailscaled prefers that over host-local config. Tailnet resolvers arrive
as `nm.DNS.Resolvers` in `ipn/ipnlocal/node_backend.go`, where
`if len(nm.DNS.Resolvers) > 0 { addDefault(...) }` runs unconditionally — which
also means `fallbackResolvers` never apply, and DNS on these hosts fails
closed when the resolver is unreachable (the incident record in
`agent/tickets/dns-fails-closed-on-flaky-link.md` is the full analysis, source
references included).

Two consequences:

- Filtering cannot be scoped to the exit node; setting tailnet resolvers means
  tailscaled owns DNS on every network.
- It reaches every device that accepts tailnet DNS, servers included — on a
  server the blocklists are a liability: no browser to protect, and a blocked
  domain is a silent `NXDOMAIN`.

The servers are therefore opted out with `--accept-dns=false`. pc and xmg19
store it in `services.tailscale.extraSetFlags`; the VPSes do not run NixOS, so there it is
imperative state — re-apply with `ssh <host> tailscale set --accept-dns=false`
after any reinstall.

### What the opt-out costs

Tailnet names, in the system resolver only. On an opted-out host `getent hosts
yapit-prod` fails, and so does the FQDN — MagicDNS names are not in public DNS,
so the LAN router has no answer either. Every consumer that resolves through
glibc is affected, Docker containers included, and a container inherits none of
the host's workarounds: it gets the host's `/etc/resolv.conf` copied in, nothing
else.

tailscaled's resolver itself is untouched. `--accept-dns=false` only stops
tailscaled from pointing the OS at it; it keeps listening on `100.100.100.100`
and keeps answering:

```
ssh pc host yapit-prod.tail710178.ts.net 100.100.100.100  # -> 100.64.187.19
ssh pc host github.com 100.100.100.100                    # -> SERVFAIL
```

The SERVFAIL is the opt-out showing through: with no tailnet resolvers accepted
there is no upstream to forward to. That makes it a tailnet-only resolver with
no blocklists behind it — usable as the first entry in a resolver list, because
SERVFAIL (unlike NXDOMAIN) makes glibc, musl and Go all fall through to the next
nameserver.

When DoH is unreachable, tailscaled falls back to plain port 53
(`net/dns/resolver/forwarder.go`), where Quad9 still filters.

### No global `Domains=~.` beside tailscaled

On a host where tailscaled owns DNS, do not add a global `Domains=~.` resolver
in resolved. From `man systemd-resolved`: the best-matching routing domain
sends the query "to **all** DNS servers of any links or the globally
configured DNS servers associated with this best matching routing domain" — a
global `~.` and `tailscale0`'s `~.` both match, both are queried in parallel,
and an unfiltered answer can win. Filtering then looks completely broken while
`dig @100.100.100.100 isitblocked.org` still returns `NXDOMAIN`. (zephylux sets a global `~.` deliberately — there tailscaled is
out of the DNS path entirely.)

## Captive portals

Run `portal`. It drops the exit node (pre-login the portal blocks the tunnel,
so all traffic routed into it dies), opens the login page — by name when the
portal answers DNS, by gateway IP when it does not — and restores the VPN by
itself once real internet is detected.

On the phone: toggle Tailscale off in quick settings, log in, toggle it back.

## Is this domain blocked?

Quad9 answers a blocked name with NXDOMAIN, as it does a typo, and names no list.
`dns-blocked <domain>` tells the two apart by asking Quad9's unfiltered resolver
(`dns10.quad9.net`) as well: a name that exists there is a block.

To get past a block on zephylux, `dns-filter off [minutes]` asks Quad9's
unfiltered resolver instead for that long, then turns filtering back on by
itself; `dns-filter on` turns it back on at once.

For the other direction — what started being refused lately, and which of it
something on this machine keeps retrying — read
`~/Documents/dashboards/dns-vpn.html`. A newly blocked domain notifies nobody;
it waits on that page, alongside the exit-node changes `vpn` recorded.
`docs/monitoring.md` covers how that page is built and kept fresh.

## The exit node's delay

Mullvad's resolver was also what `vpn`'s watcher timed its connects against to
tell a slow exit node, the dot's amber.
It now connects to `am.i.mullvad.net` (`45.83.223.233:443`), which it already
pings for loss: the connect past the exit node shows this machine's real IP to
Mullvad alone, which sees it anyway. `vpn --help` says how the delay is measured.

## Verify

```
resolvectl query isitblocked.org       # blocked: "Name 'isitblocked.org' not found"
resolvectl query github.com            # resolves
dig @127.0.0.1 -p 5300 doubleclick.net # zephylux: what the front alone says
dig @127.0.0.1 -p 5301 github.com      # zephylux: the bypass path alone
resolvectl query pc                    # MagicDNS
tailscale dns status                   # resolvers the control plane handed this device
tailnet dns diff                       # live tailnet config vs the versioned file
```
