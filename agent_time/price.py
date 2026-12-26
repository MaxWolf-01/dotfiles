"""What the agents' tokens cost at list price: each reply at its model's, and each logged run at the price its log line
holds, split by what its tokens did."""

from collections.abc import Iterable
from itertools import groupby
from typing import NamedTuple

from agent_time.homes import Run
from agent_time.spent import Reply, Span


class Kind(NamedTuple):
    key: str
    name: str


KINDS = (Kind("output", "Put out"), Kind("first", "Read for the first time"), Kind("again", "Read again, from the cache"),
         Kind("untold", "Only the price known"))
"""What a token did. Read for the first time is what was sent anew or written to the cache."""

Dollars = dict[str, float]
"""By the key of a kind."""


class Price(NamedTuple):
    """Dollars per million tokens."""

    model: str
    input: float
    cache_read: float
    write_5m: float
    write_1h: float
    output: float
    source: str
    read_on: str
    long_over: int = 0
    """Tokens; a reply to a prompt of more costs `long_times` as much. 0 where none does."""
    long_times: int = 1


CLAUDE = "https://platform.claude.com/docs/en/about-claude/pricing", "2026-12-27"
GEMINI = "https://ai.google.dev/gemini-api/docs/pricing", "2026-12-27"
PRICES = {price.model: price for price in (
    Price("claude-fable-5-2", 8, 0.20, 10, 16, 40, *CLAUDE),
    Price("claude-opus-5-6", 4, 0.20, 5, 8, 20, *CLAUDE),
    Price("claude-opus-5-5", 4, 0.20, 5, 8, 20, *CLAUDE),
    Price("claude-sonnet-5-6", 2, 0.10, 2.50, 4, 10, *CLAUDE),
    Price("claude-sonnet-5-5", 2, 0.10, 2.50, 4, 10, *CLAUDE),
    Price("claude-haiku-5-5", 0.10, 0.01, 0.125, 0.20, 0.50, *CLAUDE, long_over=100_000, long_times=5),
    Price("gemini-4-neon", 3, 0.15, 0, 0, 15, *GEMINI),
    Price("gemini-4-carbon", 4, 0.20, 0, 0, 20, *GEMINI),
)}
FAST = 2
"""How many times its price a reply costs at Claude's fast speed, by the same page."""


def of_reply(reply: Reply) -> Dollars | None:
    """None where its model has no price here."""
    if not (price := PRICES.get(reply.model)):
        return None
    prompt = reply.input + reply.cache_read + reply.write_5m + reply.write_1h
    each = (FAST if reply.fast else 1) * (price.long_times if 0 < price.long_over < prompt else 1) / 1e6
    return {"output": reply.output * price.output * each, "again": reply.cache_read * price.cache_read * each,
            "first": (reply.input * price.input + reply.write_5m * price.write_5m + reply.write_1h * price.write_1h) * each}


class Bill(NamedTuple):
    run: Run
    dollars: Dollars | None
    """None where nothing tells its price."""
    replies: list[Reply]

    @property
    def models(self) -> set[str]:
        """Whose prices it was counted by, and those of its models that have none."""
        known = known_in(self.run)
        return {r.model for r in self.replies} or ({known} if known else set(self.run.ran))


def bills(runs: Iterable[Run], said: dict[str, list[Reply]]) -> list[Bill]:
    """What each run cost, `said` being the replies in the transcript of each session. A run cut off before it was told its
    price costs nothing here where a later run of its session was told one, which holds both."""
    out = []
    for session, of in groupby(sorted(runs, key=lambda r: (r.session, r.start)), key=lambda r: r.session):
        own = list(of)
        if not session:
            out += [Bill(run, of_run(run, []), []) for run in own]
            continue
        told = max((i for i, run in enumerate(own) if run.cost is not None), default=-1)
        since = None
        for i, run in enumerate(own):
            since = run.start if since is None else since
            if run.cost is None and i < told:
                out.append(Bill(run, {}, []))
                continue
            until = min([run.end + 1, *(later.start for later in own[i + 1:i + 2])])  # a log line counts whole seconds
            replies = [r for r in said.get(session, ()) if since <= r.at < until]
            out.append(Bill(run, of_run(run, replies), replies))
            since = None
    return out


def of_run(run: Run, replies: list[Reply]) -> Dollars | None:
    priced = [of_reply(r) for r in replies]
    found = total(d for d in priced if d) if any(priced) else of_log(run)
    if run.cost is None:
        return None if None in priced else found
    whole = sum((found or {}).values())
    if whole > run.cost:
        return {kind: usd * run.cost / whole for kind, usd in found.items()}
    return (found or {}) | {"untold": run.cost - whole}


def of_log(run: Run) -> Dollars | None:
    """By the tokens its log line holds. They leave out its subagents', how long each prompt was, and how long the cache was
    asked to keep what was written to it: an hour, or 5 minutes where the line's price is too low for that."""
    price = PRICES.get(known_in(run))
    if not price or not any(run.tokens):
        return None
    sent, read, written, out = run.tokens
    found = {"output": out * price.output / 1e6, "again": read * price.cache_read / 1e6, "first": sent * price.input / 1e6}
    least, most = written * price.write_5m / 1e6, written * price.write_1h / 1e6
    left = most if run.cost is None else run.cost - sum(found.values())
    return found | {"first": found["first"] + min(most, max(least, left))}


def known_in(run: Run) -> str | None:
    """The model a run's own tokens are priced by, of those its log line names: the one asked for, or else the dearest."""
    return max((m for m in (*run.ran, run.model) if m in PRICES), key=lambda m: (run.model in m, PRICES[m].output), default=None)


def total(of: Iterable[Dollars]) -> Dollars:
    out: Dollars = {}
    for dollars in of:
        for kind, usd in dollars.items():
            out[kind] = out.get(kind, 0) + usd
    return out


def share(a: float, b: float, span: Span) -> float:
    """How much of a span lies from a to b; of a moment, all or nothing."""
    x, y = span
    return max(0.0, min(y, b) - max(x, a)) / (y - x) if y > x else float(a <= x < b)
