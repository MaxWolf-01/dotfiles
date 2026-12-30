"""The world bin/vpn reaches through its ports, faked, and the ways a test drives bin/vpn in it.

A World is tailscaled, the network, the clock and Vesktop as one simulation,
in tailscaled's own shapes. It serves full status and prefs, sends a Prefs bus
message for every change of preferences, and pushes an engine update every
2 s with each live peer's byte counters and last handshake. Its Mullvad nodes
are Hosts. Each answers handshakes or not, carries traffic or not, is
blocked by Cloudflare or not, and adds some delay to a round trip. Time is the World's own. Waiting advances it,
and nothing sleeps.

The World records what happens in it as Entries, in order. There is one for
every step the watcher takes through a port that acts (a probe, a `tailscale
set`, a connect, a Discord check), for every change from outside, and for
each request's sending, disconnection and final line.

The World's port wiring, its drivers and the World a test builds are the only
code here that calls into bin/vpn. A test states what happens, and they call. The ports
also count what bin/vpn reads through them, and can play tailscaled not
answering, tailscale stopped, automatic mode slow to pick, and engine updates
out of phase with the first moment.

Loading this module points bin/vpn at a scratch directory for its runtime
files and its run log, at a tailscaled socket that hangs up, and at a
`tailscale` that fails. Both record being reached, and every driver fails
when either was, so code that bypasses the ports cannot reach the real VPN
unnoticed.
"""

import atexit
import hashlib
import socket
import threading
import heapq
import io
import itertools
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from typing import Any, Literal

from check import bin_module  # tests/ is on sys.path in every test that imports this

SCRATCH = Path(tempfile.mkdtemp(prefix="vpn-fakes-"))
atexit.register(shutil.rmtree, SCRATCH, ignore_errors=True)
(SCRATCH / "run").mkdir()
(SCRATCH / "bin").mkdir()
TAILSCALE_CALLS = SCRATCH / "tailscale-calls"
(SCRATCH / "bin" / "tailscale").write_text(
    f"#!/bin/sh\necho \"$*\" >> '{TAILSCALE_CALLS}'\n"
    "echo 'tests/vpn/fakes.py: bin/vpn ran tailscale instead of its Tailscaled port' >&2\nexit 1\n")
(SCRATCH / "bin" / "tailscale").chmod(0o755)
TAILSCALED_HITS: list[int] = [0]
"""Connections to the socket where bin/vpn looks for tailscaled. It hangs each up at once."""


def _hang_up(listener: socket.socket) -> None:
    while True:
        conn, _ = listener.accept()
        TAILSCALED_HITS[0] += 1
        conn.close()


_listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
_listener.bind(str(SCRATCH / "tailscaled.sock"))
_listener.listen(128)
threading.Thread(target=_hang_up, args=(_listener,), daemon=True).start()
os.environ["XDG_RUNTIME_DIR"] = str(SCRATCH / "run")
os.environ["RUN_LOG_DIR"] = str(SCRATCH / "runs")
os.environ["VPN_TAILSCALED_SOCKET"] = str(SCRATCH / "tailscaled.sock")
os.environ["PATH"] = f"{SCRATCH / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"


vpn = bin_module("vpn")

T0 = float(int(time.time()))
"""The World's first moment: the wall clock when this module loads."""
ENGINE_SECS = 2.0
"""How often tailscaled pushes an engine update."""
RTT = 0.05
"""One round trip to any node that answers."""
CONNECT_SECS = 3 * RTT
"""How long a TCP connect that succeeds takes."""
DEMAND = 1500
"""Bytes this machine's applications send through the exit node between two engine updates, unless a World
says otherwise. A node that carries traffic answers with twice that."""
SESSION_SECS = 120.0
"""WireGuard's REKEY_AFTER_TIME. Data for a node whose last handshake is younger than this goes over the session
it has, and starts no handshake."""
RETRY_SECS = 5.0
"""WireGuard's REKEY_TIMEOUT: how long it waits for a handshake response before it sends the initiation again."""
AFTER_SECS = 120.0
"""How long a run goes on after its last timed event."""
HANG_SECS = 1800.0
"""How far past a run's end the watcher may keep the World busy before it counts as hung."""

PC = "pc"
"""An exit node of this tailnet outside Mullvad."""


class Over(Exception):
    """The run reached its end with the watcher idle."""


class Hang(AssertionError):
    """The watcher kept the World busy long past the run's end."""


# --------------------------------------------------------------------------
# what the World is made of
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Host:
    """One Mullvad node, as it really is."""

    name: str
    country: str
    city: str
    online: bool = True
    """What the control server says."""
    answers: bool = True
    """Completes a WireGuard handshake."""
    carries: bool = True
    """Forwards traffic to the internet. Only a node that answers can."""
    blocked: bool = False
    """Cloudflare answers the Discord check through it with a 403."""
    handshook: bool = False
    """Completed a handshake before the World's first moment, whatever it does now."""
    leaks: bool = False
    """A connect through it answers although it carries nothing, as when the switch to it has not taken effect.
    Its own counters stay still."""
    discord_silent: bool = False
    """Discord does not answer through it, though it carries traffic and Cloudflare does not block it."""
    late: bool = False
    """Completes a handshake only on WireGuard's first retry, RETRY_SECS after it began, as a node does whose
    first initiation was lost."""
    adds_ms: float = 10.0
    """How much longer a TCP connect takes through it than past it, in ms."""
    loses_pct: float = 0.0
    """The share of the pings through it it loses, on top of those lost before they reach it, in percent."""

    @property
    def fqdn(self) -> str:
        return f"{self.name}.mullvad.ts.net"


