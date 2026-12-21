"""The native messaging host of desktop/tabs-chromium: serves bin/tabs on ~/.local/state/tabs/<browser>/socket, mode
0600, and passes each request on to the extension.

The browser starts it when the extension connects, as `host.py <browser> <origin>`, and closes its stdin when the
browser quits; it then removes the socket and exits, as it does on SIGTERM.
A request is one JSON line per connection, answered with one JSON line, as desktop/tabs-firefox.js answers it.
Messages to and from the extension are JSON, each after its length in 4 bytes of native byte order, as
https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging lays them out.

Where a host of another profile of the same browser already serves the socket, this one exits: only the profile
that started first is served.
"""

import itertools
import json
import os
import queue
import signal
import socket
import struct
import sys
import threading
from pathlib import Path

REPLY_WITHIN = 110
"""Seconds to wait for the extension, under the 120 bin/tabs waits."""


def main() -> None:
    browser = sys.argv[1]
    where = Path.home() / ".local/state/tabs" / browser
    where.mkdir(parents=True, exist_ok=True, mode=0o700)
    where.chmod(0o700)
    path = where / "socket"
    if serving(path):
        return
    path.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX)
    os.umask(0o177)
    server.bind(str(path))
    ours = path.stat().st_ino
    server.listen()

    waiting: dict[int, queue.Queue] = {}
    seqs = itertools.count(1)
    lock = threading.Lock()
    out = sys.stdout.buffer

    def ask(request: dict) -> dict:
        seq, answer = next(seqs), queue.Queue(1)
        waiting[seq] = answer
        message = json.dumps({"seq": seq, "request": request}).encode()
        with lock:
            out.write(struct.pack("=I", len(message)) + message)
            out.flush()
        try:
            return answer.get(timeout=REPLY_WITHIN)
        except queue.Empty:
            return {"ok": False, "error": f"the extension did not answer within {REPLY_WITHIN} s"}
        finally:
            waiting.pop(seq, None)

    def serve(conn: socket.socket) -> None:
        with conn:
            line = conn.makefile(encoding="utf-8").readline()
            try:
                reply = ask(json.loads(line))
            except ValueError:
                reply = {"ok": False, "error": "a request is one line of JSON"}
            conn.sendall((json.dumps(reply) + "\n").encode())

    def accept() -> None:
        while True:
            conn, _ = server.accept()
            threading.Thread(target=serve, args=(conn,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        for message in messages(sys.stdin.buffer):
            answer = waiting.get(message["seq"])
            if answer:
                answer.put(message["reply"])
    finally:
        if path.exists() and path.stat().st_ino == ours:
            path.unlink()


def messages(stream):
    """The extension's messages, until the browser closes the pipe."""
    while len(head := stream.read(4)) == 4:
        yield json.loads(stream.read(struct.unpack("=I", head)[0]))


def serving(path: Path) -> bool:
    with socket.socket(socket.AF_UNIX) as s:
        try:
            s.connect(str(path))
        except OSError:
            return False
    return True


if __name__ == "__main__":
    main()
