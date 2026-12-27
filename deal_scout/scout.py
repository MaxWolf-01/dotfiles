"""Core orchestration for the hardware deal scout: config, paging, Geizhals cache, model judge, and alerts."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import shutil
import subprocess
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from deal_scout.parsers import (
    Listing,
    ParseError,
    amazon_search_url,
    geizhals_history_url,
    geizhals_search_url,
    parse_amazon_page,
    parse_geizhals_history,
    parse_geizhals_product,
    parse_geizhals_search,
    parse_willhaben_page,
    willhaben_search_url,
)

SITES = frozenset({"willhaben", "amazon"})
AMAZON_DEFAULT_MAX_PAGES = 3
GEIZHALS_CACHE_TTL = 24 * 3600
TRIAGE_BATCH_SIZE = 15
JUDGE_BATCH_SIZE = 10
DEFAULT_MODEL = "haiku"


class BadConfig(ValueError):
    """A search configuration file that cannot be read or validated."""


class FetchError(RuntimeError):
    """A page fetch through yoink failed."""


class JudgeError(RuntimeError):
    """A model judgment call failed or returned an unusable answer."""


@dataclass(frozen=True)
class Search:
    name: str
    site: str
    query: str
    category: str
    note: str
    max_pages: int | None = None


@dataclass(frozen=True)
class MarketData:
    query: str
    product_id: str | None = None
    product_name: str | None = None
    product_url: str | None = None
    cheapest_new: Decimal | None = None
    cheapest_shop: str | None = None
    in_stock: bool = False
    year_low: Decimal | None = None
    year_median: Decimal | None = None
    year_high: Decimal | None = None
    error: str | None = None

    def to_cache(self, fetched_at: float) -> dict:
        return {
            "fetched_at": fetched_at,
            "query": self.query,
            "product_id": self.product_id,
            "product_name": self.product_name,
            "product_url": self.product_url,
            "cheapest_new": str(self.cheapest_new) if self.cheapest_new is not None else None,
            "cheapest_shop": self.cheapest_shop,
            "in_stock": self.in_stock,
            "year_low": str(self.year_low) if self.year_low is not None else None,
            "year_median": str(self.year_median) if self.year_median is not None else None,
            "year_high": str(self.year_high) if self.year_high is not None else None,
            "error": self.error,
        }

    @classmethod
    def from_cache(cls, data: dict) -> MarketData:
        def dec(key: str) -> Decimal | None:
            v = data.get(key)
            return Decimal(str(v)) if v is not None else None

        return cls(
            query=str(data.get("query") or ""),
            product_id=data.get("product_id"),
            product_name=data.get("product_name"),
            product_url=data.get("product_url"),
            cheapest_new=dec("cheapest_new"),
            cheapest_shop=data.get("cheapest_shop"),
            in_stock=bool(data.get("in_stock", False)),
            year_low=dec("year_low"),
            year_median=dec("year_median"),
            year_high=dec("year_high"),
            error=data.get("error"),
        )


@dataclass
class Evaluation:
    search: Search
    listing: Listing
    deal: bool
    reason: str
    part_name: str = ""
    msrp: Decimal | None = None
    market: MarketData | None = None
    skipped_triage: bool = False
    delivered: bool | None = None


@dataclass
class RunReport:
    searches: int = 0
    fetched: int = 0
    new: int = 0
    judged: int = 0
    cost_usd: float = 0.0
    evaluations: list[Evaluation] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def deals(self) -> list[Evaluation]:
        return [e for e in self.evaluations if e.deal]


Fetch = Callable[[str, bool], str]
Judge = Callable[[str, str, dict], tuple[dict, float]]
Send = Callable[[str, str], bool]


# --- configuration


def read_config(path: Path) -> list[Search]:
    """Read and validate [[search]] entries from a TOML file."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise BadConfig(f"{path}: {e}") from None

    raw_searches = data.get("search")
    if not isinstance(raw_searches, list) or not raw_searches:
        raise BadConfig(f"{path}: no [[search]] entries found")

    searches: list[Search] = []
    for i, entry in enumerate(raw_searches, 1):
        if not isinstance(entry, dict):
            raise BadConfig(f"{path}: search {i} must be a table")
        site = entry.get("site")
        query = entry.get("query")
        category = entry.get("category")
        note = entry.get("note")
        if not isinstance(site, str) or site.strip().lower() not in SITES:
            raise BadConfig(f"{path}: search {i} site must be 'willhaben' or 'amazon', got {site!r}")
        if not isinstance(query, str) or not query.strip():
            raise BadConfig(f"{path}: search {i} needs a non-empty query")
        if not isinstance(category, str) or not category.strip():
            raise BadConfig(f"{path}: search {i} needs a non-empty category")
        if not isinstance(note, str) or not note.strip():
            raise BadConfig(f"{path}: search {i} needs a non-empty note")
        max_pages = entry.get("max_pages")
        if max_pages is not None:
            if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
                raise BadConfig(f"{path}: search {i} max_pages must be a positive integer, got {max_pages!r}")
        site_norm = site.strip().lower()
        name = entry.get("name")
        if name is not None and (not isinstance(name, str) or not name.strip()):
            raise BadConfig(f"{path}: search {i} name must be a non-empty string")
        label = name.strip() if isinstance(name, str) else f"{site_norm}:{category.strip()}:{query.strip()}"
        searches.append(Search(
            name=label,
            site=site_norm,
            query=query.strip(),
            category=category.strip(),
            note=note.strip(),
            max_pages=max_pages,
        ))
    return searches