Setting = tuple[str, str | None]
"""How the exit node is set, as ("pinned", node), ("automatic", its pick) or ("off", None)."""

StepKind = Literal["set", "probe", "connect", "discord"]
Kind = Literal["send", "disconnect", "finish", "outside", "auto-move", "set", "probe", "connect", "discord"]
STEPS = ("set", "probe", "connect", "discord")


@dataclass(frozen=True)
class Entry:
    kind: Kind
    """send, disconnect and finish are a request's. outside and auto-move are changes from outside. set, probe,
    connect and discord are steps the watcher took."""
    t: float
    before: Setting
    state: Setting
    """The exit node after the entry. For a connect or a Discord check, which take time, the exit node as the
    step began."""
    req: int | None = None
    """The request a send, disconnect or finish is about."""
    what: Any = None
    """For a send, the Ask. For a set or outside, the target. For a probe, the node. For a connect, whether it
    answered. For a discord, the verdict. For a finish, (ok, message). For an auto-move, the new pick."""
    logged: int | None = None
    """For outside and auto-move, how many node-log lines there were when it happened."""


# What happens in a World, at a time or after a step.


@dataclass(frozen=True)
class Ask:
    """A vpn command sends a request."""

    request: str
    place: str = ""


@dataclass(frozen=True)
class Outside:
    """A bare `tailscale set --exit-node=<target>`, run by an escape hatch or by max by hand."""

    target: str


@dataclass(frozen=True)
class AutoMoves:
    """Automatic mode, when on, picks another node by itself."""

    to: str


@dataclass(frozen=True)
class Dies:
    """A node stops answering and carrying."""

    name: str


@dataclass(frozen=True)
class Loses:
    """A node starts losing a share of the pings through it, in percent; none from 0."""

    name: str
    pct: float


@dataclass(frozen=True)
class LineLoses:
    """The line this machine is on starts losing a share of every ping, past the exit node or through it."""

    pct: float


@dataclass(frozen=True)
class Revives:
    name: str


@dataclass(frozen=True)
class Online:
    """The control server changes a node's online flag."""

    name: str
    online: bool


@dataclass(frozen=True)
class Disconnect:
    """The command whose request is running goes away, as on Ctrl-C."""


@dataclass(frozen=True)
class Vesktop:
    running: bool


@dataclass(frozen=True)
class Quiet:
    """tailscaled pushes no engine update for a while."""

    secs: float


@dataclass(frozen=True)
class BusGap:
    """The event bus carries nothing for a while, then reconnects. What changed meanwhile arrives as one change."""

    secs: float


@dataclass(frozen=True)
class Suspend:
    """The machine sleeps: the wall clock jumps, and everything due, the watcher's own wait included, is as far off
    after it as it was before."""

    secs: float


Happening = (Ask | Outside | AutoMoves | Dies | Loses | LineLoses | Revives | Online | Disconnect | Vesktop | Quiet
             | BusGap | Suspend)


@dataclass(frozen=True)
class AfterStep:
    """When the n-th step the watcher takes returns, counting from 1. With `kind`, the n-th step of that kind."""

    n: int
    kind: StepKind | None = None


@dataclass(frozen=True)
class At:
    """At this many seconds after the run starts."""

    secs: float


@cache
def key(name: str) -> str:
    return "nodekey:" + hashlib.sha256(name.encode()).hexdigest()


@cache
def stable_id(name: str) -> str:
    return "n" + hashlib.sha256(b"id" + name.encode()).hexdigest()[:12].upper() + "CNTRL"


def notify(**fields) -> dict:
    """A bus message as tailscaled sends it, with every field there and null where the message has nothing to say."""
    return {"Version": "1.102.4", "ErrMessage": None, "LoginFinished": None, "State": None, "Prefs": None,
            "NetMap": None, "Engine": None, "BrowseToURL": None, "PeerChangedPatch": None} | fields


def iso(t: float | None) -> str:
    if t is None:
        return "0001-01-01T00:00:00Z"
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------
# the World
# --------------------------------------------------------------------------


@dataclass
class Caller:
    """The command at the other end of one request."""

    world: "World"
    id: int
    lines: list[str] = field(default_factory=list)
    finishes: list[tuple[bool, str]] = field(default_factory=list)
    here: bool = True

    def say(self, line: str) -> None:
        if self.here:
            self.lines.append(line)

    def finish(self, ok: bool, message: str) -> None:
        self.finishes.append((ok, message))
        self.world.note("finish", req=self.id, what=(ok, message))

    def connected(self) -> bool:
        return self.here


