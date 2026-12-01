"""Agent 1: Trend Scout.

Finds product ideas whose demand is high RELATIVE TO competition and queues them
as DISCOVERED candidates for the STL Finder.

Inputs
  * ideas: generic product keywords (ideas.txt). Seed it yourself; the Scout does
    not scrape model sites. Trademarked/character ideas are rejected up front.
  * Market data (competition, price, demand proxy):
      - EtsyClient: official Etsy Open API v3 (needs a key; see README)
      - FileMarketSource: a JSON snapshot (offline testing, or your own research)
  * Trend data (momentum, seasonality), optional:
      - CsvTrends: CSV files exported from trends.google.com (manual but reliable)
      - PyTrends: best-effort, fails soft. pytrends is archived and often 429s.

Honest limits
  * Etsy does not publish per-listing sales. Demand is INFERRED from lifetime
    views / listing age x an assumed conversion rate (config [scout]). Treat the
    numbers as a ranking signal, not a forecast, and calibrate with real sales.
  * The network adapters take injectable fetch functions so the logic is tested
    offline. The live Etsy/Trends calls have not been exercised from the build
    sandbox; run them yourself and check the first results by hand.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Protocol

from .. import licenses

SECONDS_PER_MONTH = 30.44 * 86400


# ----------------------------------------------------------------------------
# Market data
# ----------------------------------------------------------------------------
@dataclass
class Listing:
    price: float | None
    views: int
    favorers: int
    created_ts: float | None
    url: str | None = None


@dataclass
class Market:
    keyword: str
    count: int                      # total active listings matching the keyword (supply)
    listings: list[Listing] = field(default_factory=list)  # top-ranked sample


class MarketSource(Protocol):
    def market(self, keyword: str) -> Market | None: ...


class EtsyError(Exception):
    pass


class EtsyAuthError(EtsyError):
    pass


def _default_http_get(url: str, headers: dict) -> tuple[int, dict, dict]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode()), dict(r.headers)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            data = json.loads(body)
        except ValueError:
            data = {"error": body[:200]}
        return e.code, data, dict(e.headers or {})


class EtsyClient:
    """Read-only Etsy Open API v3 search. Env var ETSY_API_KEY must be
    'keystring:shared_secret' (Etsy's documented x-api-key format)."""

    URL = "https://openapi.etsy.com/v3/application/listings/active"

    def __init__(self, api_key: str, http_get: Callable | None = None, min_interval: float = 0.25,
                 max_retries: int = 3, sleep: Callable[[float], None] = time.sleep, limit: int = 100):
        if not api_key:
            raise EtsyAuthError("No Etsy API key. Set ETSY_API_KEY to 'keystring:shared_secret'.")
        self.api_key = api_key
        self.http_get = http_get or _default_http_get
        self.min_interval = min_interval  # personal keys are rate limited; stay well under it
        self.max_retries = max_retries
        self.sleep = sleep
        self.limit = min(limit, 100)
        self._last = 0.0

    def market(self, keyword: str) -> Market | None:
        q = urllib.parse.urlencode({"keywords": keyword, "limit": self.limit, "sort_on": "score", "state": "active"})
        url = f"{self.URL}?{q}"
        headers = {"x-api-key": self.api_key, "Accept": "application/json"}
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            status, data, hdrs = self.http_get(url, headers)
            if status == 200:
                return self._parse(keyword, data)
            if status in (401, 403):
                raise EtsyAuthError(
                    f"Etsy rejected the key (HTTP {status}). New keys stay 'pending approval' for a while, "
                    "and the key must be formatted 'keystring:shared_secret'."
                )
            if status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                retry_after = 0.0
                try:
                    retry_after = float({k.lower(): v for k, v in hdrs.items()}.get("retry-after", 0))
                except (TypeError, ValueError):
                    pass
                self.sleep(max(retry_after, 2.0 * (attempt + 1)))
                continue
            raise EtsyError(f"Etsy request failed for {keyword!r}: HTTP {status} {str(data)[:120]}")
        raise EtsyError("unreachable")

    @staticmethod
    def _parse(keyword: str, data: dict) -> Market:
        listings = []
        for r in data.get("results", []):
            price = None
            p = r.get("price") or {}
            if p.get("currency_code") == "USD" and p.get("divisor"):
                price = p["amount"] / p["divisor"]
            listings.append(Listing(
                price=price,
                views=int(r.get("views") or 0),
                favorers=int(r.get("num_favorers") or 0),
                created_ts=r.get("original_creation_timestamp") or r.get("creation_timestamp"),
                url=r.get("url"),
            ))
        return Market(keyword, int(data.get("count") or 0), listings)


class FileMarketSource:
    """JSON snapshot: {"keyword": {"count": N, "listings": [{"price":..,"views":..,"favorers":..,"created_ts":..}]}}"""

    def __init__(self, path: str | Path):
        with open(path) as f:
            self.data = {k.lower(): v for k, v in json.load(f).items()}

    def market(self, keyword: str) -> Market | None:
        d = self.data.get(keyword.lower())
        if d is None:
            return None
        ls = [Listing(x.get("price"), int(x.get("views", 0)), int(x.get("favorers", 0)), x.get("created_ts"), x.get("url"))
              for x in d.get("listings", [])]
        return Market(keyword, int(d.get("count", len(ls))), ls)


# ----------------------------------------------------------------------------
# Trend data
# ----------------------------------------------------------------------------
@dataclass
class TrendSignal:
    momentum: float        # recent interest vs same period a year ago (or vs baseline)
    seasonal_ratio: float  # peak calendar month / average month (needs 2+ years)
    seasonal: bool
    in_season: bool
    peak_month: int | None
    weeks: int


def slug(keyword: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", keyword.lower()).strip("_")


def parse_trends_csv(text: str) -> list[tuple[date, float]]:
    """Parse a CSV exported from trends.google.com (Week/Month,value rows after a header)."""
    pts = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2:
            continue
        d = None
        for fmt in ("%Y-%m-%d", "%Y-%m"):
            try:
                d = datetime.strptime(row[0].strip(), fmt).date()
                break
            except ValueError:
                pass
        if d is None:
            continue
        v = row[1].strip()
        try:
            pts.append((d, 0.5 if v.startswith("<") else float(v)))
        except ValueError:
            continue
    return sorted(pts)


def analyze_series(points: list[tuple[date, float]], today: date, seasonal_threshold: float = 1.6) -> TrendSignal | None:
    n = len(points)
    if n < 26:
        return None
    vals = [v for _, v in points]
    recent = statistics.fmean(vals[-13:])
    if n >= 65:
        base = statistics.fmean(vals[-65:-52])   # same 13 weeks a year earlier (season-adjusted)
    else:
        base = statistics.fmean(vals[:-13])
    momentum = recent / base if base > 0 else (2.0 if recent > 0 else 1.0)

    seasonal_ratio, seasonal, in_season, peak = 1.0, False, True, None
    if n >= 104:
        by_month: dict[int, list[float]] = {}
        for d, v in points:
            by_month.setdefault(d.month, []).append(v)
        means = {m: statistics.fmean(vs) for m, vs in by_month.items()}
        overall = statistics.fmean(means.values())
        if overall > 0:
            peak = max(means, key=means.get)
            seasonal_ratio = means[peak] / overall
            seasonal = seasonal_ratio >= seasonal_threshold
            in_season = means.get(today.month, 0) >= 0.8 * means[peak]
    return TrendSignal(round(momentum, 3), round(seasonal_ratio, 3), seasonal, in_season, peak, n)


class CsvTrends:
    """Reads <dir>/<keyword_slug>.csv exported from Google Trends ('Download' on the chart)."""

    def __init__(self, directory: str | Path, seasonal_threshold: float = 1.6):
        self.dir = Path(directory)
        self.threshold = seasonal_threshold

    def signal(self, keyword: str, today: date) -> TrendSignal | None:
        p = self.dir / f"{slug(keyword)}.csv"
        if not p.exists():
            return None
        return analyze_series(parse_trends_csv(p.read_text(encoding="utf-8-sig")), today, self.threshold)


class PyTrends:
    """Best-effort live Trends via the archived pytrends package. Fails soft: any
    error (429, missing package, schema change) returns None so the run continues."""

    def __init__(self, seasonal_threshold: float = 1.6, geo: str = "US"):
        self.threshold, self.geo = seasonal_threshold, geo

    def signal(self, keyword: str, today: date) -> TrendSignal | None:
        try:
            from pytrends.request import TrendReq  # type: ignore
            t = TrendReq(hl="en-US", tz=300, retries=2, backoff_factor=1.0)
            t.build_payload([keyword], timeframe="today 5-y", geo=self.geo)
            df = t.interest_over_time()
            pts = [(i.date(), float(v)) for i, v in zip(df.index, df[keyword])]
            time.sleep(2.0)
            return analyze_series(pts, today, self.threshold)
        except Exception:
            return None


# ----------------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------------
@dataclass
class ScoutResult:
    keyword: str
    status: str                     # "added" | "skipped" | "would_add"
    reason: str = ""
    competitor_count: int | None = None
    median_price: float | None = None
    opportunity: float | None = None
    est_monthly_demand: float | None = None
    momentum: float | None = None
    seasonal: bool | None = None
    in_season: bool | None = None
    rank_score: float = 0.0
    candidate_id: int | None = None


def estimate_market(m: Market, cfg: dict, now: float) -> dict | None:
    sc = cfg["scout"]
    if len(m.listings) < sc["min_listings_for_estimate"]:
        return None
    sales = []
    for l in m.listings:
        age_months = max(((now - l.created_ts) / SECONDS_PER_MONTH) if l.created_ts else 12.0, 1.0)
        sales.append(l.views / age_months * sc["conversion_rate"])
    prices = [l.price for l in m.listings if l.price]
    opportunity = statistics.median(sales) * sc["sample_bias_shrink"]
    return {
        "median_price": round(statistics.median(prices), 2) if prices else None,
        "opportunity": round(opportunity, 3),
        "est_monthly_demand": round(opportunity * m.count, 1),
        "sample_size": len(m.listings),
        "price_p25_p75": [round(q, 2) for q in (statistics.quantiles(prices, n=4)[0], statistics.quantiles(prices, n=4)[2])]
        if len(prices) >= 4 else None,
    }


def rank_score(opportunity: float | None, trend: TrendSignal | None) -> float:
    base = opportunity if opportunity is not None else 1.0
    if trend is None:
        return round(base, 4)
    mom = min(max(trend.momentum, 0.5), 1.5)
    season = 0.5 if (trend.seasonal and not trend.in_season) else 1.0
    return round(base * mom * season, 4)


def load_ideas(path: str | Path) -> list[str]:
    ideas, seen = [], set()
    for line in Path(path).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line and line.lower() not in seen:
            seen.add(line.lower())
            ideas.append(line)
    return ideas


def run(db, cfg: dict, ideas: list[str], market_source: MarketSource | None, trends_source=None,
        top_n: int = 10, now: float | None = None, dry_run: bool = False) -> list[ScoutResult]:
    """Score every idea, then queue the best `top_n` as DISCOVERED candidates."""
    sc = cfg["scout"]
    now = now or time.time()
    today = date.fromtimestamp(now)
    existing = {r["title"].lower() for r in db.list()}
    results: list[ScoutResult] = []
    scored: list[tuple[ScoutResult, dict]] = []

    for kw in ideas:
        if kw.lower() in existing:
            results.append(ScoutResult(kw, "skipped", "already in the database"))
            continue
        flags = licenses.ip_flags(kw)
        if flags:
            results.append(ScoutResult(kw, "skipped", f"third-party IP keyword ({', '.join(flags)})"))
            continue

        est, m = None, None
        if market_source is not None:
            try:
                m = market_source.market(kw)
            except EtsyAuthError:
                raise
            except EtsyError as e:
                results.append(ScoutResult(kw, "skipped", str(e)))
                continue
            if m is None or m.count == 0:
                results.append(ScoutResult(kw, "skipped", "no market data / no listings"))
                continue
            est = estimate_market(m, cfg, now)
            if est is None:
                results.append(ScoutResult(kw, "skipped", "sample too small to estimate demand"))
                continue
            if est["median_price"] is not None and est["median_price"] < sc["min_median_price"]:
                results.append(ScoutResult(kw, "skipped", f"median price ${est['median_price']} below ${sc['min_median_price']}",
                                           competitor_count=m.count, median_price=est["median_price"]))
                continue
            if est["opportunity"] < sc["min_opportunity_to_add"]:
                results.append(ScoutResult(kw, "skipped", f"opportunity {est['opportunity']} too low (crowded or weak demand)",
                                           competitor_count=m.count, median_price=est["median_price"], opportunity=est["opportunity"]))
                continue

        trend = trends_source.signal(kw, today) if trends_source is not None else None
        r = ScoutResult(
            kw, "would_add" if dry_run else "added",
            competitor_count=m.count if m else None,
            median_price=est["median_price"] if est else None,
            opportunity=est["opportunity"] if est else None,
            est_monthly_demand=est["est_monthly_demand"] if est else None,
            momentum=trend.momentum if trend else None,
            seasonal=trend.seasonal if trend else None,
            in_season=trend.in_season if trend else None,
            rank_score=rank_score(est["opportunity"] if est else None, trend),
        )
        evidence = {"market": est, "trend": asdict(trend) if trend else None,
                    "assumptions": {k: sc[k] for k in ("conversion_rate", "sample_bias_shrink")}}
        scored.append((r, evidence))

    scored.sort(key=lambda x: x[0].rank_score, reverse=True)
    for i, (r, evidence) in enumerate(scored):
        if i >= top_n:
            r.status, r.reason = "skipped", f"ranked below top {top_n}"
        elif not dry_run:
            r.candidate_id = db.add_candidate(
                r.keyword, actor="agent:scout",
                source_url="https://www.etsy.com/search?q=" + urllib.parse.quote(r.keyword),
                est_monthly_demand=r.est_monthly_demand, competitor_count=r.competitor_count,
                median_competitor_price=r.median_price, scout_json=evidence,
            )
        results.append(r)
    return results


def format_results(results: list[ScoutResult]) -> str:
    rows = sorted(results, key=lambda r: (r.status not in ("added", "would_add"), -r.rank_score))
    out = [f"{'idea':<28}{'status':<10}{'opp':>7}{'compet.':>9}{'med $':>8}{'mom':>6}  note"]
    for r in rows:
        f = lambda v, fmt: (format(v, fmt) if v is not None else "-")
        season = "seasonal, OUT of season" if r.seasonal and not r.in_season else "seasonal" if r.seasonal else ""
        note = "; ".join(x for x in (r.reason, season, f"-> #{r.candidate_id}" if r.candidate_id else "") if x)
        out.append(f"{r.keyword:<28}{r.status:<10}{f(r.opportunity, '.2f'):>7}{f(r.competitor_count, ','):>9}"
                   f"{f(r.median_price, '.2f'):>8}{f(r.momentum, '.2f'):>6}  {note}")
    return "\n".join(out)
