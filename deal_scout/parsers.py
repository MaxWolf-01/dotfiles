"""URL builders and pure HTML/JSON parsers for the sites offers are on, and for Geizhals."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urljoin

WILLHABEN_BASE = "https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz"
AMAZON_BASE = "https://www.amazon.de"
QUOKA_BASE = "https://www.quoka.de"
ALTERNATE_BASE = "https://www.alternate.at"
GEIZHALS_BASE = "https://geizhals.at"

# ATTRIBUTE_TREE category IDs under Computer / Software (5824).
WILLHABEN_CATEGORIES: dict[str, str] = {
    "gpu": "5882",  # Grafikkarten
    "ssd": "5869",  # Interne Festplatten
    "hdd": "5869",  # Interne Festplatten
    "ram": "5887",  # RAM-Speicher / Arbeitsspeicher
    "pc": "5833",  # PCs, without notebooks
}
QUOKA_CATEGORIES: dict[str, str] = {"gpu": "grafikkarten"}
ALTERNATE_CATEGORIES: dict[str, str] = {"gpu": "Grafikkarten"}
QUOKA_PAGE_SIZE = 50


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
    seller_type: str = ""


@dataclass(frozen=True)
class WillhabenPage:
    listings: list[Listing]
    rows_found: int
    rows_requested: int


@dataclass(frozen=True)
class AmazonPage:
    listings: list[Listing]
    next_url: str | None


@dataclass(frozen=True)
class NumberedPage:
    """A result page of a site whose pages are asked for by number."""

    listings: list[Listing]
    more: bool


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
    read_on: str = ""
    """The day a kept history was read; empty for one read just now."""


@dataclass(frozen=True)
class OfferPage:
    """An offer as its own page shows it."""

    text: str
    pictures: list[str]
    ships: bool
    """All the site lists is sent. The shipping box a Willhaben seller ticked is no such promise: it stays ticked from their last offer."""
    paylivery: bool = False
    """Willhaben's own paid shipping is on."""
    postcode: str = ""
    """Where it is fetched in person; empty outside Austria."""
    place: str = ""
    country: str = ""
    shipping_from: Decimal | None = None
    """The least shipping costs, where the page names it."""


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


_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>", re.IGNORECASE | re.DOTALL)


def _clean_html(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


_DIV_TAG_RE = re.compile(r"<(/?)div\b[^>]*>", re.IGNORECASE)


def _extract_div_block(page_html: str, start: int) -> str:
    """Return the balanced <div>...</div> element beginning at start."""
    depth = 0
    for m in _DIV_TAG_RE.finditer(page_html, start):
        if m.group(1):
            depth -= 1
            if depth <= 0:
                return page_html[start : m.end()]
        else:
            depth += 1
    return page_html[start:]


# --- Willhaben

_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)


def willhaben_search_url(query: str, category: str, page: int = 1) -> str:
    """Build a Willhaben marketplace search URL for query, category (a key of WILLHABEN_CATEGORIES), and 1-based page."""
    cat = category.strip().lower()
    if cat not in WILLHABEN_CATEGORIES:
        valid = ", ".join(sorted(WILLHABEN_CATEGORIES))
        raise ValueError(f"unknown Willhaben category {category!r} (expected one of: {valid})")
    params: list[tuple[str, str]] = [("keyword", query), ("ATTRIBUTE_TREE", WILLHABEN_CATEGORIES[cat])]
    if page > 1:
        params.append(("page", str(page)))
    return f"{WILLHABEN_BASE}?{urlencode(params)}"


def _willhaben_props(page_html: str) -> dict:
    m = _NEXT_DATA_RE.search(page_html)
    if not m:
        raise ParseError("Willhaben page has no __NEXT_DATA__ JSON payload")
    try:
        data = json.loads(m.group(1))
    except ValueError as e:
        raise ParseError(f"Willhaben __NEXT_DATA__ is not valid JSON: {e}") from None
    return data.get("props", {}).get("pageProps", {})


