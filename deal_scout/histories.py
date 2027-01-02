"""Keeps the year's prices of a list of products as data, read from Geizhals through Olostep one page at a time."""

from __future__ import annotations

import datetime as dt
import gzip
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from operator import itemgetter
from pathlib import Path

from deal_scout import names, scout
from deal_scout.parsers import PriceHistory, geizhals_history_url

DEFAULT_LIST = Path(__file__).resolve().parent / "products.txt"
DEFAULT_DIR = Path.home() / ".local/share/deal-scout"
FILE = "price-histories.jsonl"
PAGES_A_PRODUCT = 3
BAN_RE = re.compile(r"temporarily banned|HTTP 429")
"""How yoink names Geizhals' ban page, by its text or by its status."""
LOST_IN_A_ROW = 3
"""This many products lost one after the other are a refusal in another guise, a spent key or a changed layout."""


class Banned(Exception):
    """Geizhals answered with its ban page, so nothing further is asked."""


@dataclass
class Reading:
    read: int = 0
    unknown: list[str] = field(default_factory=list)
    """Products Geizhals' search finds nothing for."""
    stopped: str | None = None


def read_list(path: Path) -> list[str]:
    """Return the products of a list file: one a line, with blank lines and # comments left out."""
    lines = (line.partition("#")[0].strip() for line in path.read_text(encoding="utf-8").splitlines())
    return list({scout.GeizhalsCache.key(line): line for line in lines if line}.values())


def missing(products: list[str], directory: Path, *, since: dt.date = dt.date.min) -> list[str]:
    """Return the products of which no record was read on `since` (UTC) or after it."""
    records = scout.read_records(directory / FILE)
    kept = {scout.GeizhalsCache.key(r["query"]) for r in records if r["read_at"][:10] >= since.isoformat()}
    return [p for p in products if scout.GeizhalsCache.key(p) not in kept]


def read_kept(path: Path) -> dict[str, PriceHistory]:
    """Return the kept histories by Geizhals product id, without the products Geizhals had no history of."""
    newest = {r["product_id"]: r for r in scout.read_records(path)}
    return {
        product_id: PriceHistory(
            *(scout.opt_decimal(r[f"year_{what}_eur"]) for what in ("low", "median", "high")), read_on=r["read_at"][:10]
        )
        for product_id, r in newest.items()
        if r["year_median_eur"] is not None
    }


def look_up_kept(records: list[dict], query: str) -> scout.MarketData:
    """Return what is kept of the product a part's name means, in Geizhals' place.

    Where it means several, that is the cheapest offered one, or with none offered the one of the lowest year median.
    Of the records of one search, and of one product, the newest counts."""
    newest = {scout.GeizhalsCache.key(r["query"]): r for r in records}
    by_product = {r["product_id"]: r for r in sorted(newest.values(), key=lambda r: r["read_at"]) if is_usable(r)}
    fitting = [r for r in by_product.values() if names.same_part(query, r["query"], r["matched_product"])]
    if not fitting:
        return scout.MarketData(query=query, not_kept=True)
    offered = [r for r in fitting if r["cheapest_new_eur"] is not None]
    r = min(offered, key=itemgetter("cheapest_new_eur")) if offered else min(fitting, key=itemgetter("year_median_eur"))
    day = r["read_at"][:10]
    return scout.MarketData(
        query=query,
        product_id=r["product_id"],
        product_name=r["matched_product"],
        product_url=r["url"],
        cheapest_new=scout.opt_decimal(r["cheapest_new_eur"]),
        cheapest_shop=r["cheapest_shop"],
        in_stock=r["in_stock"],
        year_low=scout.opt_decimal(r["year_low_eur"]),
        year_median=scout.opt_decimal(r["year_median_eur"]),
        year_high=scout.opt_decimal(r["year_high_eur"]),
        new_read_on=day,
        year_read_on=day,
    )


def is_usable(record: dict) -> bool:
    """Whether a record has a price, and its product is the one it was searched for."""
    priced = record["cheapest_new_eur"] is not None or record["year_median_eur"] is not None
    return priced and names.found_what_was_meant(record["query"], record["matched_product"])


def read_products(
    products: list[str],
    directory: Path,
    *,
    fetch: scout.Fetch,
    gap: float,
    now: Callable[[], float],
    sleep: Callable[[float], None],
    say: Callable[[str], None],
) -> Reading:
    """Read each product's prices and keep them as soon as they are in, until Geizhals bans or too many are lost."""
    (directory / "pages").mkdir(parents=True, exist_ok=True)
    reading = Reading()
    pages: dict[str, str] = {}
    last_ended: float | None = None
    lost_in_a_row = 0

    def paced(url: str, render: bool) -> str:
        nonlocal last_ended
        if last_ended is not None and (wait := last_ended + gap - now()) > 0:
            sleep(wait)
        try:
            pages[url] = fetch(url, render)
        except scout.FetchError as e:
            if BAN_RE.search(str(e)):
                raise Banned(str(e)) from None
            raise
        finally:
            last_ended = now()
        return pages[url]

    read = scout.page_memo(paced)
    for n, product in enumerate(products, 1):
        pages.clear()
        try:
            market = scout.lookup_geizhals(product, read)
        except Banned as e:
            reading.stopped = f"banned for asking too fast: {e}"
            break
        if market.error:
            say(f"{n}/{len(products)}  {product}: lost, {market.error}")
            lost_in_a_row += 1
            if lost_in_a_row == LOST_IN_A_ROW:
                reading.stopped = f"{LOST_IN_A_ROW} products in a row were lost"
                break
            continue
        lost_in_a_row = 0
        if market.product_id and (page := pages.get(geizhals_history_url(market.product_id))):
            (directory / "pages" / f"{market.product_id}.html.gz").write_bytes(gzip.compress(page.encode()))
        _keep(directory / FILE, market, now())
        reading.read += 1
        if market.product_id is None:
            reading.unknown.append(product)
        say(f"{n}/{len(products)}  {product}: {_in_words(market)}")
    return reading


def _keep(path: Path, market: scout.MarketData, at: float) -> None:
    record = {
        "query": market.query,
        "read_at": scout.iso_now(at),
        "product_id": market.product_id,
        "matched_product": market.product_name,
        "url": market.product_url,
        "cheapest_new_eur": scout.opt_float(market.cheapest_new),
        "cheapest_shop": market.cheapest_shop,
        "in_stock": market.in_stock,
        "year_low_eur": scout.opt_float(market.year_low),
        "year_median_eur": scout.opt_float(market.year_median),
        "year_high_eur": scout.opt_float(market.year_high),
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _in_words(market: scout.MarketData) -> str:
    if market.product_id is None:
        return "Geizhals finds no product"
    year = " / ".join(scout.format_eur(p) for p in (market.year_low, market.year_median, market.year_high))
    other = "" if names.found_what_was_meant(market.query, market.product_name or "") else "; another product, so not used by name"
    return f"{scout.format_eur(market.cheapest_new)} today, year {year} (low / median / high), {market.product_name}{other}"
