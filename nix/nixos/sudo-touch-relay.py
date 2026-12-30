"""Relay one connection to the YubiKey agent of the login the connecting process runs in.

sudo's pam_rssh connects to one socket for every sudo (sudo-touch.nix), and systemd starts this once per connection,
with the connection as stdin. The process is known by the pid the kernel gives for its end of the connection.

A login is recognised by the process of its sshd, whose pid is in the name of the agent socket it opened
(~/.ssh/agent/s.<host>.sshd.<pid>.<random>), or by $SUDO_TOUCH_AGENT, which sudo-touch-login.zsh sets to that socket
and which a tmux hands on to its panes. Where that login has ended, the newest one still open answers. With none open
the connection closes, and sudo goes on to the password.
"""

import select
import socket
import struct
from collections.abc import Iterable, Iterator
from pathlib import Path


def main() -> None:
    asking = socket.socket(fileno=0)
    pid, _, _ = struct.unpack("3i", asking.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    sockets = (Path.home() / ".ssh/agent").glob("s.*.sshd.*")
    newest_first = [str(path) for path in sorted(sockets, key=mtime, reverse=True)]
    for path in in_order(newest_first, ancestry(pid)):
        agent = socket.socket(socket.AF_UNIX)
        try:
            agent.connect(path)
        except OSError:  # its login has ended
            continue
        relay(asking, agent)
        return


def in_order(newest_first: list[str], ancestry: Iterable[tuple[int, str]]) -> list[str]:
    """The agent sockets to try: those of the login the ancestry leads to, then every other."""
    own = [
        path
        for pid, named in ancestry
        for path in newest_first
        if path == named or path.rsplit(".", 2)[1] == str(pid)
    ]
    return list(dict.fromkeys(own + newest_first))


def ancestry(pid: int) -> Iterator[tuple[int, str]]:
    """A process and those above it, each with the $SUDO_TOUCH_AGENT it was started with, empty where it has none."""
    while pid > 1:
        yield pid, started_with(pid, "SUDO_TOUCH_AGENT")
        try:
            # The fields after the command's name, which is in parentheses and may hold any character.
            pid = int(Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()[1])
        except OSError:
            return


def started_with(pid: int, name: str) -> str:
    try:
        variables = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:  # sudo itself and sshd are closed to the user
        return ""
    return next((v.partition(b"=")[2].decode(errors="replace") for v in variables if v.startswith(f"{name}=".encode())), "")


def mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:  # its login ended just now
        return 0


def relay(one: socket.socket, other: socket.socket) -> None:
    """Pass bytes both ways until either end closes."""
    to = {one: other, other: one}
    try:
        while True:
            for ready in select.select(list(to), [], [])[0]:
                if not (data := ready.recv(65536)):
                    return
                to[ready].sendall(data)
    except ConnectionError:
        return


if __name__ == "__main__":
    main()