class World:
    def __init__(self, hosts: list[Host], setting: Setting = ("off", None), *, auto_pick: str | None = None,
                 vesktop: bool = False, phase: float = 0.0):
        """`phase`: how long after the first moment tailscaled pushes its first engine update."""
        self.hosts = {h.name: h for h in hosts}
        self.mode, self.exit = setting
        self.auto_pick = auto_pick or (setting[1] if setting[0] == "automatic" else None) or hosts[0].name
        self.vesktop = vesktop
        self.now = T0
        self.rx: dict[str, int] = {}
        self.tx: dict[str, int] = {}
        self.handshake = {h.name: T0 - 90 for h in hosts if h.handshook}
        self.entries: list[Entry] = []
        self.callers: list[Caller] = []
        self.steps: dict[str | None, int] = {}
        self.after_step: dict[tuple[int, str | None], list[Happening]] = {}
        self.ready: list[object] = []
        self.schedule: list[tuple[float, int, Callable[[], None]]] = []
        self.seq = itertools.count()
        self.bus_down_until = 0.0
        self.slept = 0.0
        """How long the machine has been suspended, in all."""
        self.quiet_until = 0.0
        self.last_at = 0.0
        self.end = float("inf")
        self.idle = False
        """Whether the watcher is waiting at its top level, between two things it handles."""
        self.down = False
        """tailscaled does not answer."""
        self.running = True
        """tailscale is up, as prefs' WantRunning says."""
        self.demand = DEMAND
        """Bytes this machine's applications send through the exit node between two engine updates."""
        self.pick_delay = 0.0
        """How long automatic mode, once turned on, takes to pick a node, with no exit node in the status meanwhile."""
        self.report_delay = 0.0
        """How long the bus takes to report a change of prefs, which `tailscale set` has made by the time it returns."""
        self.status_reads = 0
        """Full status readings bin/vpn took through its port."""
        self.peerless_reads: list[float] = []
        """When bin/vpn read the status without peers, in seconds after the first moment. The watcher reads it once
        per look, and `vpn on` asking which node automatic mode picked reads it too."""
        self.egress_asks = 0
        """How often bin/vpn asked am.i.mullvad.net."""
        self.direct_ms: float | None = 15.0
        """How long a TCP connect past the exit node takes, in ms; None for one that fails, as with no network."""
        self.delays: list[float] = []
        """When bin/vpn measured the delay the exit node adds, in seconds after the first moment."""
        self.past_loss_pct: float | None = 0.0
        """The share of the pings past the exit node lost, in percent; None for pings that cannot go out."""
        self._runs: Path | None = None
        self.at(self.now + phase, self.engine_update)
        if self.exit is not None and self.answers(self.exit):
            self.handshake[self.exit] = self.now - 30
        self.ports = vpn.Ports(
            tailscaled=vpn.Tailscaled(status=self.read_status, peerless=self.peerless, prefs=self.read_prefs,
                                      set_exit_node=self.watcher_sets, bus=self.bus),
            network=vpn.Network(probe=self.probe, connect=self.connect, discord=self.discord, egress=self.egress,
                                delay=self.delay, loss=self.loss),
            clock=vpn.Clock(now=lambda: self.now, wait=self.wait),
            vesktop=lambda: self.vesktop,
        )

    @property
    def runs(self) -> Path:
        """The run-log directory the watcher writes this World's node log to."""
        if self._runs is None:
            self._runs = Path(tempfile.mkdtemp(prefix="runs-", dir=SCRATCH))
        return self._runs

    # --- what the World is

    def setting(self) -> Setting:
        return (self.mode, self.exit)

    def answers(self, name: str) -> bool:
        return name == PC or (name in self.hosts and self.hosts[name].answers)

    def carries(self, name: str | None) -> bool:
        return name == PC or (name in self.hosts and self.hosts[name].answers and self.hosts[name].carries)

    def in_session(self, name: str) -> bool:
        """Whether this machine has a WireGuard session with `name` young enough to send over without a handshake."""
        return self.handshake.get(name, float("-inf")) > self.now - SESSION_SECS

    def handshake_secs(self, name: str) -> float:
        """How long a handshake with `name` takes to complete, from its first initiation."""
        host = self.hosts.get(name)
        return (RETRY_SECS if host and host.late else 0.0) + RTT

    def peers(self) -> dict[str, dict]:
        peers = {}
        for i, h in enumerate(self.hosts.values()):
            ips = [f"100.64.{i // 250}.{i % 250 + 1}", f"fd7a:115c:a1e0::{i + 1:x}"]
            peers[key(h.name)] = {
                "ID": stable_id(h.name), "PublicKey": key(h.name), "HostName": h.name,
                "DNSName": f"{h.fqdn}.", "TailscaleIPs": ips if i % 2 else ips[::-1],
                "Online": h.online, "ExitNode": h.name == self.exit, "ExitNodeOption": True,
                "Location": {"Country": h.country, "CountryCode": h.name[:2].upper(), "City": h.city,
                             "CityCode": h.name.split("-")[1]},
                "RxBytes": self.rx.get(h.name, 0), "TxBytes": self.tx.get(h.name, 0),
                "LastHandshake": iso(self.handshake.get(h.name)),
            }
        peers[key(PC)] = {
            "ID": stable_id(PC), "PublicKey": key(PC), "HostName": PC, "DNSName": "pc.tail0000.ts.net.",
            "TailscaleIPs": ["100.100.0.1", "fd7a:115c:a1e0::ffff"], "Online": True, "ExitNode": self.exit == PC,
            "ExitNodeOption": True, "RxBytes": self.rx.get(PC, 0), "TxBytes": self.tx.get(PC, 0),
            "LastHandshake": iso(self.handshake.get(PC)),
        }
        return peers

    def status(self) -> dict:
        peers = self.peers()
        exit_peer = peers.get(key(self.exit)) if self.exit else None
        return {
            "BackendState": "Running",
            "Self": {"ID": "nSELFCNTRL", "HostName": "laptop", "DNSName": "laptop.tail0000.ts.net.",
                     "TailscaleIPs": ["100.100.0.2"], "Online": True},
            "Peer": peers,
            "ExitNodeStatus": {"ID": exit_peer["ID"], "Online": exit_peer["Online"],
                               "TailscaleIPs": exit_peer["TailscaleIPs"]} if exit_peer else None,
        }

    def read_status(self) -> dict | None:
        """The Tailscaled port's full status reading, counted."""
        self.status_reads += 1
        return None if self.down else self.status()

    def bus(self, mask: int):
        """The Tailscaled port's event bus, which carries nothing. The World hands its messages to `wait` instead."""
        yield from ()

    def peerless(self) -> dict | None:
        self.peerless_reads.append(round(self.now - T0, 2))
        return None if self.down else self.status() | {"Peer": None}

    def read_prefs(self) -> dict | None:
        return None if self.down else self.prefs()

    def prefs(self) -> dict:
        prefs = {"WantRunning": self.running, "ExitNodeID": stable_id(self.exit) if self.exit else "", "ExitNodeIP": "",
                 "ExitNodeAllowLANAccess": self.exit is not None}
        if self.mode == "automatic":
            prefs["AutoExitNode"] = "any"
        return prefs

    def resolve(self, target: str) -> Setting:
        """What `tailscale set --exit-node=<target>` sets."""
        if target == "":
            return ("off", None)
        if target == "auto:any":
            return ("automatic", self.auto_pick)
        want = target.removesuffix(".")
        for peer in self.peers().values():
            if want in (peer["HostName"], peer["DNSName"].removesuffix("."), peer["ID"], *peer["TailscaleIPs"]):
                return ("pinned", peer["HostName"])
        raise vpn.VpnError(f"tailscale set {target} failed: invalid value")

    # --- changes

    def note(self, kind: Kind, before: Setting | None = None, *, began: tuple[float, int] | None = None,
             **fields) -> Entry:
        """Record an entry. `began`, the time and entry index a step started at, files a step that took time
        where it started."""
        if before is None:
            before = self.setting()
        t, at = began or (self.now, len(self.entries))
        after = before if began else self.setting()
        entry = Entry(kind, t, before, after, **fields)
        self.entries.insert(at, entry)
        return entry

    def change(self, new: Setting) -> None:
        """Set the exit node as tailscaled does, and tell the bus. A new exit node that answers completes a
        handshake, whose initiation and response its counters count, unless the switch to it never takes effect
        (it leaks) or a session with it is young enough to go on with. Automatic mode picks its node `pick_delay` after it is turned on."""
        old, was = self.exit, self.mode
        if new[0] == "automatic" and was != "automatic" and self.pick_delay and new[1] is not None:
            pick, new = new[1], ("automatic", None)

            def picks() -> None:
                if self.mode == "automatic" and self.exit is None:
                    self.change(("automatic", pick))

            self.at(self.now + self.pick_delay, picks)
        self.mode, self.exit = new
        host = self.hosts.get(self.exit or "")
        if (self.exit is not None and self.exit != old and self.answers(self.exit) and not (host and host.leaks)
                and not self.in_session(self.exit)):
            self.handshake[self.exit] = self.now + self.handshake_secs(self.exit)
            self.tx[self.exit] = self.tx.get(self.exit, 0) + 148
            self.rx[self.exit] = self.rx.get(self.exit, 0) + 92
        report = notify(Prefs=self.prefs())
        if self.report_delay:
            self.at(self.now + self.report_delay, lambda: self.arrive(report))
        else:
            self.arrive(report)

    def watcher_sets(self, target: str) -> None:
        if self.down:
            raise vpn.VpnError(f"tailscale set {target or '(none)'} failed: tailscaled does not answer")
        new = self.resolve(target)
        before = self.setting()
        self.change(new)
        self.step("set", before, what=target)

    def happen(self, happening: Happening) -> None:
        before = self.setting()
        match happening:
            case Ask(request, place):
                caller = Caller(self, len(self.callers))
                self.callers.append(caller)
                self.note("send", req=caller.id, what=happening)
                self.arrive(vpn.Request(request=request, place=place,
                                        client=vpn.Client(say=caller.say, finish=caller.finish,
                                                          connected=caller.connected)))
            case Outside(target):
                new = self.resolve(target)
                if new != before:
                    self.change(new)
                    self.note("outside", before, what=target, logged=len(self.node_log()))
            case AutoMoves(to):
                self.auto_pick = to
                if self.mode == "automatic" and self.exit != to:
                    self.change(("automatic", to))
                    self.note("auto-move", before, what=to, logged=len(self.node_log()))
            case Dies(name):
                self.hosts[name] = replace(self.hosts[name], answers=False, carries=False)
            case Loses(name, pct):
                self.hosts[name] = replace(self.hosts[name], loses_pct=pct)
            case LineLoses(pct):
                self.past_loss_pct = pct
            case Revives(name):
                self.hosts[name] = replace(self.hosts[name], answers=True, carries=True)
            case Online(name, online):
                self.hosts[name] = replace(self.hosts[name], online=online)
                self.arrive(notify(PeerChangedPatch=[{"NodeID": int(stable_id(name)[1:7], 16), "Online": online}]))
            case Disconnect():
                running = next((c for c in self.callers if not c.finishes and c.here), None)
                if running is not None:
                    running.here = False
                    self.note("disconnect", req=running.id)
            case Vesktop(running):
                self.vesktop = running
            case Quiet(secs):
                self.quiet_until = self.now + secs
            case BusGap(secs):
                self.bus_down_until = self.now + secs
                self.at(self.bus_down_until, lambda: self.arrive(notify(Prefs=self.prefs())))
            case Suspend(secs):
                self.now += secs
                self.slept += secs
                self.schedule = [(t + secs, n, fn) for t, n, fn in self.schedule]

    def when(self, trigger: AfterStep | At, happening: Happening) -> None:
        match trigger:
            case AfterStep(n, kind):
                self.after_step.setdefault((n, kind), []).append(happening)
            case At(secs):
                self.at(T0 + secs, lambda: self.happen(happening))
                self.last_at = max(self.last_at, secs)

    def step(self, kind: StepKind, before: Setting | None = None, **fields) -> None:
        self.note(kind, before, **fields)
        for counted in (None, kind):
            self.steps[counted] = self.steps.get(counted, 0) + 1
            for happening in self.after_step.pop((self.steps[counted], counted), []):
                self.happen(happening)

    # --- the network

    def probe(self, ip: str) -> None:
        """The Network port's probe, which takes a tailnet IPv4 address; an IPv6 one reaches nothing. Over a
        session young enough to go on with, the datagram goes out alone and nothing answers it."""
        name = next((p["HostName"] for p in self.peers().values() if "." in ip and ip in p["TailscaleIPs"]), None)
        if name is not None and self.in_session(name):
            self.tx[name] = self.tx.get(name, 0) + 32
        elif name is not None:
            self.tx[name] = self.tx.get(name, 0) + 180
            if self.answers(name):
                self.handshake[name] = self.now + self.handshake_secs(name)
                self.rx[name] = self.rx.get(name, 0) + 92
        self.step("probe", what=name or ip)

    def connect(self, timeout: float) -> bool:
        began, before = (self.now, len(self.entries)), self.setting()
        through = self.exit
        carries = self.carries(through)
        leaks = through in self.hosts and self.hosts[through].leaks
        ok = carries or leaks
        if through is not None and not leaks:
            self.tx[through] = self.tx.get(through, 0) + 120
            if carries:
                self.rx[through] = self.rx.get(through, 0) + 120
        self.advance(self.now + (CONNECT_SECS if ok else timeout))
        self.step("connect", before, began=began, what=ok)
        return ok

    def discord(self) -> str:
        began, before = (self.now, len(self.entries)), self.setting()
        host = self.hosts.get(self.exit or "")
        if not self.carries(self.exit) or (host and host.discord_silent):
            verdict = "unreachable"
        elif host and host.blocked:
            verdict = "blocked"
        else:
            verdict = "clean"
        self.advance(self.now + 0.2)
        self.step("discord", before, began=began, what=verdict)
        return verdict

    def delay(self) -> Any:
        """The Network port's delay measurement. The connect through the exit node takes as much longer than
        `direct_ms` as the node adds, and fails without a network or through a node that carries nothing. A
        measurement whose connects succeed takes no time, since they take milliseconds; one that fails takes the
        connect timeout."""
        self.delays.append(round(self.now - T0, 2))
        direct = self.direct_ms
        host = self.hosts.get(self.exit or "")
        through = self.exit is None or self.carries(self.exit)
        tunnel = None if direct is None or not through else direct + (host.adds_ms if host else 0.0)
        if tunnel is None or direct is None:
            self.advance(self.now + vpn.DELAY_CONNECT_SECS)
        return vpn.Delay(tunnel, direct)

    def loss(self, through: bool) -> Any:
        """The Network port's loss measurement, past the exit node alone when not `through`. A ping through the
        exit node is lost where one past it is, and then where the node loses it; all are lost through a node that
        carries nothing, and none go out without a network. Those that come back take `direct_ms` past the node
        and 0, 1, 2 ms more in turn, and as much longer through it as the node adds. It takes no time, though the real one takes a second, or
        six when a ping is lost, so that the minutes the watcher measures at stay round."""
        past = self.past_loss_pct
        host = self.hosts.get(self.exit or "")
        carries = self.exit is None or self.carries(self.exit)
        tunnel = (None if past is None or not through else
                  100.0 - (100.0 - past) * (100.0 - (host.loses_pct if host else 0.0)) / 100 if carries else 100.0)

        def trips(pct: float | None, ms: float) -> tuple[float, ...]:
            return () if pct is None else tuple(ms + i % 3 for i in range(round(vpn.PINGS * (100 - pct) / 100)))

        direct = self.direct_ms or 0.0
        return vpn.Loss(tunnel, past, trips(tunnel, direct + (host.adds_ms if host else 0.0)), trips(past, direct))

    def egress(self) -> dict:
        self.egress_asks += 1
        if not self.carries(self.exit):
            return {}
        return {"ip": "185.0.0.1", "country": "", "city": "",
                "mullvad_exit_ip_hostname": self.exit if self.exit in self.hosts else None}

    # --- time

    def at(self, t: float, fn: Callable[[], None]) -> None:
        heapq.heappush(self.schedule, (t, next(self.seq), fn))

    def arrive(self, arrival: object) -> None:
        if self.now >= self.bus_down_until or not isinstance(arrival, dict):
            self.ready.append(arrival)

    def engine_update(self) -> None:
        if self.exit is not None and self.demand:
            self.tx[self.exit] = self.tx.get(self.exit, 0) + self.demand
            if self.carries(self.exit):
                self.rx[self.exit] = self.rx.get(self.exit, 0) + 2 * self.demand
        self.at(self.now + ENGINE_SECS, self.engine_update)
        if self.now < self.quiet_until:
            return
        live = {key(n): {"NodeKey": key(n), "TxBytes": self.tx.get(n, 0), "RxBytes": self.rx.get(n, 0),
                         "LastHandshake": iso(t)}
                for n, t in self.handshake.items() if t <= self.now}
        self.arrive(notify(Engine={"RBytes": sum(self.rx.values()), "WBytes": sum(self.tx.values()),
                                   "NumLive": len(live), "LiveDERPs": 1, "LivePeers": live}))

    def advance(self, until: float) -> None:
        while self.schedule and self.schedule[0][0] <= until:
            t, _, fn = heapq.heappop(self.schedule)
            self.now = max(self.now, t)
            fn()
        self.now = max(self.now, until)
        if not self.idle and self.now > self.end + HANG_SECS:
            raise Hang(f"the watcher was still busy {HANG_SECS:.0f} s after the run's last event")

    def wait(self, secs: float):
        """The Clock port's wait: the next arrival within `secs`, or None."""
        if self.idle and self.now >= self.end and not self.ready:
            raise Over
        awake_until = self.now - self.slept + max(secs, 0.0)
        while not self.ready:
            deadline = awake_until + self.slept
            if not self.schedule or self.schedule[0][0] > deadline:
                self.advance(deadline)
                return None
            self.advance(self.schedule[0][0])
        return self.ready.pop(0)

    # --- the node log

    def node_log(self) -> list["Line"]:
        path = self.runs / f"{vpn.NODE_UNIT}.jsonl"
        if not path.exists():
            return []
        return [line(json.loads(text)["stats"]) for text in path.read_text().splitlines()]


