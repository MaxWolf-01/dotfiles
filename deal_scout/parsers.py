"""URL builders and pure HTML/JSON parsers for Willhaben, Amazon, and Geizhals."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urljoin

WILLHABEN_BASE = "https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz"
AMAZON_BASE = "https://www.amazon.de"
GEIZHALS_BASE = "https://geizhals.at"

# Willhaben ATTRIBUTE_TREE category IDs under Computer / Software (5824).
WILLHABEN_CATEGORIES: dict[str, str] = {
    "gpu": "5882",           # Grafikkarten
    "ssd": "5869",           # Interne Festplatten
    "hdd": "5869",           # Interne Festplatten
    "storage": "5867",       # Festplatten / Speicherkarten
    "ram": "5887",           # RAM-Speicher / Arbeitsspeicher
    "cpu": "5880",           # CPUs / Prozessoren
    "mainboard": "5885",     # Mainboards
    "psu": "5886",           # Netzteile
    "components": "5878",    # PC-Komponenten
}


class ParseError(ValueError):
    """A page whose expected markup or embedded data is missing."""


@dataclass(frozen=True)
class Listing:
    id: str
    site: str
    title: str
    price: Decimal | None
    url: str
    snippet: str = ""
    location: str = ""
    published: str = ""
    seller_type: str = ""


@dataclass(frozen=True)
class WillhabenPage:
    listings: list[Listing]
    rows_found: int
    rows_requested: int
    page: int


@dataclass(frozen=True)
class AmazonPage:
    listings: list[Listing]
    next_url: str | None


@dataclass(frozen=True)
class GeizhalsCandidate:
    product_id: str
    title: str
    url: str
    price: Decimal | None = None


@dataclass(frozen=True)
class GeizhalsOffer:
    price: Decimal
    shop: str


@dataclass(frozen=True)
class PriceHistory:
    low: Decimal | None = None
    median: Decimal | None = None
    high: Decimal | None = None
    current: Decimal | None = None


# --- price parsing

_PRICE_NUM_RE = re.compile(r"\d[\d.,]*")
_DE_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:\.\d{3})+$")
_EN_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:,\d{3})+$")


def parse_price(raw: str) -> Decimal | None:
    """Parse a EUR price in German (1.351,92) or English (1,351.92) format."""
    if not raw:
        return None
    m = _PRICE_NUM_RE.search(raw)
    if not m:
        return None
    token = m.group(0)
    if "," in token and "." in token:
        if token.rfind(",") > token.rfind("."):
            normalized = token.replace(".", "").replace(",", ".")
        else:
            normalized = token.replace(",", "")
    elif "," in token:
        normalized = token.replace(",", "") if _EN_THOUSANDS_RE.match(token) else token.replace(",", ".")
    elif "." in token:
        normalized = token.replace(".", "") if _DE_THOUSANDS_RE.match(token) else token
    else:
        normalized = token
    try:
        value = Decimal(normalized)
    except InvalidOperation:
        return None
    return value if value >= 0 else None


def _clean_html(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


# --- Willhaben

_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)


def willhaben_search_url(query: str, category: str = "", page: int = 1) -> str:
    """Build a Willhaben marketplace search URL for query, optional category, and 1-based page."""
    params: list[tuple[str, str]] = [("keyword", query)]
    cat = category.strip().lower()
    if cat in WILLHABEN_CATEGORIES:
        params.append(("ATTRIBUTE_TREE", WILLHABEN_CATEGORIES[cat]))
    elif cat.isdigit():
        params.append(("ATTRIBUTE_TREE", cat))
    if page > 1:
        params.append(("page", str(page)))
    return f"{WILLHABEN_BASE}?{urlencode(params)}"


def parse_willhaben_page(page_html: str) -> WillhabenPage:
    """Extract listings and paging metadata from a Willhaben search page's embedded __NEXT_DATA__."""
    m = _NEXT_DATA_RE.search(page_html)
    if not m:
        raise ParseError("Willhaben page has no __NEXT_DATA__ JSON payload")
    try:
        data = json.loads(m.group(1))
    except ValueError as e:
        raise ParseError(f"Willhaben __NEXT_DATA__ is not valid JSON: {e}") from None
    sr = data.get("props", {}).get("pageProps", {}).get("searchResult")
    if not isinstance(sr, dict):
        raise ParseError("Willhaben __NEXT_DATA__ has no props.pageProps.searchResult")

    rows_found = int(sr.get("rowsFound") or 0)
    rows_requested = int(sr.get("rowsRequested") or 30)
    page_num = int(sr.get("pageRequested") or 1)
    ads = sr.get("advertSummaryList", {}).get("advertSummary") or []

    listings: list[Listing] = []
    for ad in ads:
        ad_id = str(ad.get("id") or "").strip()
        if not ad_id:
            continue
        attrs: dict[str, list[str]] = {}
        for item in ad.get("attributes", {}).get("attribute") or []:
            name = item.get("name")
            vals = item.get("values")
            if name and isinstance(vals, list):
                attrs[name] = [str(v) for v in vals]

        def first(key: str) -> str:
            vals = attrs.get(key)
            return vals[0].strip() if vals else ""

        title = first("HEADING") or str(ad.get("description") or "").strip()
        price = parse_price(first("PRICE") or first("PRICE_FOR_DISPLAY"))
        seo_url = first("SEO_URL")
        if seo_url:
            url = f"https://www.willhaben.at/iad/{seo_url.lstrip('/')}"
        else:
            url = f"https://www.willhaben.at/iad/kaufen-und-verkaufen/d/{ad_id}/"
        postcode, loc, state = first("POSTCODE"), first("LOCATION"), first("STATE")
        city = " ".join(p for p in (postcode, loc) if p)
        location = ", ".join(p for p in (city, state) if p)
        is_private = first("ISPRIVATE")
        seller_type = "private" if is_private == "1" else ("commercial" if is_private == "0" else "")

        listings.append(Listing(
            id=f"willhaben:{ad_id}",
            site="willhaben",
            title=title,
            price=price,
            url=url,
            snippet=first("BODY_DYN"),
            location=location,
            published=first("PUBLISHED_String"),
            seller_type=seller_type,
        ))

    return WillhabenPage(
        listings=listings,
        rows_found=rows_found,
        rows_requested=rows_requested,
        page=page_num,
    )


