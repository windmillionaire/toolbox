from __future__ import annotations

import json
import logging
import math
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from app.db import Database, utc_now
from app.privacy import is_cusip_symbol
from app.tz import today_in_tz

US_MARKET_TZ = "America/New_York"

logger = logging.getLogger("portfolio_planner.market_data")

QUOTE_TTL_MINUTES = 15
META_TTL_HOURS = 24
TREASURY_TTL_HOURS = 6

_NOMINAL_TAG_MAP: list[tuple[str, str]] = [
    ("BC_1MONTH", "1M"),
    ("BC_3MONTH", "3M"),
    ("BC_6MONTH", "6M"),
    ("BC_1YEAR", "1Y"),
    ("BC_2YEAR", "2Y"),
    ("BC_3YEAR", "3Y"),
    ("BC_5YEAR", "5Y"),
    ("BC_7YEAR", "7Y"),
    ("BC_10YEAR", "10Y"),
    ("BC_20YEAR", "20Y"),
    ("BC_30YEAR", "30Y"),
]

_REAL_TAG_MAP: list[tuple[str, str]] = [
    ("TC_5YEAR", "5Y"),
    ("TC_7YEAR", "7Y"),
    ("TC_10YEAR", "10Y"),
    ("TC_20YEAR", "20Y"),
    ("TC_30YEAR", "30Y"),
]


def _parse_treasury_xml(xml_bytes: bytes, tag_map: list[tuple[str, str]]) -> tuple[str, dict[str, float]]:
    """Parse latest entry from home.treasury.gov Atom XML yield curve feed."""
    root = ET.fromstring(xml_bytes)
    entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
    if not entries:
        return "", {}
    props = entries[-1].find(".//{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}properties")
    if props is None:
        return "", {}
    raw_map = {child.tag.split("}")[-1]: (child.text or "").strip() for child in props}
    as_of = str(raw_map.get("NEW_DATE") or "")[:10]
    rates: dict[str, float] = {}
    for xml_tag, label in tag_map:
        val_s = raw_map.get(xml_tag, "")
        if not val_s:
            continue
        try:
            v = float(val_s)
            if math.isfinite(v):
                rates[label] = round(v, 3)
        except ValueError:
            continue
    return as_of, rates


def _tiingo_symbol(symbol: str) -> str:
    return (symbol or "").strip().upper().replace(".", "-")