# --------------------------------------------------------------------------
# reading the node log
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    """One node-log line, as far as a test needs it."""

    event: str
    change: bool
    """Whether the line records a change of exit node."""
    outside: bool
    """Whether it records one the watcher did not make."""
    frm: str | None
    to: str | None


def line(stats: dict) -> Line:
    """Read a node-log line. `to` is where the exit node was after it, so a line from one node to another
    records a change."""
    event, frm, to = stats.get("event", ""), stats.get("from"), stats.get("to")
    return Line(event, event not in ("silent", "slow", "lossy") and frm != to, stats.get("by") == "outside", frm, to)


# --------------------------------------------------------------------------
# drivers: how bin/vpn is called in a World
# --------------------------------------------------------------------------


def nodes(world: World) -> dict[str, Any]:
    return {n.name: n for n in vpn.mullvad_nodes(world.status())}


def next_order(hosts: list[Host], current: str | None) -> list[str]:
    """Where `vpn next` goes from `current`, in walk order."""
    by_name = nodes(World(hosts))
    return [n.name for n in vpn.candidates(by_name.get(current), list(by_name.values()))]


def to_order(hosts: list[Host], place: str, current: str | None) -> list[str]:
    """Where `vpn to <place>` goes from `current`, in walk order."""
    by_name = nodes(World(hosts))
    everything = list(by_name.values())
    return [n.name for n in vpn.destinations(place, vpn.resolve(place, everything), by_name.get(current))]


