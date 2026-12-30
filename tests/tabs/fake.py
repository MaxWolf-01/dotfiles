"""A fake browser on the tabs channel, and proposals to review, for the review tests.

The fake holds tabs and answers list, close, move and group as desktop/tabs-firefox.js and desktop/tabs-chromium do,
refusing a request that names an id no open tab has, and a group whose name is in `refused_groups`, as a browser
refuses what it cannot do.
"""

import json
import socket
import threading
from pathlib import Path

WHY = "A reason long enough for the page: it says what the tab is, why this action suits it, and where its link went."


class FakeBrowser:
    """The channel's other end: one JSON request a line, one reply, as tabs-firefox.js answers it."""

    def __init__(self, path: Path, tabs: list[dict]):
        self.tabs, self.asked = tabs, []
        self.refused_groups: set[str] = set()
        self.refuses_close = False
        path.parent.mkdir(parents=True, mode=0o700)
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(path))
        self.sock.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def stop(self):
        """The browser quits: nothing answers on its socket any more."""
        Path(self.sock.getsockname()).unlink()
        self.sock.close()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:  # stopped
                return
            with conn:
                ask = json.loads(conn.makefile(encoding="utf-8").readline())
                conn.sendall((json.dumps(self.answer(ask)) + "\n").encode())

    def answer(self, ask: dict) -> dict:
        cmd = ask["cmd"]
        if cmd == "list":
            self.asked.append(ask)
            return {"ok": True, "tabs": [dict(t) for t in self.tabs]}
        self.asked.append(ask)
        by_id = {t["id"]: t for t in self.tabs}
        missing = [i for i in ask["ids"] if i not in by_id]
        if missing:
            return {"ok": False, "error": f"no open tab has id {', '.join(map(str, missing))}", "missing": missing}
        named = [by_id[i] for i in ask["ids"]]
        if cmd == "group" and ask["name"] in self.refused_groups:
            return {"ok": False, "error": f"cannot make the group {ask['name']}"}
        if cmd == "close" and self.refuses_close:
            return {"ok": False, "error": "cannot close them"}
        if cmd == "close":
            self.tabs = [t for t in self.tabs if t not in named]
        elif cmd == "move":
            window = 1 + max(t["window"] for t in self.tabs) if ask["window"] == "new" else ask["window"]
            for t in named:
                t["window"] = window
            return {"ok": True, "window": window}
        elif cmd == "group":
            if len({t["window"] for t in named}) > 1:
                return {"ok": False, "error": "the tabs are in different windows: move them into one first"}
            for t in named:
                t["group"] = ask["name"]
        return {"ok": True}


def tab(id: int, url: str, window: int = 1, title: str | None = None) -> dict:
    return {"id": id, "window": window, "index": 0, "title": title or f"Tab {id}", "url": url, "pinned": False,
            "unloaded": False, "selected": False, "group": None, "lastAccessed": 0}


def propose(tab_id, url: str, action: str, browser: str = "f", **more) -> dict:
    """A proposal for the tab the fake knows by tab_id, in the browser of that letter; a tab_id no int is passed as
    it is."""
    tab = f"{browser}{tab_id}" if type(tab_id) is int else tab_id
    return {"tab": tab, "url": url, "action": action, "reason": WHY, **more}