# --- state persistence


def load_seen(path: Path) -> set[str]:
    """Return every listing ID already recorded in seen.jsonl."""
    seen: set[str] = set()
    if not path.is_file():
        return seen
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if isinstance(rec, dict) and isinstance(rec.get("id"), str):
            seen.add(rec["id"])
    return seen


def append_seen(path: Path, evaluation: Evaluation, seen_at: str) -> None:
    """Append one processed listing to seen.jsonl."""
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "id": evaluation.listing.id,
        "seen_at": seen_at,
        "search": evaluation.search.name,
        "site": evaluation.listing.site,
        "title": evaluation.listing.title,
        "price": float(evaluation.listing.price) if evaluation.listing.price is not None else None,
        "url": evaluation.listing.url,
        "deal": evaluation.deal,
        "mailed": evaluation.delivered,
        "reason": evaluation.reason,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


class GeizhalsCache:
    """24-hour disk-backed cache of Geizhals market lookups keyed by normalized query."""

    def __init__(self, path: Path, *, persist: bool = True, ttl: float = GEIZHALS_CACHE_TTL) -> None:
        self.path = path
        self.persist = persist
        self.ttl = ttl
        self._entries: dict[str, dict] = {}
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._entries = raw
            except (OSError, ValueError):
                self._entries = {}

    @staticmethod
    def _key(query: str) -> str:
        return " ".join(query.lower().split())

    def get(self, query: str, now: float) -> MarketData | None:
        entry = self._entries.get(self._key(query))
        if not isinstance(entry, dict):
            return None
        fetched_at = entry.get("fetched_at")
        if not isinstance(fetched_at, int | float) or (now - fetched_at) > self.ttl:
            return None
        return MarketData.from_cache(entry)

    def put(self, query: str, data: MarketData, now: float) -> None:
        self._entries[self._key(query)] = data.to_cache(now)
        if not self.persist:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self._entries, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.path)


# --- fetching via yoink