def liveness(world: World) -> Any:
    live = vpn.Liveness(clock=world.ports.clock)
    live.learn(world.status())
    return live


def probe(world: World, names: list[str]) -> list[str]:
    """Handshake-probe the nodes named. Returns the ones that answered."""
    by_name = nodes(world)
    with driving(world):
        return [n.name for n in vpn.probe([by_name[n] for n in names], liveness(world), world.ports)]


def start(world: World) -> Any:
    return vpn.start_of(world.prefs(), world.status())


def bypassed() -> list[str]:
    """What reached tailscaled or `tailscale` other than through the ports, since the last look."""
    found = [f"{TAILSCALED_HITS[0]} connections to tailscaled's socket"] if TAILSCALED_HITS[0] else []
    TAILSCALED_HITS[0] = 0
    if TAILSCALE_CALLS.exists():
        found += [f"tailscale {call}" for call in TAILSCALE_CALLS.read_text().splitlines()]
        TAILSCALE_CALLS.unlink()
    return found


@contextmanager
def driving(world: World):
    """Log to this World's run-log directory, and fail if bin/vpn went around its ports meanwhile."""
    before = os.environ["RUN_LOG_DIR"]
    os.environ["RUN_LOG_DIR"] = str(world.runs)
    bypassed()
    try:
        yield
    finally:
        os.environ["RUN_LOG_DIR"] = before
    around = bypassed()
    assert not around, f"bin/vpn went around its ports: {around}"