# Curated fallback ETF top-holdings & sector weightings so indirect-overlap analysis
# stays informative even when Yahoo's funds_data endpoint omits a fund or is throttled.
FALLBACK_ETF_PROFILES: dict[str, dict[str, Any]] = {
    "VTI": {
        "sector_weights": {
            "Technology": 31.5,
            "Financial Services": 13.8,
            "Healthcare": 11.4,
            "Consumer Cyclical": 10.6,
            "Industrials": 9.3,
            "Communication Services": 8.8,
            "Consumer Defensive": 5.5,
            "Energy": 3.5,
            "Real Estate": 2.6,
            "Utilities": 2.3,
            "Basic Materials": 2.2,
        },
        "top_holdings": [
            {"symbol": "AAPL", "name": "Apple", "weight_pct": 6.2},
            {"symbol": "MSFT", "name": "Microsoft", "weight_pct": 5.8},
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 5.5},
            {"symbol": "AMZN", "name": "Amazon", "weight_pct": 3.5},
            {"symbol": "META", "name": "Meta Platforms", "weight_pct": 2.4},
            {"symbol": "GOOGL", "name": "Alphabet", "weight_pct": 2.0},
            {"symbol": "AVGO", "name": "Broadcom", "weight_pct": 1.6},
            {"symbol": "TSLA", "name": "Tesla", "weight_pct": 1.5},
            {"symbol": "AMD", "name": "AMD", "weight_pct": 0.42},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 0.24},
            {"symbol": "INTC", "name": "Intel", "weight_pct": 0.20},
        ],
    },
    "VOO": {
        "sector_weights": {
            "Technology": 32.5,
            "Financial Services": 13.5,
            "Healthcare": 11.2,
            "Consumer Cyclical": 10.5,
            "Communication Services": 9.2,
            "Industrials": 8.4,
            "Consumer Defensive": 5.8,
            "Energy": 3.4,
            "Utilities": 2.4,
            "Real Estate": 2.2,
            "Basic Materials": 2.0,
        },
        "top_holdings": [
            {"symbol": "AAPL", "name": "Apple", "weight_pct": 6.9},
            {"symbol": "MSFT", "name": "Microsoft", "weight_pct": 6.4},
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 6.1},
            {"symbol": "AMZN", "name": "Amazon", "weight_pct": 3.9},
            {"symbol": "META", "name": "Meta Platforms", "weight_pct": 2.6},
            {"symbol": "AVGO", "name": "Broadcom", "weight_pct": 1.8},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 0.27},
        ],
    },
    "QQQ": {
        "sector_weights": {
            "Technology": 51.0,
            "Communication Services": 16.0,
            "Consumer Cyclical": 13.0,
            "Healthcare": 6.0,
            "Consumer Defensive": 5.5,
            "Industrials": 4.8,
            "Utilities": 1.4,
            "Energy": 0.5,
        },
        "top_holdings": [
            {"symbol": "AAPL", "name": "Apple", "weight_pct": 8.9},
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 8.4},
            {"symbol": "MSFT", "name": "Microsoft", "weight_pct": 8.1},
            {"symbol": "AVGO", "name": "Broadcom", "weight_pct": 5.0},
            {"symbol": "AMZN", "name": "Amazon", "weight_pct": 5.2},
            {"symbol": "META", "name": "Meta Platforms", "weight_pct": 4.5},
            {"symbol": "TSLA", "name": "Tesla", "weight_pct": 3.2},
            {"symbol": "AMD", "name": "AMD", "weight_pct": 1.3},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 0.78},
            {"symbol": "QCOM", "name": "Qualcomm", "weight_pct": 1.1},
        ],
    },
    "SMH": {
        "sector_weights": {"Technology": 100.0},
        "top_holdings": [
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 20.5},
            {"symbol": "TSM", "name": "TSMC", "weight_pct": 12.5},
            {"symbol": "AVGO", "name": "Broadcom", "weight_pct": 8.0},
            {"symbol": "AMD", "name": "AMD", "weight_pct": 5.2},
            {"symbol": "TXN", "name": "Texas Instruments", "weight_pct": 5.0},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 4.8},
            {"symbol": "QCOM", "name": "Qualcomm", "weight_pct": 4.6},
            {"symbol": "ASML", "name": "ASML", "weight_pct": 4.5},
            {"symbol": "AMAT", "name": "Applied Materials", "weight_pct": 4.4},
            {"symbol": "INTC", "name": "Intel", "weight_pct": 4.0},
        ],
    },
    "VXUS": {
        "sector_weights": {
            "Financial Services": 21.5,
            "Industrials": 14.5,
            "Technology": 13.0,
            "Consumer Cyclical": 10.5,
            "Healthcare": 9.5,
            "Consumer Defensive": 7.5,
            "Basic Materials": 7.0,
            "Energy": 5.5,
            "Communication Services": 5.0,
            "Utilities": 3.2,
            "Real Estate": 2.8,
        },
        "top_holdings": [
            {"symbol": "TSM", "name": "TSMC", "weight_pct": 2.4},
            {"symbol": "ASML", "name": "ASML", "weight_pct": 1.0},
            {"symbol": "SAP", "name": "SAP", "weight_pct": 0.9},
        ],
    },
    "VT": {
        "sector_weights": {
            "Technology": 25.0,
            "Financial Services": 16.5,
            "Industrials": 11.0,
            "Healthcare": 10.6,
            "Consumer Cyclical": 10.5,
            "Communication Services": 7.5,
            "Consumer Defensive": 6.2,
            "Energy": 4.2,
            "Basic Materials": 3.8,
            "Real Estate": 2.6,
            "Utilities": 2.5,
        },
        "top_holdings": [
            {"symbol": "AAPL", "name": "Apple", "weight_pct": 4.0},
            {"symbol": "MSFT", "name": "Microsoft", "weight_pct": 3.7},
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 3.5},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 0.15},
        ],
    },
}
# Alias common equivalent index funds to the same fallback profiles
for _alias, _base in [
    ("FSKAX", "VTI"),
    ("VTSAX", "VTI"),
    ("ITOT", "VTI"),
    ("SWTSX", "VTI"),
    ("FZROX", "VTI"),
    ("SPY", "VOO"),
    ("IVV", "VOO"),
    ("FXAIX", "VOO"),
    ("VFIAX", "VOO"),
    ("SWPPX", "VOO"),
    ("QQQM", "QQQ"),
    ("SOXX", "SMH"),
    ("FTIHX", "VXUS"),
    ("IXUS", "VXUS"),
    ("VTIAX", "VXUS"),
    ("VTWAX", "VT"),
]:
    FALLBACK_ETF_PROFILES[_alias] = FALLBACK_ETF_PROFILES[_base]


