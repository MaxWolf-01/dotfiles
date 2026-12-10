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

It prints one line, which of idle, locked, deadline or no-session ended the wait, and exits 0 whichever it was.

Examples:

    wait_until_idle.py                          ten idle minutes, at most four awake hours or a day
    wait_until_idle.py --idle 60 --deadline 600 --latest 3600
"""

import functools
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
SCREENSAVER = "org.gnome.ScreenSaver"
LOGIN = "org.freedesktop.login1.Manager"


@dataclass
class Args:
    idle: float = 600
    """Seconds without input after which the session counts as idle."""
    deadline: float = 4 * 3600
    """Awake seconds after which the wait ends whatever the session is doing."""
    latest: float = 24 * 3600
    """Seconds after which the wait ends whatever the session is doing, suspended time included."""


def main(args: Args) -> None:
    events: queue.Queue[str] = queue.Queue()
    ready = [threading.Event(), threading.Event()]
    buses = ((functools.partial(session, idle=args.idle), ready[0]), (system, ready[1]))
    for target, done in buses:
        threading.Thread(target=listen, args=(target, events, done), daemon=True).start()
    for done in ready:
        done.wait()
    print(f"waiting: {args.idle:g}s idle or a lock, at most {args.deadline:g}s awake or {args.latest:g}s",
          file=sys.stderr, flush=True)  # fmt: skip
    print(wait(events, args.deadline, args.latest), flush=True)


def wait(events: "queue.Queue[str]", awake: float, latest: float) -> Release:
    """What ends the wait, given the session's events: idle, locked, sleeping, awake and no-session."""
    # queue.get times out on the monotonic clock, which stands still while the machine is suspended; time.time()
    # does not, and the wake's own event is what reads it again after one.
    end, end_wall = time.monotonic() + awake, time.time() + latest
    sleeping = False
    while (left := min(end - time.monotonic(), end_wall - time.time())) > 0:
        try:
            event = events.get(timeout=left)
        except queue.Empty:
            break
        if event in ("sleeping", "awake"):
            sleeping = event == "sleeping"
            print(event, file=sys.stderr, flush=True)
        elif event == "no-session" or (event in ("idle", "locked") and not sleeping):
            return event  # type: ignore[return-value]
    return "deadline"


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

    def idle_now(reply) -> None:
        if reply.header.message_type == MessageType.method_return and reply.body[0] >= idle * 1000:
            events.put("idle")

    def watching(reply) -> None:
        if reply.header.message_type == MessageType.method_return:
            watch.append(reply.body[0])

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
        if member == "ActiveChanged" and msg.body[0]:
            events.put("locked")
        elif member == "WatchFired" and msg.body[0] in watch:
            events.put("idle")
        elif member == "NameOwnerChanged" and msg.body[2]:
            watch.clear()
            ask_mutter()


def system(events: "queue.Queue[str]", ready: threading.Event) -> None:
    conn = open_dbus_connection(bus="SYSTEM")
    conn.send_and_get_reply(message_bus.AddMatch(MatchRule(type="signal", interface=LOGIN, member="PrepareForSleep")))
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
