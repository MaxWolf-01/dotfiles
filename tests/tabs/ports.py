"""What of a process tree another local process or user could connect to: a TCP port listening, a UDP port bound, or
a Unix socket listening under an abstract name, which no file mode guards."""

import os
from pathlib import Path


def tree(root: int) -> set[int]:
    """root and every process descended from it, but an X server, which is the test's and not the browser's."""
    parents = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            text = stat.read_text()
        except OSError:  # it ended while read
            continue
        name, rest = text[text.index("(") + 1 : text.rindex(")")], text[text.rindex(")") + 2 :].split()
        parents[int(stat.parent.name)] = (int(rest[1]), name)
    found, todo = set(), [root]
    while todo:
        pid = todo.pop()
        found.add(pid)
        todo += [p for p, (ppid, name) in parents.items() if ppid == pid and name != "Xvfb"]
    return found


def reachable(pids: set[int]) -> list[str]:
    """Each socket of the processes that a stranger could reach, as `tcp :<port>`, `udp :<port>` or `unix @<name>`."""
    ours = set()
    for pid in pids:
        try:
            fds = list(Path(f"/proc/{pid}/fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:["):
                ours.add(target[8:-1])
    found = []
    for kind, table in (("tcp", "tcp"), ("tcp", "tcp6"), ("udp", "udp"), ("udp", "udp6")):
        for row in Path(f"/proc/net/{table}").read_text().splitlines()[1:]:
            f = row.split()
            if f[9] in ours and (kind == "udp" or f[3] == "0A"):  # 0A: LISTEN
                found.append(f"{kind} :{int(f[1].rsplit(':', 1)[1], 16)}")
    for row in Path("/proc/net/unix").read_text().splitlines()[1:]:
        f = row.split()
        if len(f) > 7 and f[6] in ours and f[7].startswith("@") and int(f[3], 16) & 0x10000:  # __SO_ACCEPTCON
            found.append(f"unix {f[7]}")
    return sorted(found)