def _is_fresh(updated_at: str, *, minutes: int = QUOTE_TTL_MINUTES) -> bool:
    if not updated_at:
        return False
    try:
        ts = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        return datetime.now(UTC) - ts <= timedelta(minutes=minutes)
    except ValueError:
        return False


def _is_quotable_symbol(symbol: str) -> bool:
    s = (symbol or "").strip().upper()
    if not s or s.startswith("NAME:") or s in {"CASH", "USD", "CORE"}:
        return False
    if is_cusip_symbol(s):
        return False
    if len(s) > 12 or " " in s:
        return False
    return True


class MarketDataService:
    def __init__(self, db: Database, *, tiingo_api_key: str = "") -> None:
        self.db = db
        self.tiingo_api_key = (tiingo_api_key or "").strip()
        self._treasury_lock = threading.Lock()
        self._treasury_cache: dict[str, Any] | None = None
        self._treasury_fetched_at: datetime | None = None

    @property
    def primary_provider(self) -> str:
        return "tiingo" if self.tiingo_api_key else "yfinance"

    def get_cached(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        return self.db.get_market_cache(symbols)

    def _http_get_json(self, url: str, headers: dict[str, str], timeout: int = 8) -> Any:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _http_get_bytes(self, url: str, timeout: int = 8) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": "portfolio-planner/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()

    def get_treasury_yield_curve(self, *, force: bool = False) -> dict[str, Any]:
        """Fetch and cache (6h) official daily US Treasury nominal & TIPS real yield curves (no API key required)."""
        with self._treasury_lock:
            if (
                not force
                and self._treasury_cache is not None
                and self._treasury_fetched_at is not None
                and datetime.now(UTC) - self._treasury_fetched_at <= timedelta(hours=TREASURY_TTL_HOURS)
            ):
                return dict(self._treasury_cache)

        today = today_in_tz(US_MARKET_TZ)
        prev_month_date = today.replace(day=1) - timedelta(days=1)
        months_to_try = [today.strftime("%Y%m"), prev_month_date.strftime("%Y%m")]

        def _fetch_feed(feed_name: str, tag_map: list[tuple[str, str]]) -> tuple[str, dict[str, float]]:
            for ym in months_to_try:
                url = (
                    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
                    f"?data={feed_name}&field_tdr_date_value_month={ym}"
                )
                try:
                    raw = self._http_get_bytes(url, timeout=6)
                    as_of, rates = _parse_treasury_xml(raw, tag_map)
                    if rates:
                        return as_of, rates
                except Exception as exc:
                    logger.debug("Treasury XML fetch failed (%s %s): %s", feed_name, ym, exc)
            return "", {}

        nom_date, nominal = _fetch_feed("daily_treasury_yield_curve", _NOMINAL_TAG_MAP)
        real_date, tips_real = _fetch_feed("daily_treasury_real_yield_curve", _REAL_TAG_MAP)

        breakevens: dict[str, float] = {}
        for tenor in ("5Y", "7Y", "10Y", "20Y", "30Y"):
            if tenor in nominal and tenor in tips_real:
                breakevens[tenor] = round(nominal[tenor] - tips_real[tenor], 2)

        result: dict[str, Any] = {
            "available": bool(nominal or tips_real),
            "as_of_date": nom_date or real_date,
            "nominal_par_yields_pct": nominal,
            "tips_real_yields_pct": tips_real,
            "breakeven_inflation_pct": breakevens,
            "source": "U.S. Department of the Treasury (home.treasury.gov)",
        }
        with self._treasury_lock:
            if result["available"]:
                self._treasury_cache = result
                self._treasury_fetched_at = datetime.now(UTC)
            elif self._treasury_cache is not None:
                return dict(self._treasury_cache)
        return result

    def _fetch_tiingo_iex_batch(self, symbols: list[str]) -> dict[str, float]:
        if not self.tiingo_api_key or not symbols:
            return {}
        t_map = {_tiingo_symbol(s): s for s in symbols}
        query = urllib.parse.urlencode({"tickers": ",".join(t_map.keys())})
        url = f"https://api.tiingo.com/iex/?{query}"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Token {self.tiingo_api_key}",
            "User-Agent": "portfolio-planner/1.0",
        }
        out: dict[str, float] = {}
        try:
            rows = self._http_get_json(url, headers=headers, timeout=8)
            if isinstance(rows, list):
                for item in rows:
                    tkr = str(item.get("ticker") or "").upper()
                    orig = t_map.get(tkr)
                    if not orig:
                        continue
                    px = item.get("tngoLast") or item.get("last") or item.get("prevClose")
                    if px is not None and math.isfinite(float(px)) and float(px) > 0:
                        out[orig] = round(float(px), 4)
        except Exception as exc:
            logger.debug("Tiingo IEX batch quote skipped/failed: %s", exc)
        return out

    def _fetch_one_tiingo(
        self,
        symbol: str,
        existing: dict[str, Any],
        *,
        iex_price: float | None,
        include_analytics: bool,
    ) -> dict[str, Any] | None:
        if not self.tiingo_api_key:
            return None
        tsym = _tiingo_symbol(symbol)
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Token {self.tiingo_api_key}",
            "User-Agent": "portfolio-planner/1.0",
        }
        quote_price: float | None = iex_price if (iex_price and iex_price > 0) else existing.get("quote_price")
        name = str(existing.get("name") or "")
        annual_vol_pct = existing.get("annual_vol_pct")
        max_drawdown_pct = existing.get("max_drawdown_pct")
        returns: list[dict[str, Any]] = list(existing.get("returns") or [])

        need_meta = (
            not existing
            or not _is_fresh(existing.get("updated_at", ""), minutes=META_TTL_HOURS * 60)
            or (include_analytics and not existing.get("returns"))
        )

        # Fetch Tiingo metadata (name) if missing
        if need_meta and not name:
            try:
                meta = self._http_get_json(f"https://api.tiingo.com/tiingo/daily/{urllib.parse.quote(tsym)}", headers=headers, timeout=8)
                if isinstance(meta, dict) and meta.get("name"):
                    name = str(meta["name"]).strip()
            except Exception:
                pass

        # Fetch 3-year weekly adjusted closes (or recent 10d daily close if we only need an EOD quote for a mutual fund)
        if need_meta or quote_price is None:
            start = (today_in_tz(US_MARKET_TZ) - timedelta(days=1110 if need_meta else 14)).isoformat()
            params: dict[str, str] = {"startDate": start}
            if need_meta:
                params["resampleFreq"] = "weekly"
            url = f"https://api.tiingo.com/tiingo/daily/{urllib.parse.quote(tsym)}/prices?{urllib.parse.urlencode(params)}"
            try:
                rows = self._http_get_json(url, headers=headers, timeout=10)
                if isinstance(rows, list) and rows:
                    closes: list[tuple[str, float]] = []
                    for r in rows:
                        val = r.get("adjClose") if r.get("adjClose") is not None else r.get("close")
                        dt = str(r.get("date") or "")[:10]
                        if val is not None and math.isfinite(float(val)) and float(val) > 0 and dt:
                            closes.append((dt, float(val)))
                    if closes:
                        if quote_price is None:
                            # Use unadjusted latest close when available so market value matches broker share price!
                            raw_last = rows[-1].get("close")
                            if raw_last is not None and math.isfinite(float(raw_last)) and float(raw_last) > 0:
                                quote_price = round(float(raw_last), 4)
                            else:
                                quote_price = round(closes[-1][1], 4)
                        if need_meta and len(closes) >= 12:
                            px_arr = np.array([c[1] for c in closes], dtype=float)
                            ret_arr = (px_arr[1:] / px_arr[:-1]) - 1.0
                            if len(ret_arr) >= 8:
                                annual_vol_pct = round(float(np.std(ret_arr, ddof=1) * math.sqrt(52.0) * 100.0), 2)
                                cum = (1.0 + ret_arr).cumprod()
                                peak = np.maximum.accumulate(cum)
                                dd = (cum / peak) - 1.0
                                max_drawdown_pct = round(float(np.min(dd) * 100.0), 2)
                                returns = [
                                    {"d": closes[i + 1][0], "r": round(float(val), 6)}
                                    for i, val in enumerate(ret_arr)
                                    if math.isfinite(float(val))
                                ][-156:]
            except Exception as exc:
                logger.debug("Tiingo daily prices failed for %s: %s", symbol, exc)

        if quote_price is None and not returns:
            return None

        top_holdings = list(existing.get("top_holdings") or [])
        sector_weights = dict(existing.get("sector_weights") or {})
        if symbol in FALLBACK_ETF_PROFILES:
            fb = FALLBACK_ETF_PROFILES[symbol]
            if not top_holdings:
                top_holdings = list(fb["top_holdings"])
            if not sector_weights:
                sector_weights = dict(fb["sector_weights"])

        return {
            "symbol": symbol,
            "quote_price": quote_price,
            "currency": str(existing.get("currency") or "USD"),
            "quote_as_of": utc_now(),
            "name": name,
            "sector": str(existing.get("sector") or ""),
            "industry": str(existing.get("industry") or ""),
            "quote_type": str(existing.get("quote_type") or ""),
            "beta": existing.get("beta"),
            "expense_ratio_pct": existing.get("expense_ratio_pct"),
            "annual_vol_pct": annual_vol_pct,
            "max_drawdown_pct": max_drawdown_pct,
            "returns": returns,
            "top_holdings": top_holdings,
            "sector_weights": sector_weights,
            "updated_at": utc_now(),
        }

    def refresh_symbols(
        self,
        symbols: list[str],
        *,
        force: bool = False,
        include_analytics: bool = False,
    ) -> dict[str, dict[str, Any]]:
        """Fetch quotes & 3y return analytics (Tiingo primary when TIINGO_API_KEY is set, with yfinance fallback)."""
        clean = sorted({s.strip().upper() for s in symbols if _is_quotable_symbol(s)})
        if not clean:
            return {}

        cached = self.db.get_market_cache(clean)
        to_fetch: list[str] = []
        for sym in clean:
            rec = cached.get(sym)
            if force or not rec or not _is_fresh(rec.get("updated_at", ""), minutes=QUOTE_TTL_MINUTES):
                to_fetch.append(sym)
            elif include_analytics and not rec.get("returns"):
                to_fetch.append(sym)

        if not to_fetch:
            return cached

        # 1. Primary path: Tiingo official API (when configured)
        remaining_for_yf: list[str] = []
        if self.tiingo_api_key:
            iex_prices = self._fetch_tiingo_iex_batch(to_fetch)
            for sym in to_fetch:
                existing = cached.get(sym, {})
                rec = self._fetch_one_tiingo(
                    sym,
                    existing,
                    iex_price=iex_prices.get(sym),
                    include_analytics=include_analytics,
                )
                if rec:
                    self.db.upsert_market_cache(rec)
                    cached[sym] = rec
                    # Only enrich with yfinance if caller explicitly asked for analytics and sector/holdings metadata is missing
                    if include_analytics and not rec.get("sector") and not rec.get("sector_weights"):
                        remaining_for_yf.append(sym)
                else:
                    remaining_for_yf.append(sym)
        else:
            remaining_for_yf = to_fetch

        if not remaining_for_yf:
            return cached

        # 2. Fallback / ETF sector-holdings enrichment via yfinance
        try:
            import yfinance as yf
        except Exception as exc:
            logger.warning("yfinance unavailable: %s", exc)
            return cached

        for sym in remaining_for_yf:
            existing = cached.get(sym, {})
            try:
                rec = self._fetch_one(yf, sym, existing, include_analytics=include_analytics)
                if rec:
                    # Preserve fresh Tiingo quote/returns when yfinance is only enriching sector/holdings metadata
                    if self.tiingo_api_key and existing.get("quote_price"):
                        rec["quote_price"] = existing["quote_price"]
                        if existing.get("returns"):
                            rec["returns"] = existing["returns"]
                            rec["annual_vol_pct"] = existing.get("annual_vol_pct")
                            rec["max_drawdown_pct"] = existing.get("max_drawdown_pct")
                    self.db.upsert_market_cache(rec)
                    cached[sym] = rec
            except Exception as exc:
                logger.warning("Failed fetching market data for %s: %s", sym, exc)
                if sym in FALLBACK_ETF_PROFILES and sym not in cached:
                    fb = FALLBACK_ETF_PROFILES[sym]
                    cached[sym] = {
                        "symbol": sym,
                        "quote_price": None,
                        "sector_weights": fb["sector_weights"],
                        "top_holdings": fb["top_holdings"],
                        "returns": [],
                    }
        return cached

    def _fetch_one(
        self,
        yf: Any,
        symbol: str,
        existing: dict[str, Any],
        *,
        include_analytics: bool,
    ) -> dict[str, Any] | None:
        ticker = yf.Ticker(symbol)
        quote_price: float | None = existing.get("quote_price")
        currency = str(existing.get("currency") or "USD")
        quote_as_of = utc_now()

        # 1. Fast latest price
        try:
            fi = getattr(ticker, "fast_info", None)
            if fi is not None:
                lp = fi.get("lastPrice") if isinstance(fi, dict) else getattr(fi, "last_price", None)
                if lp is not None and math.isfinite(float(lp)) and float(lp) > 0:
                    quote_price = round(float(lp), 4)
                curr = fi.get("currency") if isinstance(fi, dict) else getattr(fi, "currency", None)
                if curr:
                    currency = str(curr)
        except Exception:
            pass

        # Fallback recent close via 5d history if fast_info didn't return a price
        if quote_price is None:
            try:
                h5 = ticker.history(period="5d", auto_adjust=True)
                if h5 is not None and not h5.empty and "Close" in h5:
                    last_close = float(h5["Close"].dropna().iloc[-1])
                    if math.isfinite(last_close) and last_close > 0:
                        quote_price = round(last_close, 4)
            except Exception:
                pass

        # 2. Metadata & analytics (refresh every 24h or when explicitly requested & missing)
        need_meta = (
            not existing
            or not _is_fresh(existing.get("updated_at", ""), minutes=META_TTL_HOURS * 60)
            or (include_analytics and not existing.get("returns"))
        )

        name = str(existing.get("name") or "")
        sector = str(existing.get("sector") or "")
        industry = str(existing.get("industry") or "")
        quote_type = str(existing.get("quote_type") or "")
        beta = existing.get("beta")
        expense_ratio_pct = existing.get("expense_ratio_pct")
        annual_vol_pct = existing.get("annual_vol_pct")
        max_drawdown_pct = existing.get("max_drawdown_pct")
        returns: list[dict[str, Any]] = list(existing.get("returns") or [])
        top_holdings: list[dict[str, Any]] = list(existing.get("top_holdings") or [])
        sector_weights: dict[str, float] = dict(existing.get("sector_weights") or {})

        if need_meta:
            try:
                info = ticker.info or {}
                if isinstance(info, dict):
                    name = str(info.get("shortName") or info.get("longName") or name)
                    sector = str(info.get("sector") or sector)
                    industry = str(info.get("industry") or industry)
                    quote_type = str(info.get("quoteType") or quote_type)
                    raw_beta = info.get("beta") or info.get("beta3Year")
                    if raw_beta is not None and math.isfinite(float(raw_beta)):
                        beta = round(float(raw_beta), 3)
                    raw_er = info.get("netExpenseRatio") or info.get("annualReportExpenseRatio")
                    if raw_er is not None and math.isfinite(float(raw_er)):
                        er_val = float(raw_er)
                        # Yahoo sometimes reports 0.03 as 0.03% (netExpenseRatio) or 0.0003 (annualReportExpenseRatio)
                        expense_ratio_pct = round(er_val * 100.0 if er_val < 0.05 else er_val, 4)
                    if quote_price is None:
                        rp = info.get("regularMarketPrice") or info.get("previousClose") or info.get("navPrice")
                        if rp is not None and math.isfinite(float(rp)) and float(rp) > 0:
                            quote_price = round(float(rp), 4)
            except Exception:
                pass

            # Weekly 3y returns for deterministic volatility, max drawdown, and correlation math
            try:
                hist = ticker.history(period="3y", interval="1wk", auto_adjust=True)
                if hist is not None and not hist.empty and "Close" in hist:
                    closes = hist["Close"].dropna()
                    if len(closes) >= 12:
                        if quote_price is None:
                            last_c = float(closes.iloc[-1])
                            if math.isfinite(last_c) and last_c > 0:
                                quote_price = round(last_c, 4)
                        rets = closes.pct_change().dropna()
                        arr = rets.to_numpy(dtype=float)
                        if len(arr) >= 8:
                            annual_vol_pct = round(float(np.std(arr, ddof=1) * math.sqrt(52.0) * 100.0), 2)
                            cum = (1.0 + arr).cumprod()
                            peak = np.maximum.accumulate(cum)
                            dd = (cum / peak) - 1.0
                            max_drawdown_pct = round(float(np.min(dd) * 100.0), 2)
                            returns = [
                                {"d": idx.strftime("%Y-%m-%d"), "r": round(float(val), 6)}
                                for idx, val in rets.items()
                                if math.isfinite(float(val))
                            ][-156:]
            except Exception:
                pass

            # ETF top holdings & sector weights for indirect overlap analysis
            if quote_type.upper() in {"ETF", "MUTUALFUND", ""} or symbol in FALLBACK_ETF_PROFILES:
                try:
                    fd = getattr(ticker, "funds_data", None)
                    if fd is not None:
                        th = getattr(fd, "top_holdings", None)
                        if th is not None and not th.empty:
                            extracted_th: list[dict[str, Any]] = []
                            for idx_sym, row in th.head(15).iterrows():
                                wt = row.get("Holding Percent")
                                if wt is None:
                                    continue
                                wt_f = float(wt)
                                wt_pct = round(wt_f * 100.0 if wt_f <= 1.0 else wt_f, 3)
                                extracted_th.append(
                                    {
                                        "symbol": str(idx_sym).strip().upper(),
                                        "name": str(row.get("Name") or idx_sym),
                                        "weight_pct": wt_pct,
                                    }
                                )
                            if extracted_th:
                                top_holdings = extracted_th
                        sw = getattr(fd, "sector_weightings", None)
                        if isinstance(sw, dict) and sw:
                            clean_sw = {}
                            for k, v in sw.items():
                                vf = float(v)
                                if math.isfinite(vf) and vf > 0:
                                    label = str(k).replace("_", " ").title()
                                    clean_sw[label] = round(vf * 100.0 if vf <= 1.0 else vf, 2)
                            if clean_sw:
                                sector_weights = clean_sw
                except Exception:
                    pass

        # Enrich with curated fallback if Yahoo didn't populate ETF top holdings / sectors
        if symbol in FALLBACK_ETF_PROFILES:
            fb = FALLBACK_ETF_PROFILES[symbol]
            if not top_holdings:
                top_holdings = list(fb["top_holdings"])
            if not sector_weights:
                sector_weights = dict(fb["sector_weights"])

        if quote_price is None and not name and not returns and not top_holdings:
            return None

        return {
            "symbol": symbol,
            "quote_price": quote_price,
            "currency": currency,
            "quote_as_of": quote_as_of,
            "name": name,
            "sector": sector,
            "industry": industry,
            "quote_type": quote_type,
            "beta": beta,
            "expense_ratio_pct": expense_ratio_pct,
            "annual_vol_pct": annual_vol_pct,
            "max_drawdown_pct": max_drawdown_pct,
            "returns": returns,
            "top_holdings": top_holdings,
            "sector_weights": sector_weights,
            "updated_at": utc_now(),
        }