# --- Amazon

_AMAZON_CARD_RE = re.compile(
    r'<div\b[^>]*?(?:data-asin="([A-Z0-9]{10})"[^>]*?data-component-type="s-search-result"'
    r'|data-component-type="s-search-result"[^>]*?data-asin="([A-Z0-9]{10})")',
    re.IGNORECASE,
)
_AMAZON_SPONSORED_RE = re.compile(
    r'puis-sponsored-label-text|a-label-sponsored|>\s*(?:Gesponsert|Sponsored)\s*<',
    re.IGNORECASE,
)
_AMAZON_H2_RE = re.compile(r"<h2\b[^>]*>(.*?)</h2>", re.IGNORECASE | re.DOTALL)
_AMAZON_PRICE_RE = re.compile(
    r'<span\b[^>]*class="a-price"(?![^>]*data-a-strike)[^>]*>.*?<span\b[^>]*class="a-offscreen"[^>]*>([^<]+)<',
    re.IGNORECASE | re.DOTALL,
)
_AMAZON_NEXT_RE = re.compile(
    r'<a\b[^>]*?(?:href="([^"]+)"[^>]*?class="[^"]*s-pagination-next[^"]*"'
    r'|class="[^"]*s-pagination-next[^"]*"[^>]*?href="([^"]+)")',
    re.IGNORECASE,
)


def amazon_search_url(query: str, page: int = 1, base_url: str = AMAZON_BASE) -> str:
    """Build an Amazon search URL for query and 1-based page."""
    return f"{base_url.rstrip('/')}/s?{urlencode([('k', query), ('page', str(page))])}"


def parse_amazon_page(page_html: str, base_url: str = AMAZON_BASE) -> AmazonPage:
    """Extract organic (non-sponsored) listings and the next-page URL from an Amazon search page."""
    matches = list(_AMAZON_CARD_RE.finditer(page_html))
    listings: list[Listing] = []
    seen_asins: set[str] = set()

    for i, m in enumerate(matches):
        asin = m.group(1) or m.group(2)
        if not asin or asin in seen_asins:
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(page_html)
        chunk = page_html[m.start() : end]
        if _AMAZON_SPONSORED_RE.search(chunk):
            continue
        title_m = _AMAZON_H2_RE.search(chunk)
        title = _clean_html(title_m.group(1)) if title_m else ""
        if not title:
            continue
        price_m = _AMAZON_PRICE_RE.search(chunk)
        price = parse_price(html.unescape(price_m.group(1))) if price_m else None
        seen_asins.add(asin)
        listings.append(Listing(
            id=f"amazon:{asin}",
            site="amazon",
            title=title,
            price=price,
            url=f"{base_url.rstrip('/')}/dp/{asin}",
        ))

    next_m = _AMAZON_NEXT_RE.search(page_html)
    next_href = (next_m.group(1) or next_m.group(2)) if next_m else None
    next_url = urljoin(base_url, html.unescape(next_href)) if next_href else None
    return AmazonPage(listings=listings, next_url=next_url)


# --- Geizhals search, product offers, and 1-year price history

