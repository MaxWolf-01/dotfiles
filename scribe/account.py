"""`scribe usage`: what the ElevenLabs plan has left, and what this machine sent in the period."""

import calendar
import datetime as dt
import os
import sys

import httpx

from scribe.common import Failed, hms, read_json
from scribe.services import ELEVENLABS_URL, SERVICES, from_environment, service_of
from scribe.words import store


API = ELEVENLABS_URL.split("/v1/")[0]
SCRIBE_CREDITS_PER_HOUR = 1100
"""What a Scribe v2 request without keyterms has cost: 1,203 credits for 3,936 s of audio on the Starter plan."""
USAGE_BAR = 30
"""Cells in `usage`'s credits bar."""
PERIODS = {"monthly_period": (1, "monthly"), "3_month_period": (3, "quarterly"),
           "6_month_period": (6, "half-yearly"), "annual_period": (12, "yearly")}
"""ElevenLabs' billing and refresh periods: their length in months, and how a bill for them reads."""


def account(method: str, path: str, **kwargs) -> dict:
    """One request to the ElevenLabs API about the account; its JSON answer."""
    try:
        r = httpx.request(method, API + path, headers={"xi-api-key": from_environment(SERVICES["elevenlabs"])["ELEVENLABS_API_KEY"]}, timeout=60, **kwargs)
    except httpx.HTTPError as exc:
        raise Failed(f"the request to ElevenLabs failed ({exc!r}). Check the network and run again.")
    if r.status_code != 200:
        raise Failed(f"ElevenLabs answered {r.status_code} to {method} {path}: {r.text[:400]}")
    return r.json()


def account_usage(start: dt.datetime) -> dict[str, dict]:
    """The account's use since start, by model name: requests, minutes of audio, credits and USD.

    The endpoint is the one ElevenLabs names as the successor of /v1/usage/character-stats; its
    reference page is missing, so the request's shape is what its validation errors asked for."""
    now = dt.datetime.now()
    span = int((now - start).total_seconds())
    body = account("POST", "/v1/workspace/analytics/query/usage-by-product-over-time", json={
        "start_time": int(start.timestamp() * 1000), "end_time": int(now.timestamp() * 1000),
        "interval_seconds": span, "group_by": ["model"],
    })
    models: dict[str, dict] = {}
    for row in (dict(zip(body["columns"], row)) for row in body["rows"]):
        if row["usage_count"]:
            u = models.setdefault(row.get("model_name") or row["model"], {"requests": 0, "minutes": 0.0, "credits": 0, "usd": 0.0})
            u["requests"] += row["usage_count"]
            u["minutes"] += row["total_minutes"]
            u["credits"] += row["total_usage"]
            u["usd"] += row["total_cost"]
    return models


def months_before(t: dt.datetime, n: int) -> dt.datetime:
    """The same day n months earlier, or that month's last day where it is shorter."""
    y, m = divmod(t.year * 12 + t.month - 1 - n, 12)
    return t.replace(year=y, month=m + 1, day=min(t.day, calendar.monthrange(y, m + 1)[1]))


def sent_since(start: dt.datetime) -> list[tuple[dt.datetime, dict]]:
    """The requests to ElevenLabs kept in the store that were made since start, oldest first."""
    sent = []
    for p in store().glob("*.json") if store().is_dir() else []:
        r = read_json(p)
        if service_of(r) == "elevenlabs" and (at := dt.datetime.fromisoformat(r["at"]).replace(tzinfo=None)) >= start:
            sent.append((at, r))
    return sorted(sent, key=lambda s: s[0])


def usage() -> None:
    """Show the ElevenLabs plan: credits left and the hours of Scribe they buy, the reset date, the next bill,
    and this billing period's use, by model and by the recordings this machine sent."""
    plan = account("GET", "/v1/user/subscription")
    months, billed = PERIODS.get(plan.get("character_refresh_period"), (1, ""))
    reset = dt.datetime.fromtimestamp(plan["next_character_count_reset_unix"])
    start = months_before(reset, months)
    used, limit = plan["character_count"], plan["character_limit"]
    left = max(limit - used, 0)
    bill = plan.get("next_invoice") or {}
    currency = plan["currency"].upper()
    paint = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

    def sgr(code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if paint else text

    filled = round(USAGE_BAR * min(used / limit, 1)) if limit else USAGE_BAR
    lines = [
        sgr("1", f"{plan['tier'].capitalize()} plan, {plan['status']}"
            + (f", billed {PERIODS.get(plan.get('billing_period'), (0, ''))[1]}" if plan.get("billing_period") else "")),
        *([f"{sgr('2', 'next bill')}  {bill['amount_due_cents'] / 100:.2f} {currency} on "
           f"{dt.datetime.fromtimestamp(bill['next_payment_attempt_unix']):%Y-%m-%d}"]
          if bill.get("next_payment_attempt_unix") else []),
        "",
        f"{sgr('2', 'credits  ')}  {sgr('36', '█' * filled)}{sgr('2', '░' * (USAGE_BAR - filled))}  {used:,} of {limit:,} used",
        f"           {sgr('1', f'{left:,} left')} until {reset:%Y-%m-%d} ({(reset - dt.datetime.now()).days} days)",
        f"           about {left / SCRIBE_CREDITS_PER_HOUR:.1f} h of Scribe without keyterms; "
        + ("past them, ElevenLabs refuses requests" if not plan.get("max_credit_limit_extension")
           else f"past them, usage-based billing, {plan['current_overage']['amount']} {currency} so far"),
        "",
    ]
    try:
        models = account_usage(start)
    except Failed as exc:
        models = {}
        lines.append(f"{sgr('1', f'used since {start:%Y-%m-%d}')}: unknown, {exc}")
    if models:
        lines.append(sgr("1", f"used since {start:%Y-%m-%d}"))
        width = max(map(len, models))
        for model, u in models.items():
            lines.append(f"  {model:<{width}}  {u['requests']:>3} requests  {hms(u['minutes'] * 60):>8} of audio  "
                         f"{u['credits']:>6,} credits  {u['usd']:.2f} USD")
    if sent := sent_since(start):
        lines += ["", sgr("1", f"sent from this machine since {start:%Y-%m-%d}")]
        for at, r in sent:
            req = r["request"]
            credits = int(req["headers"].get("character-cost", 0))
            lines.append(f"  {sgr('2', f'{at:%Y-%m-%d}')}  {hms(r['end'] - r['start']):>8}  {credits:>6,} credits  audio {r['files'][0]['sha256'][:12]}"
                         + (", with keyterms" if req.get("keyterms") else ""))
    print("\n".join(lines))