def make_yoink_fetch(bin_dir: Path, *, home_interval: float | None = None) -> Fetch:
    """Return a Fetch callable backed by `yoink fetch` (and `--render` for JS pages)."""
    yoink_bin = shutil.which("yoink") or str(bin_dir / "yoink")

    def fetch(url: str, render: bool = False) -> str:
        cmd = [yoink_bin, "fetch", url]
        if render:
            cmd.append("--render")
        elif home_interval is not None:
            cmd.extend(["--home-interval", str(home_interval)])
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
        except FileNotFoundError:
            raise FetchError(f"yoink not found at {yoink_bin}") from None
        except subprocess.TimeoutExpired:
            raise FetchError(f"yoink fetch timed out for {url}") from None
        if r.returncode != 0:
            err = r.stderr.decode("utf-8", "replace").strip()
            tail = err.splitlines()[-1] if err else f"exited {r.returncode}"
            raise FetchError(f"yoink fetch failed for {url}: {tail}")
        return r.stdout.decode("utf-8", "replace")

    return fetch


def fetch_search_listings(search: Search, fetch: Fetch) -> list[Listing]:
    """Fetch all result pages for one search and return deduplicated listings in page order."""
    if search.site == "willhaben":
        return _fetch_willhaben_search(search, fetch)
    if search.site == "amazon":
        return _fetch_amazon_search(search, fetch)
    raise BadConfig(f"unsupported site: {search.site}")


def _fetch_willhaben_search(search: Search, fetch: Fetch) -> list[Listing]:
    url1 = willhaben_search_url(search.query, search.category, page=1)
    page1 = parse_willhaben_page(fetch(url1, False))
    listings: list[Listing] = []
    seen_ids: set[str] = set()

    def add(items: list[Listing]) -> None:
        for item in items:
            if item.id not in seen_ids:
                seen_ids.add(item.id)
                listings.append(item)

    add(page1.listings)
    page_size = page1.rows_requested if page1.rows_requested > 0 else max(len(page1.listings), 1)
    total_pages = max(1, math.ceil(page1.rows_found / page_size)) if page1.rows_found > 0 else 1
    if search.max_pages is not None:
        total_pages = min(total_pages, search.max_pages)

    for page_num in range(2, total_pages + 1):
        url = willhaben_search_url(search.query, search.category, page=page_num)
        page = parse_willhaben_page(fetch(url, False))
        if not page.listings:
            break
        add(page.listings)
    return listings


def _fetch_amazon_search(search: Search, fetch: Fetch) -> list[Listing]:
    limit = search.max_pages if search.max_pages is not None else AMAZON_DEFAULT_MAX_PAGES
    listings: list[Listing] = []
    seen_ids: set[str] = set()
    next_url: str | None = amazon_search_url(search.query, page=1)
    fetched_pages = 0

    while next_url and fetched_pages < limit:
        page = parse_amazon_page(fetch(next_url, False))
        fetched_pages += 1
        for item in page.listings:
            if item.id not in seen_ids:
                seen_ids.add(item.id)
                listings.append(item)
        next_url = page.next_url
    return listings


def lookup_geizhals(query: str, fetch: Fetch, cache: GeizhalsCache, now: float) -> MarketData:
    """Look up cheapest new in-stock price and 1-year history on Geizhals, cached for 24h."""
    clean = " ".join(query.split())
    if not clean:
        return MarketData(query="")
    if cached := cache.get(clean, now):
        return cached

    search_html = fetch(geizhals_search_url(clean), False)
    candidates = parse_geizhals_search(search_html)
    if not candidates:
        empty = MarketData(query=clean)
        cache.put(clean, empty, now)
        return empty

    cand = candidates[0]
    cheapest_new = cand.price
    cheapest_shop: str | None = None
    in_stock = False
    errors: list[str] = []

    try:
        product_html = fetch(cand.url, False)
        offer = parse_geizhals_product(product_html)
        if offer is not None:
            cheapest_new = offer.price
            cheapest_shop = offer.shop
            in_stock = True
    except FetchError as e:
        errors.append(f"product page: {e}")

    year_low = year_median = year_high = None
    try:
        phist_html = fetch(geizhals_history_url(cand.product_id), True)
        hist = parse_geizhals_history(phist_html)
        year_low, year_median, year_high = hist.low, hist.median, hist.high
        if cheapest_new is None and hist.current is not None:
            cheapest_new = hist.current
    except FetchError as e:
        errors.append(f"price history: {e}")

    result = MarketData(
        query=clean,
        product_id=cand.product_id,
        product_name=cand.title,
        product_url=cand.url,
        cheapest_new=cheapest_new,
        cheapest_shop=cheapest_shop,
        in_stock=in_stock,
        year_low=year_low,
        year_median=year_median,
        year_high=year_high,
        error="; ".join(errors) if errors else None,
    )
    if not errors:
        cache.put(clean, result, now)
    return result