def parse_willhaben_page(page_html: str) -> WillhabenPage:
    """Extract listings and paging metadata from a Willhaben search page's embedded __NEXT_DATA__."""
    sr = _willhaben_props(page_html).get("searchResult")
    if not isinstance(sr, dict):
        raise ParseError("Willhaben __NEXT_DATA__ has no props.pageProps.searchResult")

    rows_found = int(sr.get("rowsFound") or 0)
    rows_requested = int(sr.get("rowsRequested") or 30)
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
            seller_type=seller_type,
        ))

    return WillhabenPage(
        listings=listings,
        rows_found=rows_found,
        rows_requested=rows_requested,
    )


def parse_willhaben_offer(page_html: str) -> OfferPage:
    """Read an offer's whole text, pictures, place and handover from its own Willhaben page."""
    ad = _willhaben_props(page_html).get("advertDetails")
    if not isinstance(ad, dict):
        raise ParseError("Willhaben offer page has no props.pageProps.advertDetails")
    try:
        return _willhaben_offer(ad)
    except (KeyError, TypeError) as e:
        raise ParseError(f"Willhaben offer page is not laid out as expected: {type(e).__name__} {e}") from None


def _willhaben_offer(ad: dict) -> OfferPage:
    attributes = {a["name"]: a["values"] for a in ad["attributes"]["attribute"]}
    texts = [_clean_html(text) for text in attributes.get("DESCRIPTION", [])]
    address = ad.get("advertAddressDetails") or {}
    return OfferPage(
        text="\n".join([str(ad.get("description") or "").strip(), *texts]),
        pictures=[image["referenceImageUrl"] for image in (ad.get("advertImageList") or {}).get("advertImage") or []],
        ships=False,
        # Every page carries p2ppOptions; only one with PayLivery on lists ways to deliver.
        paylivery=bool((ad.get("p2ppOptions") or {}).get("deliveryOptions")),
        postcode=str(address.get("postCode") or "") if address.get("country") == "Österreich" else "",
        place=str(address.get("postalName") or ""),
        country=str(address.get("country") or ""),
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
_AMAZON_TITLE_RE = re.compile(r'id="productTitle"[^>]*>(.*?)</span>', re.IGNORECASE | re.DOTALL)
_AMAZON_OFFER_PART_RE = re.compile(
    r'<div\b[^>]*\bid="(?:centerCol|buybox|olpLinkWidget_feature_div|dynamic-aod-ingress-box|productDescription)"',
    re.IGNORECASE,
)
_AMAZON_PICTURE_RE = re.compile(r'"large":"(https://[^"]+)"')
_AMAZON_NO_RESULTS_RE = re.compile(
    r's-no-results|Keine Ergebnisse für|No results for',
    re.IGNORECASE,
)


def amazon_search_url(query: str, page: int = 1) -> str:
    """Build an Amazon.de search URL for query and 1-based page."""
    return f"{AMAZON_BASE}/s?{urlencode([('k', query), ('page', str(page))])}"


def parse_amazon_page(page_html: str) -> AmazonPage:
    """Extract organic (non-sponsored) listings and the next-page URL from an Amazon search page."""
    matches = list(_AMAZON_CARD_RE.finditer(page_html))
    if not matches:
        if _AMAZON_NO_RESULTS_RE.search(page_html):
            return AmazonPage(listings=[], next_url=None)
        raise ParseError("Amazon page has no search result cards and no empty-results marker")

    listings: list[Listing] = []
    seen_asins: set[str] = set()

    for m in matches:
        asin = m.group(1) or m.group(2)
        if not asin or asin in seen_asins:
            continue
        chunk = _extract_div_block(page_html, m.start())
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
            url=f"{AMAZON_BASE}/dp/{asin}",
        ))

    next_m = _AMAZON_NEXT_RE.search(page_html)
    next_href = (next_m.group(1) or next_m.group(2)) if next_m else None
    next_url = urljoin(AMAZON_BASE, html.unescape(next_href)) if next_href else None
    return AmazonPage(listings=listings, next_url=next_url)


