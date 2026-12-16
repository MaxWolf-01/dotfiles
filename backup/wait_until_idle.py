#!/usr/bin/env -S uv run --script --quiet
# /// script
# requires-python = ">=3.11"
# dependencies = ["jeepney", "tyro"]
# ///
"""Wait until nobody is using this GNOME session, then exit: for a job that should not run while someone works.

It returns once the session has gone --idle seconds without keyboard or mouse input, or once the screen locks while
it waits, and at the latest after --deadline seconds awake or --latest seconds, whichever comes first. A suspend does
not end the wait, and the idle time and lock that come with one (the lock GNOME takes on its way to sleep) do not
count: the machine is about to sleep, not to sit unused. Nor does a screen already locked when the wait starts, as it
is on a wake; a locked session nobody touches reads as idle soon enough.

It learns all of this from events and never polls: Mutter's idle watch (org.gnome.Mutter.IdleMonitor) and GNOME's
screen lock (org.gnome.ScreenSaver) on the session bus, and logind's PrepareForSleep on the system bus. A session
whose Mutter has not started yet is waited for. With no session bus, or one that fails during the wait, there is no
desktop to wait for, and it returns at once.

While NetworkManager calls the connection metered (yes or guess-yes), a wait the session has released holds on,
until the connection is no longer metered or --metered-limit seconds, suspended time included, have passed since the
wait began. A session used again or suspended during the hold has to go idle or lock again before the wait ends. It
learns of a change from NetworkManager's PropertiesChanged and from Mutter's watch on the next input; with no
NetworkManager on the system bus, nothing holds.

It prints one line, what ended the wait: idle, locked, deadline or no-session, or, where a metered connection held it,
unmetered or metered-limit. It exits 0 whichever it was.

Examples:

    wait_until_idle.py                          ten idle minutes, at most four awake hours or a day
    wait_until_idle.py --idle 60 --deadline 600 --latest 3600 --metered-limit 7200
"""

import functools
import queue
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import tyro
from jeepney import DBusAddress, HeaderFields, MatchRule, MessageType, Properties, new_method_call
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import open_dbus_connection

Release = Literal["idle", "locked", "deadline", "no-session", "unmetered", "metered-limit"]

IDLE_MONITOR = DBusAddress("/org/gnome/Mutter/IdleMonitor/Core", "org.gnome.Mutter.IdleMonitor",
                           "org.gnome.Mutter.IdleMonitor")  # fmt: skip
SCREENSAVER = "org.gnome.ScreenSaver"
LOGIN = "org.freedesktop.login1.Manager"
NETWORK = DBusAddress("/org/freedesktop/NetworkManager", "org.freedesktop.NetworkManager", "org.freedesktop.NetworkManager")
METERED = {1, 3}  # NMMetered's yes and guess-yes


@dataclass
class Args:
    idle: float = 600
    """Seconds without input after which the session counts as idle."""
    deadline: float = 4 * 3600
    """Awake seconds after which the wait ends whatever the session is doing."""
    latest: float = 24 * 3600
    """Seconds after which the wait ends whatever the session is doing, suspended time included."""
    metered_limit: float = 36 * 3600
    """Seconds, suspended time included, after which a metered connection no longer holds the wait."""


def main(args: Args) -> None:
    events: queue.Queue[str] = queue.Queue()
    ready = [threading.Event(), threading.Event()]
    buses = ((functools.partial(session, idle=args.idle), ready[0]), (system, ready[1]))
    for target, done in buses:
        threading.Thread(target=listen, args=(target, events, done), daemon=True).start()
    for done in ready:
        done.wait()
    print(f"waiting: {args.idle:g}s idle or a lock, at most {args.deadline:g}s awake or {args.latest:g}s, "
          f"held on a metered connection for at most {args.metered_limit:g}s", file=sys.stderr, flush=True)  # fmt: skip
    print(wait(events, args.deadline, args.latest, args.metered_limit), flush=True)


def wait(events: "queue.Queue[str]", awake: float, latest: float, metered_limit: float) -> Release:
    """What ends the wait, given the session's and the network's events: idle, locked, active, sleeping, awake,
    no-session, metered and unmetered."""
    # queue.get times out on the monotonic clock, which stands still while the machine is suspended; time.time()
    # does not, and the wake's own event is what reads it again after one.
    end, end_wall = time.monotonic() + awake, time.time() + latest
    hold_end = time.time() + metered_limit
    sleeping = metered = held = holding = False
    released: Release | None = None  # what released the session's side of the wait
    last: Release = "deadline"  # the latest of the conditions to come true
    while True:
        session_left = min(end - time.monotonic(), end_wall - time.time())
        if released is None and session_left <= 0:
            released = last = "deadline"
        was_holding, holding = holding, metered and time.time() < hold_end
        if was_holding and metered and not holding:
            last = "metered-limit"
        # Every event already queued is taken in first: at the start, the network's first answer may queue up
        # behind the session's.
        if released and not holding and events.empty():
            return last
        if released and holding and not held:
            held = True
            print(f"held since {datetime.now().astimezone():%Y-%m-%dT%H:%M:%S%z}: released by {released}, "
                  "on a metered connection", file=sys.stderr, flush=True)  # fmt: skip
        lefts = ([session_left] if released is None else []) + ([hold_end - time.time()] if holding else []) or [0]
        try:
            event = events.get(timeout=max(min(lefts), 0))
        except queue.Empty:
            continue
        if event in ("sleeping", "awake"):
            sleeping = event == "sleeping"
            print(event, file=sys.stderr, flush=True)
        # A session used again, or suspended, is no longer the idle or locked one that released the wait.
        if event in ("active", "sleeping") and released in ("idle", "locked"):
            print(f"{event}: no longer released by {released}", file=sys.stderr, flush=True)
            released = None
        if event in ("metered", "unmetered"):
            if metered != (event == "metered"):
                print(event, file=sys.stderr, flush=True)
                last = "unmetered" if metered else last
            metered = event == "metered"
        elif released is None and (event == "no-session" or (event in ("idle", "locked") and not sleeping)):
            released = last = event  # type: ignore[assignment]