# --- model judge via model-runs


TRIAGE_SYSTEM = """You triage hardware marketplace listings for a deal scout in Austria/Germany.

For each listing in the JSON input, decide whether it is a valid, working standalone hardware part matching the search category:
- Set skip=true for broken, defective, untested, or parts-only listings ("defekt", "für Bastler", "kein Bild", "kaputt", "nicht getestet", "Ersatzteil", artifacting, broken pins/fans). Broken parts are strictly excluded.
- Set skip=true for items that are not a standalone part of the search category (whole PCs, laptops, empty boxes/OVP only, cables, adapters, coolers, waterblocks alone, gift cards).
- Set skip=true when price_eur is null or <= 1 (placeholder prices like €1 "Mach ein Angebot").
- Otherwise set skip=false, identify the exact hardware model in part_name, write a concise Geizhals.at search query in geizhals_query (brand + model + capacity/VRAM, no fluff), and provide the launch price (MSRP) in EUR in msrp_eur if you know it reliably (otherwise null).

Return an item for every input listing ID."""

TRIAGE_SCHEMA = {
    "title": "DealScoutTriage",
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "skip", "skip_reason", "part_name", "geizhals_query", "msrp_eur"],
                "properties": {
                    "id": {"type": "string"},
                    "skip": {"type": "boolean"},
                    "skip_reason": {"type": "string"},
                    "part_name": {"type": "string"},
                    "geizhals_query": {"type": "string"},
                    "msrp_eur": {"type": ["number", "null"]},
                },
            },
        }
    },
}

JUDGE_SYSTEM = """You judge whether hardware listings in Austria/Germany are genuinely great deals.

For each listing, weigh all provided signals together:
1. Cheapest new price of the same part on Geizhals today (and whether it is in stock).
2. Geizhals 1-year price history: low, median, and high.
3. Launch price (MSRP) where known, plus what comparable current parts cost and how their prices move.
4. The buyer's plain-words note on budget and what counts as a great deal.

Rules:
- Broken, defective, or parts-only items are NEVER deals.
- Resale deals count too: a listing far under what the part actually sells for is a deal even if its price is above the buyer's personal budget.
- Keep false alarms low: ordinary used prices (e.g. 10-20% off new) are NOT deals. Mark deal=true only when the price is clearly compelling versus the market and note.
- Check whether the Geizhals match actually matches the listing's part (same capacity/VRAM/tier); if Geizhals matched a wrong variant or found nothing, say so and judge carefully from known market prices.
- Write reason in one or two concise sentences citing the listing price and the market prices it was judged against.

Return a verdict for every input listing ID."""

JUDGE_SCHEMA = {
    "title": "DealScoutVerdicts",
    "type": "object",
    "additionalProperties": False,
    "required": ["verdicts"],
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "deal", "reason", "msrp_eur"],
                "properties": {
                    "id": {"type": "string"},
                    "deal": {"type": "boolean"},
                    "reason": {"type": "string"},
                    "msrp_eur": {"type": ["number", "null"]},
                },
            },
        }
    },
}