def parse_amazon_offer(page_html: str) -> OfferPage:
    """Read an offer's text and pictures from its Amazon product page; whatever Amazon lists, it ships."""
    title = _AMAZON_TITLE_RE.search(page_html)
    if not title:
        raise ParseError("Amazon offer page has no product title")
    shown = _SCRIPT_RE.sub("", page_html)
    parts = [_clean_html(_extract_div_block(shown, m.start())) for m in _AMAZON_OFFER_PART_RE.finditer(shown)]
    return OfferPage(
        text="\n".join([_clean_html(title.group(1)), *parts]),
        pictures=list(dict.fromkeys(_AMAZON_PICTURE_RE.findall(page_html))),
        ships=True,
    )


# --- Quoka

_LD_JSON_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.IGNORECASE | re.DOTALL)
_QUOKA_PLACE_RE = re.compile(
    r'class="article-item[^>]*\blocation="(\w+)"(?:(?!class="article-item).)*?class="article-location">.*?<span>([^<]*)</span>',
    re.DOTALL,
)
_QUOKA_TEXT_RE = re.compile(r'<div class="article-description">(.*?)</div>', re.DOTALL)
_QUOKA_OFFER_PLACE_RE = re.compile(r'<span class="zip-code">([^<]*)</span>\s*<a\b[^>]*>([^<]*)</a>')


def quoka_search_url(query: str, category: str, page: int = 1) -> str:
    """Build a Quoka search URL for query, category and 1-based page."""
    params = [("q", query), ("pagesize", str(QUOKA_PAGE_SIZE)), *([("pag", str(page))] if page > 1 else [])]
    return f"{QUOKA_BASE}/anzeigen/elektronik/computer/{QUOKA_CATEGORIES[category]}/?{urlencode(params)}"


def _quoka_data(page_html: str, kind: str) -> dict:
    """Return the page's schema.org object of a kind, whose strings hold raw line breaks and HTML entities."""
    for raw in _LD_JSON_RE.findall(page_html):
        try:
            data = json.loads(raw, strict=False)
        except ValueError as e:
            raise ParseError(f"Quoka page holds data that is not valid JSON: {e}") from None
        if isinstance(data, dict) and data.get("@type") == kind:
            return data
    raise ParseError(f"Quoka page has no {kind} data")


def parse_quoka_page(page_html: str) -> NumberedPage:
    """Extract the offers of a Quoka search page; one that found nothing lists others instead."""
    if "wurden keine Ergebnisse gefunden" in page_html:
        return NumberedPage([], more=False)
    places = {ad: _clean_html(place) for ad, place in _QUOKA_PLACE_RE.findall(page_html)}
    try:
        items = _quoka_data(page_html, "ItemList")["itemListElement"]
        listings = [_quoka_listing(item, places) for item in items if "offers" in item]
    except (KeyError, TypeError) as e:
        raise ParseError(f"Quoka search page is not laid out as expected: {type(e).__name__} {e}") from None
    return NumberedPage(listings, more=len(items) >= QUOKA_PAGE_SIZE)


def _quoka_listing(item: dict, places: dict[str, str]) -> Listing:
    ad = item["url"].rsplit("/", 1)[-1].removesuffix(".html")
    return Listing(
        id=f"quoka:{ad}",
        site="quoka",
        title=_clean_html(item["name"]),
        price=parse_price(str(item["offers"].get("price") or "")),
        url=urljoin(f"{QUOKA_BASE}/", item["url"]),
        snippet=_clean_html(item.get("description") or ""),
        location=places.get(ad, ""),
    )