_GH_ARTICLE_RE = re.compile(r'<article\b[^>]*class="[^"]*galleryview__item[^"]*"[^>]*>(.*?)</article>', re.IGNORECASE | re.DOTALL)
_GH_PRODUCT_URL_RE = re.compile(r'href="((?:https?://geizhals\.at)?/[^"#?]*-a(\d+)\.html)"', re.IGNORECASE)
_GH_NAME_LINK_RE = re.compile(r'class="galleryview__name-link"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
_GH_SERP_PRICE_RE = re.compile(r'class="(?:price|gh_price)"[^>]*>([^<]+)<', re.IGNORECASE)

_GH_OFFER_RE = re.compile(r'<div\s+class="offer offer--(\w+)[^"]*"\s+id="offer-index-\d+"')
_GH_OFFER_PRICE_RE = re.compile(r'class="gh_price">\s*€\s*([\d.]+,\d\d)\s*<')
_GH_OFFER_SHOP_RE = re.compile(r'data-merchant-name="([^"]*)"')

_GH_BAROMETER_ITEM_RE = re.compile(
    r'class="barometer__extrema_item\s+barometer__(min|median|max)"[^>]*>.*?class="barometer__extrema_value"[^>]*>([^<]+)<',
    re.IGNORECASE | re.DOTALL,
)
_GH_BAROMETER_CURRENT_RE = re.compile(r'class="barometer__current_label_value"[^>]*>([^<]+)<', re.IGNORECASE)
_GH_FIRST_LAST_RE = re.compile(
    r'<dt[^>]*>([^<]+)</dt>\s*<dd[^>]*>([^<]+)</dd>',
    re.IGNORECASE,
)


def geizhals_search_url(query: str) -> str:
    """Build a Geizhals.at search URL."""
    return f"{GEIZHALS_BASE}/?{urlencode([('fs', query)])}"


def geizhals_history_url(product_id: str) -> str:
    """Build a Geizhals.at 1-year price history URL (age=366 matches Geizhals' 1y range preset)."""
    return f"{GEIZHALS_BASE}/?phist={product_id}&age=366"


def parse_geizhals_search(page_html: str) -> list[GeizhalsCandidate]:
    """Extract individual product (-a<id>.html) matches from a Geizhals search page, skipping variant groups (-v)."""
    candidates: list[GeizhalsCandidate] = []
    seen: set[str] = set()

    for art in _GH_ARTICLE_RE.findall(page_html):
        url_m = _GH_PRODUCT_URL_RE.search(art)
        if not url_m:
            continue
        href, product_id = url_m.group(1), url_m.group(2)
        if product_id in seen:
            continue
        name_m = _GH_NAME_LINK_RE.search(art)
        title = _clean_html(name_m.group(1)) if name_m else ""
        if not title:
            continue
        price_m = _GH_SERP_PRICE_RE.search(art)
        price = parse_price(html.unescape(price_m.group(1))) if price_m else None
        seen.add(product_id)
        candidates.append(GeizhalsCandidate(
            product_id=product_id,
            title=title,
            url=urljoin(f"{GEIZHALS_BASE}/", html.unescape(href)),
            price=price,
        ))
    return candidates


def parse_geizhals_product(page_html: str) -> GeizhalsOffer | None:
    """Return the cheapest in-stock offer on a Geizhals product page, or None if none are in stock."""
    starts = list(_GH_OFFER_RE.finditer(page_html))
    in_stock: list[GeizhalsOffer] = []
    for this, after in zip(starts, starts[1:] + [None]):
        if this.group(1) != "available":
            continue
        block = page_html[this.end() : after.start() if after else len(page_html)]
        price_m, shop_m = _GH_OFFER_PRICE_RE.search(block), _GH_OFFER_SHOP_RE.search(block)
        if not price_m or not shop_m:
            continue
        amount = parse_price(price_m.group(1))
        if amount is not None:
            in_stock.append(GeizhalsOffer(amount, html.unescape(shop_m.group(1))))
    return min(in_stock, key=lambda o: o.price) if in_stock else None


def parse_geizhals_history(page_html: str) -> PriceHistory:
    """Extract low, median, high, and current price from a rendered Geizhals price history page."""
    values: dict[str, Decimal | None] = {"min": None, "median": None, "max": None}
    for kind, raw in _GH_BAROMETER_ITEM_RE.findall(page_html):
        values[kind.lower()] = parse_price(html.unescape(raw))

    current_m = _GH_BAROMETER_CURRENT_RE.search(page_html)
    current = parse_price(html.unescape(current_m.group(1))) if current_m else None

    if values["min"] is None and values["max"] is None:
        for label, raw in _GH_FIRST_LAST_RE.findall(page_html):
            low_label = label.strip().lower()
            if "minimal" in low_label or "minimum" in low_label:
                values["min"] = parse_price(html.unescape(raw))
            elif "maximal" in low_label or "maximum" in low_label:
                values["max"] = parse_price(html.unescape(raw))

    return PriceHistory(
        low=values["min"],
        median=values["median"],
        high=values["max"],
        current=current,
    )