def listen(target, events: "queue.Queue[str]", ready: threading.Event) -> None:
    """A session bus that cannot be reached, or fails during the wait, ends it: a backup is never held by a wait
    that cannot see the session. Without the system bus, a suspend's own lock counts as a lock."""
    try:
        target(events, ready)
    except Exception as e:
        bus = "session" if isinstance(target, functools.partial) else "system"
        print(f"{bus} bus: {e!r}", file=sys.stderr, flush=True)
        if bus == "session":
            events.put("no-session")
        ready.set()


def session(events: "queue.Queue[str]", ready: threading.Event, idle: float) -> None:
    conn = open_dbus_connection(bus="SESSION")
    replies = Replies(conn)
    mutter_starts = MatchRule(type="signal", interface="org.freedesktop.DBus", member="NameOwnerChanged")
    mutter_starts.add_arg_condition(0, IDLE_MONITOR.bus_name)
    rules = [
        MatchRule(type="signal", interface=SCREENSAVER, member="ActiveChanged"),
        MatchRule(type="signal", interface=IDLE_MONITOR.interface, member="WatchFired"),
        mutter_starts,
    ]
    subscribed = [replies.call(message_bus.AddMatch(rule)) for rule in rules]
    watch: list[int] = []  # the idle watch's id, once Mutter has given one
    active: list[int] = []  # the watch on the next input, set once the session has gone idle

    def went_idle() -> None:
        events.put("idle")
        replies.call(new_method_call(IDLE_MONITOR, "AddUserActiveWatch"), functools.partial(watching, into=active))

    def idle_now(reply) -> None:
        if reply.header.message_type == MessageType.method_return and reply.body[0] >= idle * 1000:
            went_idle()

    def watching(reply, into: list[int] = watch) -> None:
        if reply.header.message_type == MessageType.method_return:
            into.append(reply.body[0])

    def ask_mutter() -> None:
        replies.call(new_method_call(IDLE_MONITOR, "GetIdletime"), idle_now)
        replies.call(new_method_call(IDLE_MONITOR, "AddIdleWatch", "t", (int(idle * 1000),)), watching)

    ask_mutter()
    while True:
        msg = conn.receive()
        if replies.answer(msg):
            if all(s not in replies.pending for s in subscribed):
                ready.set()
            continue
        member = msg.header.fields.get(HeaderFields.member)
        if member == "ActiveChanged":
            events.put("locked" if msg.body[0] else "active")
        elif member == "WatchFired" and msg.body[0] in watch:
            went_idle()
        elif member == "WatchFired" and msg.body[0] in active:  # Mutter drops this watch once it fires
            active.remove(msg.body[0])
            events.put("active")
        elif member == "NameOwnerChanged" and msg.body[2]:
            watch.clear()
            active.clear()
            ask_mutter()


def system(events: "queue.Queue[str]", ready: threading.Event) -> None:
    conn = open_dbus_connection(bus="SYSTEM")
    replies = Replies(conn)
    network_changes = MatchRule(type="signal", interface="org.freedesktop.DBus.Properties", member="PropertiesChanged",
                                path=NETWORK.object_path)  # fmt: skip
    network_changes.add_arg_condition(0, NETWORK.interface)
    network_starts = MatchRule(type="signal", interface="org.freedesktop.DBus", member="NameOwnerChanged")
    network_starts.add_arg_condition(0, NETWORK.bus_name)
    rules = [MatchRule(type="signal", interface=LOGIN, member="PrepareForSleep"), network_changes, network_starts]
    asked = [replies.call(message_bus.AddMatch(rule)) for rule in rules]

    def metered(value) -> None:
        events.put("metered" if value in METERED else "unmetered")

    def ask_network() -> int:
        # No NetworkManager to answer means no metered connection.
        return replies.call(Properties(NETWORK).get("Metered"), lambda reply: metered(
            reply.body[0][1] if reply.header.message_type == MessageType.method_return else None))  # fmt: skip

    asked.append(ask_network())
    while True:
        msg = conn.receive()
        if replies.answer(msg):
            if all(s not in replies.pending for s in asked):
                ready.set()
            continue
        member = msg.header.fields.get(HeaderFields.member)
        if member == "PrepareForSleep":
            events.put("sleeping" if msg.body[0] else "awake")
        elif member == "PropertiesChanged" and "Metered" in msg.body[1]:
            metered(msg.body[1]["Metered"][1])
        elif member == "NameOwnerChanged":
            if msg.body[2]:
                ask_network()
            else:
                metered(None)


class Replies:
    """Method calls on one connection whose replies arrive in its one receive loop, so no signal that lands while
    a call is out gets dropped."""

    def __init__(self, conn) -> None:
        self.conn = conn
        self.pending: dict[int, object] = {}

    def call(self, msg, on_reply=lambda reply: None) -> int:
        serial = next(self.conn.outgoing_serial)
        self.pending[serial] = on_reply
        self.conn.send(msg, serial=serial)
        return serial

    def answer(self, msg) -> bool:
        on_reply = self.pending.pop(msg.header.fields.get(HeaderFields.reply_serial, -1), None)
        if on_reply is None:
            return False
        on_reply(msg)
        return True


if __name__ == "__main__":
    main(tyro.cli(Args, description=__doc__))