def parse_quoka_offer(page_html: str) -> OfferPage:
    """Read an offer's whole text, pictures and place from its own Quoka page."""
    product = _quoka_data(page_html, "Product")
    text, place = _QUOKA_TEXT_RE.search(page_html), _QUOKA_OFFER_PLACE_RE.search(page_html)
    if not text or "name" not in product:
        raise ParseError("Quoka offer page has no title or no text")
    try:
        pictures = [image["contentUrl"] for image in product.get("image") or []]
    except (KeyError, TypeError) as e:
        raise ParseError(f"Quoka offer page is not laid out as expected: {type(e).__name__} {e}") from None
    return OfferPage(
        text=f"{_clean_html(product['name'])}\n{_clean_html(text.group(1))}",
        pictures=pictures,
        ships=False,
        place=" ".join(_clean_html(part) for part in place.groups()) if place else "",
        country="Deutschland",
    )


# --- Alternate's outlet

_ALTERNATE_CARD_RE = re.compile(r'<a href="(/[^"]*/html/product/(\d+))" class="card\b.*?</a>', re.DOTALL)
_ALTERNATE_NAME_RE = re.compile(r'class="product-name [^"]*">(.*?)</div>', re.DOTALL)
_ALTERNATE_DETAILS_RE = re.compile(r'class="product-bullet-list">(.*?)</ul>', re.DOTALL)
_ALTERNATE_PRICE_RE = re.compile(r'class="price ?">([^<]+)<')
_ALTERNATE_PAGE_RE = re.compile(r'href="/Outlet/[^"]*\?page=(\d+)"')
_ALTERNATE_TEXT_RE = re.compile(r'<div\b[^>]*\bid="(?:product-top-right|product-description-tab)"')

_ALTERNATE_SHIPPING_RE = re.compile(r"Versandkosten ab €\s*([\d.,]+)")


def alternate_outlet_url(category: str, page: int = 1) -> str:
    """Build the URL of a 1-based page of what Alternate's outlet has in a category; the outlet has no search."""
    return f"{ALTERNATE_BASE}/Outlet/{ALTERNATE_CATEGORIES[category]}" + (f"?page={page}" if page > 1 else "")


def parse_alternate_page(page_html: str, page: int) -> NumberedPage:
    """Extract the returned goods a page of Alternate's outlet lists."""
    listings = []
    for card in _ALTERNATE_CARD_RE.finditer(page_html):
        name, price = _ALTERNATE_NAME_RE.search(card.group(0)), _ALTERNATE_PRICE_RE.search(card.group(0))
        if not name or not price:
            raise ParseError("Alternate outlet card has no name or no price")
        details = _ALTERNATE_DETAILS_RE.search(card.group(0))
        listings.append(Listing(
            id=f"alternate:{card.group(2)}",
            site="alternate",
            title=_clean_html(name.group(1)),
            price=parse_price(price.group(1)),
            url=f"{ALTERNATE_BASE}{card.group(1)}",
            snippet=f"B-Ware. {_clean_html(details.group(1)) if details else ''}",
            seller_type="commercial",
        ))
    if not listings:
        raise ParseError("Alternate outlet page has no product cards")
    return NumberedPage(listings, more=any(int(n) > page for n in _ALTERNATE_PAGE_RE.findall(page_html)))


def parse_alternate_offer(page_html: str) -> OfferPage:
    """Read what Alternate says about one returned piece; its pictures show the product and not the piece."""
    shown = _SCRIPT_RE.sub("", page_html)
    parts = [_clean_html(_extract_div_block(shown, m.start())) for m in _ALTERNATE_TEXT_RE.finditer(shown)]
    if not any("B-Ware" in part for part in parts):
        raise ParseError("Alternate page does not describe a returned piece")
    text = "\n".join(parts)
    shipping = _ALTERNATE_SHIPPING_RE.search(text)
    return OfferPage(text=text, pictures=[], ships=True, shipping_from=parse_price(shipping.group(1)) if shipping else None)


