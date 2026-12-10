#!/usr/bin/env -S uv run --script --quiet
# /// script
# requires-python = ">=3.11"
# dependencies = ["jeepney", "tyro"]
# ///
"""Wait until nobody is using this GNOME session, then exit: for a job that should not run while someone works.

It returns once the session has gone --idle seconds without keyboard or mouse input, or once the screen locks, and
at the latest after --deadline seconds. Both count awake time only: time the machine spends suspended does not
bring the deadline nearer, and a suspend does not end the wait. A lock or an idle period that comes with a suspend
(the lock GNOME takes on its way to sleep) does not count, since the machine is about to sleep, not to sit unused.

It learns all of this from events and never polls: Mutter's idle watch (org.gnome.Mutter.IdleMonitor) and GNOME's
screen lock (org.gnome.ScreenSaver) on the session bus, and logind's PrepareForSleep on the system bus. A session
whose Mutter has not started yet is waited for. With no session bus to reach, there is no desktop to wait for, and
or one that fails under it, it returns at once.

It prints one line, which of idle, locked, deadline or no-session ended the wait, and exits 0 whichever it was.

Examples:

    wait_until_idle.py                          ten idle minutes, at most four awake hours
    wait_until_idle.py --idle 60 --deadline 600
"""

import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Literal

import tyro
from jeepney import DBusAddress, HeaderFields, MatchRule, MessageType, new_method_call
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import open_dbus_connection

Release = Literal["idle", "locked", "deadline", "no-session"]

IDLE_MONITOR = DBusAddress("/org/gnome/Mutter/IdleMonitor/Core", "org.gnome.Mutter.IdleMonitor",
                           "org.gnome.Mutter.IdleMonitor")  # fmt: skip
SCREENSAVER = DBusAddress("/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", "org.gnome.ScreenSaver")
LOGIN = "org.freedesktop.login1.Manager"


@dataclass
class Args:
    idle: float = 600
    """Seconds without input after which the session counts as idle."""
    deadline: float = 4 * 3600
    """Awake seconds after which the wait ends whatever the session is doing."""


def main(args: Args) -> None:
    events: queue.Queue[str] = queue.Queue()
    ready = [threading.Event(), threading.Event()]
    for target, done in ((session, ready[0]), (system, ready[1])):
        threading.Thread(target=listen, args=(target, events, done, args.idle), daemon=True).start()
    for done in ready:
        done.wait()
    print(f"waiting: {args.idle:g}s idle or a lock, at most {args.deadline:g}s", file=sys.stderr, flush=True)
    print(wait(events, args.deadline), flush=True)


def wait(events: "queue.Queue[str]", within: float) -> Release:
    """What ends the wait, given the session's events: idle, locked, sleeping, awake and no-session."""
    # queue.get times out on the monotonic clock, which stands still while the machine is suspended.
    end = time.monotonic() + within
    sleeping = False
    while (left := end - time.monotonic()) > 0:
        try:
            event = events.get(timeout=left)
        except queue.Empty:
            break
        if event in ("sleeping", "awake"):
            sleeping = event == "sleeping"
        elif event == "no-session" or (event in ("idle", "locked") and not sleeping):
            return event  # type: ignore[return-value]
    return "deadline"


def listen(target, events: "queue.Queue[str]", ready: threading.Event, idle: float) -> None:
    """A bus that fails under the wait ends it, as one never reached does: a backup is never held by a wait that
    can no longer see the session."""
    try:
        target(events, ready, idle)
    except Exception as e:
        print(f"{target.__name__} bus: {e!r}", file=sys.stderr, flush=True)
        if target is session:
            events.put("no-session")
        ready.set()


def session(events: "queue.Queue[str]", ready: threading.Event, idle: float) -> None:
    try:
        conn = open_dbus_connection(bus="SESSION")
    except Exception as e:
        print(f"no session bus ({e}): no desktop to wait for", file=sys.stderr, flush=True)
        events.put("no-session")
        ready.set()
        return
    replies = Replies(conn)
    mutter_starts = MatchRule(type="signal", interface="org.freedesktop.DBus", member="NameOwnerChanged")
    mutter_starts.add_arg_condition(0, IDLE_MONITOR.bus_name)
    rules = [
        MatchRule(type="signal", interface=SCREENSAVER.interface, member="ActiveChanged"),
        MatchRule(type="signal", interface=IDLE_MONITOR.interface, member="WatchFired"),
        mutter_starts,
    ]
    subscribed = [replies.call(message_bus.AddMatch(rule)) for rule in rules]
    watch: list[int] = []  # the idle watch's id, once Mutter has given one

    def locked(reply) -> None:
        if reply.header.message_type == MessageType.method_return and reply.body[0]:
            events.put("locked")

    def idle_now(reply) -> None:
        if reply.header.message_type == MessageType.method_return and reply.body[0] >= idle * 1000:
            events.put("idle")

    def watching(reply) -> None:
        if reply.header.message_type == MessageType.method_return:
            watch.append(reply.body[0])

    def ask_mutter() -> None:
        replies.call(new_method_call(IDLE_MONITOR, "GetIdletime"), idle_now)
        replies.call(new_method_call(IDLE_MONITOR, "AddIdleWatch", "t", (int(idle * 1000),)), watching)

    replies.call(new_method_call(SCREENSAVER, "GetActive"), locked)
    ask_mutter()
    while True:
        msg = conn.receive()
        if replies.answer(msg):
            if all(s not in replies.pending for s in subscribed):
                ready.set()
            continue
        member = msg.header.fields.get(HeaderFields.member)
        if member == "ActiveChanged":
            events.put("locked" if msg.body[0] else "unlocked")
        elif member == "WatchFired" and msg.body[0] in watch:
            events.put("idle")
        elif member == "NameOwnerChanged" and msg.body[2]:
            watch.clear()
            ask_mutter()


def system(events: "queue.Queue[str]", ready: threading.Event, _idle: float) -> None:
    try:
        conn = open_dbus_connection(bus="SYSTEM")
        conn.send_and_get_reply(message_bus.AddMatch(MatchRule(type="signal", interface=LOGIN,
                                                               member="PrepareForSleep")))  # fmt: skip
    except Exception as e:
        print(f"no system bus ({e}): a suspend's own lock counts as a lock", file=sys.stderr, flush=True)
        ready.set()
        return
    ready.set()
    while True:
        msg = conn.receive()
        if msg.header.fields.get(HeaderFields.member) == "PrepareForSleep":
            events.put("sleeping" if msg.body[0] else "awake")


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