def make_model_runs_judge(model: str = DEFAULT_MODEL) -> Judge:
    """Return a Judge callable backed by mx's `model-runs`."""

    def call(system: str, prompt: str, schema: dict) -> tuple[dict, float]:
        cmd = [
            "model-runs", "run",
            "--site", "deal-scout",
            "--kind", "check",
            "--because", "first",
            "--json",
            "--bare",
            "--unsaved",
            "--model", model,
            "--schema", json.dumps(schema),
            "--system-prompt", system,
        ]
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=300)
        except FileNotFoundError:
            raise JudgeError("model-runs is not on PATH") from None
        except subprocess.TimeoutExpired:
            raise JudgeError(f"model-runs timed out ({model})") from None
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip()[-500:]
            raise JudgeError(f"model-runs exited {r.returncode}: {err}")
        try:
            res = json.loads(r.stdout)
        except ValueError:
            raise JudgeError(f"model-runs returned non-JSON: {r.stdout[-300:]}") from None
        if res.get("is_error") or not isinstance(res.get("structured_output"), dict):
            raise JudgeError(f"model-runs returned no structured_output: {json.dumps(res)[:400]}")
        return res["structured_output"], float(res.get("total_cost_usd") or 0.0)

    return call


def _batched[T](items: list[T], size: int) -> list[list[T]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _listing_payload(listing: Listing) -> dict:
    return {
        "id": listing.id,
        "site": listing.site,
        "title": listing.title,
        "price_eur": float(listing.price) if listing.price is not None else None,
        "url": listing.url,
        "snippet": listing.snippet[:400],
        "location": listing.location,
        "seller_type": listing.seller_type,
    }


def _market_payload(market: MarketData) -> dict:
    return {
        "matched_product": market.product_name,
        "url": market.product_url,
        "cheapest_new_eur": float(market.cheapest_new) if market.cheapest_new is not None else None,
        "cheapest_shop": market.cheapest_shop,
        "in_stock": market.in_stock,
        "year_low_eur": float(market.year_low) if market.year_low is not None else None,
        "year_median_eur": float(market.year_median) if market.year_median is not None else None,
        "year_high_eur": float(market.year_high) if market.year_high is not None else None,
        "error": market.error,
    }


# --- alert emails


def _fmt_eur(amount: Decimal | None) -> str:
    if amount is None:
        return "n/a"
    if amount == amount.to_integral_value():
        return f"€{int(amount)}"
    return f"€{amount:.2f}"


def format_deal_email(ev: Evaluation) -> tuple[str, str]:
    """Return (subject, body) for one deal alert email."""
    title = ev.listing.title.strip()
    short_title = title if len(title) <= 65 else title[:62].rstrip() + "..."
    subject = f"💶 Deal: {short_title} — {_fmt_eur(ev.listing.price)} ({ev.listing.site})"

    where_parts = [ev.listing.site, ev.search.category]
    if ev.listing.location:
        where_parts.append(ev.listing.location)

    lines = [
        title,
        f"Price: {_fmt_eur(ev.listing.price)} ({', '.join(where_parts)})",
        f"Link: {ev.listing.url}",
        "",
        f"Reason: {ev.reason}",
        "",
        "Judged against:",
    ]
    m = ev.market
    if m and m.product_name:
        lines.append(f"- Geizhals match: {m.product_name} ({m.product_url})")
        if m.cheapest_new is not None:
            stock = f"at {m.cheapest_shop} (in stock)" if m.in_stock and m.cheapest_shop else (
                "in stock" if m.in_stock else "listed, not currently in stock"
            )
            lines.append(f"- Cheapest new today: {_fmt_eur(m.cheapest_new)} {stock}")
        else:
            lines.append("- Cheapest new today: none in stock")
        if any(v is not None for v in (m.year_low, m.year_median, m.year_high)):
            lines.append(
                f"- Geizhals 1-year history: low {_fmt_eur(m.year_low)}, "
                f"median {_fmt_eur(m.year_median)}, high {_fmt_eur(m.year_high)}"
            )
        else:
            lines.append("- Geizhals 1-year history: unavailable")
    else:
        lines.append("- Geizhals match: none found")
    if ev.msrp is not None:
        lines.append(f"- Launch price (MSRP): {_fmt_eur(ev.msrp)}")

    lines.extend([
        "",
        f"Search: {ev.search.query} ({ev.search.site} / {ev.search.category})",
        f"Note: {ev.search.note}",
    ])
    return subject, "\n".join(lines) + "\n"


def make_alert_send(bin_dir: Path) -> Send:
    """Return a Send callable backed by `bin/alert-send`."""
    alert_bin = shutil.which("alert-send") or str(bin_dir / "alert-send")

    def send(subject: str, body: str) -> bool:
        try:
            r = subprocess.run([alert_bin, subject], input=body.encode("utf-8"), check=False)
            return r.returncode == 0
        except OSError:
            return False

    return send


# --- orchestration


def run_scout(
    searches: list[Search],
    state_dir: Path,
    *,
    fetch: Fetch,
    judge: Judge,
    send: Send | None,
    now: Callable[[], float] = time.time,
    dry_run: bool = False,
) -> RunReport:
    """Run all configured searches, judge unseen listings against Geizhals + notes, and mail deals once."""
    seen_path = state_dir / "seen.jsonl"
    seen = load_seen(seen_path)
    cache = GeizhalsCache(state_dir / "geizhals-cache.json", persist=not dry_run)
    report = RunReport(searches=len(searches))

    for search in searches:
        try:
            listings = fetch_search_listings(search, fetch)
        except (FetchError, ParseError) as e:
            report.errors.append(f"{search.name}: fetch failed: {e}")
            continue
        report.fetched += len(listings)
        unseen = [item for item in listings if item.id not in seen]
        if not unseen:
            continue
        report.new += len(unseen)

        _evaluate_search(search, unseen, seen, seen_path, cache, report, fetch=fetch, judge=judge,
                         send=send, now=now, dry_run=dry_run)
    return report


def _evaluate_search(
    search: Search,
    unseen: list[Listing],
    seen: set[str],
    seen_path: Path,
    cache: GeizhalsCache,
    report: RunReport,
    *,
    fetch: Fetch,
    judge: Judge,
    send: Send | None,
    now: Callable[[], float],
    dry_run: bool,
) -> None:
    by_id = {item.id: item for item in unseen}
    candidates: list[tuple[Listing, str, str, Decimal | None]] = []

    # Stage A: triage broken/irrelevant listings and extract Geizhals queries
    for batch in _batched(unseen, TRIAGE_BATCH_SIZE):
        prompt = json.dumps({
            "site": search.site,
            "category": search.category,
            "query": search.query,
            "note": search.note,
            "listings": [_listing_payload(item) for item in batch],
        }, ensure_ascii=False)
        try:
            out, cost = judge(TRIAGE_SYSTEM, prompt, TRIAGE_SCHEMA)
        except JudgeError as e:
            report.errors.append(f"{search.name}: triage failed: {e}")
            continue
        report.cost_usd += cost
        returned = {str(x["id"]): x for x in out.get("items", []) if isinstance(x, dict) and "id" in x}
        for item in batch:
            triage = returned.get(item.id)
            if triage is None:
                report.errors.append(f"{search.name}: triage omitted {item.id}")
                continue
            if triage.get("skip"):
                ev = Evaluation(
                    search=search,
                    listing=item,
                    deal=False,
                    reason=str(triage.get("skip_reason") or "Skipped in triage.").strip(),
                    skipped_triage=True,
                )
                report.evaluations.append(ev)
                if not dry_run:
                    append_seen(seen_path, ev, _iso_now(now()))
                    seen.add(item.id)
            else:
                msrp_raw = triage.get("msrp_eur")
                msrp = Decimal(str(msrp_raw)) if isinstance(msrp_raw, int | float) else None
                candidates.append((
                    item,
                    str(triage.get("part_name") or item.title).strip(),
                    str(triage.get("geizhals_query") or item.title).strip(),
                    msrp,
                ))

    if not candidates:
        return

    # Stage B: fetch Geizhals market prices (cached 24h) and judge in batches
    enriched: list[tuple[Listing, str, Decimal | None, MarketData]] = []
    for item, part_name, gh_query, msrp in candidates:
        try:
            market = lookup_geizhals(gh_query, fetch, cache, now())
        except (FetchError, ParseError) as e:
            market = MarketData(query=gh_query, error=str(e))
        enriched.append((item, part_name, msrp, market))

    for batch in _batched(enriched, JUDGE_BATCH_SIZE):
        prompt = json.dumps({
            "site": search.site,
            "category": search.category,
            "query": search.query,
            "note": search.note,
            "listings": [
                {
                    **_listing_payload(item),
                    "part_name": part_name,
                    "msrp_eur": float(msrp) if msrp is not None else None,
                    "geizhals": _market_payload(market),
                }
                for item, part_name, msrp, market in batch
            ],
        }, ensure_ascii=False)
        try:
            out, cost = judge(JUDGE_SYSTEM, prompt, JUDGE_SCHEMA)
        except JudgeError as e:
            report.errors.append(f"{search.name}: judge failed: {e}")
            continue
        report.cost_usd += cost
        returned = {str(x["id"]): x for x in out.get("verdicts", []) if isinstance(x, dict) and "id" in x}

        for item, part_name, msrp, market in batch:
            verdict = returned.get(item.id)
            if verdict is None:
                report.errors.append(f"{search.name}: judge omitted {item.id}")
                continue
            final_msrp_raw = verdict.get("msrp_eur")
            final_msrp = Decimal(str(final_msrp_raw)) if isinstance(final_msrp_raw, int | float) else msrp
            ev = Evaluation(
                search=search,
                listing=by_id[item.id],
                deal=bool(verdict.get("deal")),
                reason=str(verdict.get("reason") or "").strip(),
                part_name=part_name,
                msrp=final_msrp,
                market=market,
            )
            report.judged += 1
            report.evaluations.append(ev)

            if dry_run:
                continue
            if ev.deal and send is not None:
                subject, body = format_deal_email(ev)
                ev.delivered = send(subject, body)
                if not ev.delivered:
                    report.errors.append(f"{item.id}: deal email was not delivered")
                    continue
            append_seen(seen_path, ev, _iso_now(now()))
            seen.add(item.id)


def _iso_now(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, tz=dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def outcome(report: RunReport) -> tuple[str, str | None, dict]:
    """Return (outcome, reason, stats) for bin/run-log."""
    mails = [e.delivered for e in report.evaluations if e.delivered is not None]
    stats: dict[str, object] = {
        "searches": report.searches,
        "fetched": report.fetched,
        "new": report.new,
        "judged": report.judged,
        "deals": len(report.deals),
        "cost_usd": round(report.cost_usd, 4),
    }
    if mails:
        stats["alert"] = "delivered" if all(mails) else f"{mails.count(False)} not delivered"
    reason = "; ".join(report.errors)[:400] if report.errors else None
    return ("fail" if report.errors else "ok"), reason, stats


def report_to_dict(report: RunReport) -> dict:
    """Serialize RunReport to the documented --json schema."""
    return {
        "searches": report.searches,
        "fetched": report.fetched,
        "new": report.new,
        "judged": report.judged,
        "cost_usd": round(report.cost_usd, 4),
        "deals": [
            {
                "id": e.listing.id,
                "site": e.listing.site,
                "search": e.search.name,
                "title": e.listing.title,
                "price_eur": float(e.listing.price) if e.listing.price is not None else None,
                "url": e.listing.url,
                "part_name": e.part_name,
                "msrp_eur": float(e.msrp) if e.msrp is not None else None,
                "geizhals": _market_payload(e.market) if e.market else None,
                "reason": e.reason,
                "delivered": e.delivered,
            }
            for e in report.deals
        ],
        "errors": report.errors,
    }