def log_in_process() -> None:
    """Point bin/vpn's run log at an in-process writer of bin/run-log's lines instead of the script itself, for a
    test that makes thousands of them; starting bin/run-log for each costs more than the rest of a watcher run.
    A call that bin/run-log would refuse fails the test. tests/vpn/examples.test keeps the real one."""

    def log_run(unit: str, outcome: str, reason: str = "", stats: dict | None = None) -> None:
        assert re.fullmatch(r"[a-z0-9][a-z0-9._-]*", unit), f"bin/run-log refuses the unit name {unit!r}"
        assert outcome in ("ok", "skip", "fail"), f"bin/run-log refuses the outcome {outcome!r}"
        assert outcome == "ok" or reason, f"bin/run-log refuses a {outcome} without a reason"
        stats = json.loads(json.dumps({} if stats is None else stats))
        assert isinstance(stats, dict), f"bin/run-log refuses stats that are not a JSON object: {stats!r}"
        line = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "unit": unit, "outcome": outcome,
                "reason": reason or None, "stats": stats}
        logs = Path(os.environ["RUN_LOG_DIR"])
        logs.mkdir(parents=True, exist_ok=True)
        with open(logs / f"{unit}.jsonl", "a") as f:
            f.write(json.dumps(line) + "\n")

    vpn.log_run = log_run