# --- Geizhals search, product offers, and 1-year price history

_GH_ARTICLE_RE = re.compile(r'<article\b[^>]*class="[^"]*galleryview__item[^"]*"[^>]*>(.*?)</article>', re.IGNORECASE | re.DOTALL)
_GH_PRODUCT_URL_RE = re.compile(r'href="((?:https?://geizhals\.at)?/[^"#?]*-a(\d+)\.html)"', re.IGNORECASE)
_GH_NAME_LINK_RE = re.compile(r'class="galleryview__name-link"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
_GH_SERP_PRICE_RE = re.compile(r'class="(?:price|gh_price)"[^>]*>([^<]+)<', re.IGNORECASE)
_GH_SEARCH_EMPTY_RE = re.compile(r'Keine Produkte gefunden|keine Treffer|0 Produkte|data-what="fs"', re.IGNORECASE)

_GH_OFFER_RE = re.compile(r'<div\s+class="offer offer--(\w+)[^"]*"\s+id="offer-index-\d+"')
_GH_OFFER_PRICE_RE = re.compile(r'class="gh_price">\s*€\s*([\d.]+,\d\d)\s*<')
_GH_OFFER_SHOP_RE = re.compile(r'data-merchant-name="([^"]*)"')
_GH_NO_OFFERS_RE = re.compile(r'Derzeit keine Angebote|pricerange-no-offers|keine Angebote', re.IGNORECASE)

_GH_BAROMETER_ITEM_RE = re.compile(
    r'class="barometer__extrema_item\s+barometer__(min|median|max)"[^>]*>.*?class="barometer__extrema_value"[^>]*>([^<]+)<',
    re.IGNORECASE | re.DOTALL,
)
_GH_BAROMETER_CURRENT_RE = re.compile(r'class="barometer__current_label_value"[^>]*>([^<]+)<', re.IGNORECASE)
_GH_NO_HISTORY_RE = re.compile(
    r'pricehistory-nodata|gh-chart__message--empty|Keine Angebote in diesem Zeitraum|Keine Preisentwicklungsdaten',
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
    articles = _GH_ARTICLE_RE.findall(page_html)
    if not articles:
        if _GH_SEARCH_EMPTY_RE.search(page_html):
            return []
        raise ParseError("Geizhals search page has no result cards and no empty-results marker")

    candidates: list[GeizhalsCandidate] = []
    seen: set[str] = set()
    for art in articles:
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
    if not starts:
        if _GH_NO_OFFERS_RE.search(page_html):
            return None
        raise ParseError("Geizhals product page has no offers and no no-offers marker")

    in_stock: list[GeizhalsOffer] = []
    for this, after in zip(starts, starts[1:] + [None]):
        block = page_html[this.end() : after.start() if after else len(page_html)]
        price_m, shop_m = _GH_OFFER_PRICE_RE.search(block), _GH_OFFER_SHOP_RE.search(block)
        if not price_m or not shop_m:
            raise ParseError("Geizhals offer block is missing price or shop")
        if this.group(1) != "available":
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

    if values["min"] is None and values["median"] is None and values["max"] is None:
        if _GH_NO_HISTORY_RE.search(_SCRIPT_RE.sub("", page_html)):
            return PriceHistory(current=current)
        raise ParseError("Geizhals price history page has no rendered barometer")

    return PriceHistory(
        low=values["min"],
        median=values["median"],
        high=values["max"],
        current=current,
    )


# --- graphics card models

_CARD_RE = re.compile(r"\b(rtx|gtx|rx)[\s-]*(\d{4})\s*(ti)?\s*(super|xtx|xt|gre|d)?\b", re.IGNORECASE)


def card_model(text: str) -> str | None:
    """Return the first graphics card a text names, without its maker: "ASUS ROG RTX4090 OC" is an "rtx 4090"."""
    m = _CARD_RE.search(text)
    return " ".join(filter(None, m.groups())).lower() if m else None