def move(world: World, names: list[str], why: str, discord: bool) -> tuple[str, str | None]:
    """One move from where the exit node is now, through the nodes named. Returns the Outcome's kind and the
    node it pinned."""
    by_name = nodes(world)
    with driving(world):
        outcome = vpn.move(start(world), [by_name[n] for n in names], why, discord, lambda line: None,
                           lambda: None, liveness(world), world.ports)
    return outcome.kind, outcome.node.name if outcome.node else None


def run(world: World, script: list[tuple[AfterStep | At, Happening]]) -> World:
    """The watcher, started at the World's first moment, through everything the script makes happen and
    AFTER_SECS past its last timed event, stopping only while idle. Every request must have finished, once."""
    for trigger, happening in script:
        world.when(trigger, happening)
    world.end = T0 + world.last_at + AFTER_SECS
    world.arrive(notify(Prefs=world.prefs()))
    watching(world, vpn.handle, vpn.Watch(live=vpn.Liveness(world.ports.clock)), 0.0)
    unfinished = {c.id: len(c.finishes) for c in world.callers if len(c.finishes) != 1}
    assert not unfinished, f"requests that did not finish exactly once, with their final lines counted: {unfinished}"
    return world


def watching(world: World, step: Callable[[Any, Any, Any], float], w: Any, due: float) -> float:
    """The watcher's loop. It waits for what arrives and hands it to `step`, until the World's end finds the
    watcher idle, and returns the seconds the last step asked to wait. What the watcher prints to its journal is
    dropped."""
    with driving(world), redirect_stdout(io.StringIO()):
        try:
            while True:
                world.idle = True
                arrival = world.wait(due)
                world.idle = False
                due = step(w, arrival, world.ports)
        except Over:
            pass
        finally:
            world.idle = False
    return due


@dataclass
class Watcher:
    """The watcher in a World. `until` runs it to a moment of the World's time and leaves it idle there, so a test
    can look, change the World and run it on."""

    world: World
    w: Any = field(init=False)
    due: float = 0.0

    def __post_init__(self) -> None:
        self.w = vpn.Watch(live=vpn.Liveness(self.world.ports.clock))

    def until(self, secs: float) -> "Watcher":
        """Run the watcher until `secs` after the World's first moment, stopping only while idle."""
        self.world.end = T0 + secs
        self.due = watching(self.world, vpn.handle, self.w, self.due)
        return self


# --- the peers, and the World the watcher cases build over them


def peer(name, country, city, online=True):
    return {
        "ID": f"id-{name}",
        "HostName": name,
        "DNSName": f"{name}.mullvad.ts.net.",
        "Online": online,
        "ExitNode": False,
        "ExitNodeOption": True,
        "Location": {"Country": country, "City": city},
    }


# Out of order on purpose, so the sorting is visible. Frankfurt has a node after
# the current one, an offline one between, and one before it to wrap around to.
PEERS = [
    peer("de-fra-wg-202", "Germany", "Frankfurt"),
    peer("se-sto-wg-001", "Sweden", "Stockholm"),
    peer("de-fra-wg-401", "Germany", "Frankfurt"),
    peer("nl-ams-wg-001", "Netherlands", "Amsterdam"),
    peer("de-fra-wg-001", "Germany", "Frankfurt"),
    peer("de-fra-wg-002", "Germany", "Frankfurt", online=False),
    peer("ch-zrh-wg-001", "Switzerland", "Zurich"),
    peer("de-dus-wg-101", "Germany", "Dusseldorf"),
    peer("us-ash-wg-001", "USA", "Ashburn, VA"),
    peer("at-vie-wg-001", "Austria", "Vienna"),
    peer("de-ber-wg-001", "Germany", "Berlin"),
    peer("se-got-wg-001", "Sweden", "Gothenburg"),
]
LAPTOP = {"ID": "id-laptop", "HostName": "laptop", "DNSName": "laptop.tail0000.ts.net.",
          "Online": True, "ExitNode": False, "ExitNodeOption": False}


def status(exit_name=None, online=True):
    """A full status reading with `exit_name` as the exit node, or none."""
    peers = {p["ID"]: dict(p) for p in PEERS + [LAPTOP]}
    if exit_name is None:
        return {"BackendState": "Running", "Peer": peers, "ExitNodeStatus": None}
    peers[f"id-{exit_name}"]["ExitNode"] = True
    return {"BackendState": "Running", "Peer": peers, "ExitNodeStatus": {"ID": f"id-{exit_name}", "Online": online}}


HOSTS = [Host(p["HostName"], p["Location"]["Country"], p["Location"]["City"], online=p["Online"])
         for p in PEERS]
EVERYTHING = frozenset(h.name for h in HOSTS)
# Frankfurt as it was live on 2026-09-25: fifteen nodes in four provider series.
FRANKFURT = [Host(f"de-fra-wg-{n}", "Germany", "Frankfurt")
             for n in "001 002 003 004 005 101 102 103 104 201 202 203 404 405 406".split()]
WORLDS: list[World] = []
"""Every World `world()` builds, for a test's closing check that none of them asked am.i.mullvad.net."""


def world(exit_name="de-fra-wg-202", *, automatic=False, blocked=(), dead=(), offline=(), mute=(), inert=(),
          vesktop=True, auto_pick="de-fra-wg-001", phase=0.0):
    """The fake network of PEERS, the exit node pinned to `exit_name` (or on automatic mode, or off for
    None). `dead` nodes answer nothing, `inert` ones answer handshakes and carry nothing, `mute` ones carry
    traffic but Discord does not answer through them. The dot's state file starts out absent."""
    hosts = [replace(h, blocked=h.name in blocked, answers=h.name not in dead,
                     carries=h.name not in dead and h.name not in inert,
                     online=h.online and h.name not in offline, discord_silent=h.name in mute) for h in HOSTS]
    setting = ("off", None) if exit_name is None else ("automatic" if automatic else "pinned", exit_name)
    wd = World(hosts, setting, auto_pick=auto_pick, vesktop=vesktop, phase=phase)
    vpn.STATE_FILE.unlink(missing_ok=True)
    WORLDS.append(wd)
    return wd


def run_to(watching, secs):
    """Run the watcher to `secs` into its World, to the first moment it is idle at or after `secs`. With engine
    updates every 2 s, that is `secs` itself when it is even."""
    with redirect_stdout(io.StringIO()):
        watching.until(secs)
    return watching


def output(wd, kind, place="", watching=None):
    """Send the watcher a request, as a vpn command does, and run the watcher until it has served it and is idle
    again: the final message when the request failed, or None, and every line the command printed."""
    watching = watching or Watcher(wd)
    wd.happen(Ask(kind, place))
    caller = wd.callers[-1]
    run_to(watching, wd.now - T0)
    (ok, message), = caller.finishes
    return (None, caller.lines + [message]) if ok else (message, caller.lines)


def command(wd, kind, place=""):
    """Send the watcher a request, and run it until it has served it; the final message when it failed, or None."""
    return output(wd, kind, place)[0]


def finished(wd, n=0):
    """When the n-th request's final line went out, in seconds after the World's first moment."""
    return next(e.t for e in wd.entries if e.kind == "finish" and e.req == n) - T0


def at(wd, secs, happening):
    wd.when(At(secs), happening)


def lines(wd, unit):
    path = wd.runs / f"{unit}.jsonl"
    return [json.loads(text) for text in path.read_text().splitlines()] if path.exists() else []


def records(wd):
    return lines(wd, vpn.NODE_UNIT)


def events(wd):
    return [r["stats"]["event"] for r in records(wd)]


def last(wd):
    return records(wd)[-1]["stats"]


def moved(wd):
    return [(r["stats"]["event"], r["stats"]["by"], r["stats"]["from"], r["stats"]["to"])
            for r in records(wd)]


def beats(wd):
    return lines(wd, vpn.WATCH_UNIT)


def sets(wd):
    return [e.what for e in wd.entries if e.kind == "set"]


def discords(wd):
    """The Discord checks run: (seconds in, the node they went through)."""
    return [(round(e.t - T0, 2), e.state[1]) for e in wd.entries if e.kind == "discord"]


def shown():
    """What the dot would show: the state file, or None where there is none."""
    return json.loads(vpn.STATE_FILE.read_text()) if vpn.STATE_FILE.exists() else None


def since(secs):
    return datetime.fromtimestamp(T0 + secs).astimezone().isoformat(timespec="seconds")
