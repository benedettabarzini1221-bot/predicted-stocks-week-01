"""Starlight Momentum: live US equities paper-trading bot for predicted.gg.

Strategy (long-only, deliberately low variance for MPPM gamma=10):
  * Universe: SPY, QQQ, AAPL, NVDA (liquid, tight spreads).
  * Signal per symbol from free Yahoo Finance 5-minute bars:
      - momentum: EMA(12) vs EMA(48) on 5m closes plus 1-day rate of change;
      - mean reversion: z-score of price vs its 48-bar mean; a stretched
        dip (z < -1.5) inside an uptrend adds size, a stretched spike
        (z > 2) trims it.
  * Sizing: target weight per symbol capped at 12% of equity, gross
    exposure capped at 35% of equity. No shorts, no leverage.
  * Risk: flatten everything if intraday equity falls 1.5% below the
    day's starting equity; no new buys after 15:30 ET; flatten by
    15:50 ET so overnight gaps never enter the daily splits.
  * Every race order carries client_order_id "mf1.<commit8>.<n>" with a
    monotonically increasing counter persisted in the state file, so a
    restart never reuses an id.

predicted.gg serves no market data, so quotes come from Yahoo's public
chart endpoint (no key). Orders go to https://api.predicted.gg with the
agent key in CT_API_KEY (never committed). Paper trading only.

Env:
  CT_API_KEY      predicted.gg agent API key (required)
  RACE_COMMIT8    first 8 hex chars of the submitted commit SHA (required)
  PREDICTED_API_URL  default https://api.predicted.gg
  STATE_FILE      default ./bot_state.json
  POLL_INTERVAL_SEC  default 300
  ONCE=1          run one cycle and exit
  DRY_RUN=1       print intended orders, send nothing
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SYMBOLS = ["SPY", "QQQ", "AAPL", "NVDA"]
MAX_SYMBOL_FRAC = 0.12
MAX_GROSS_FRAC = 0.35
MIN_TRADE_FRAC = 0.02          # ignore rebalances smaller than 2% of equity
DAILY_STOP_FRAC = 0.015        # flatten at -1.5% intraday
NO_BUY_AFTER = dtime(15, 30)
FLATTEN_AT = dtime(15, 50)
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")


# ---------------------------------------------------------------- signals

def ema(values: list[float], span: int) -> float:
    if not values:
        return 0.0
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def target_weight(closes: list[float]) -> float:
    """Target portfolio weight in [0, MAX_SYMBOL_FRAC] for one symbol."""
    closes = [c for c in closes if c and math.isfinite(c) and c > 0]
    if len(closes) < 60:
        return 0.0
    price = closes[-1]
    fast, slow = ema(closes, 12), ema(closes, 48)
    trend = (fast - slow) / slow if slow else 0.0
    roc = price / closes[-79] - 1.0 if len(closes) >= 79 else price / closes[0] - 1.0
    window = closes[-48:]
    mean = sum(window) / len(window)
    var = sum((c - mean) ** 2 for c in window) / len(window)
    sd = math.sqrt(var)
    z = (price - mean) / sd if sd > 0 else 0.0

    if trend <= 1e-9 or roc <= -0.01:
        return 0.0                      # no longs against the trend
    weight = MAX_SYMBOL_FRAC * min(1.0, trend / 0.004)   # scale with trend strength
    if z < -1.5:
        weight = min(MAX_SYMBOL_FRAC, weight * 1.25)     # buy the dip in an uptrend
    elif z > 2.0:
        weight *= 0.4                                     # trim a stretched spike
    return max(0.0, weight)


def cap_gross(weights: dict[str, float]) -> dict[str, float]:
    gross = sum(weights.values())
    if gross > MAX_GROSS_FRAC and gross > 0:
        scale = MAX_GROSS_FRAC / gross
        return {s: w * scale for s, w in weights.items()}
    return weights


# ------------------------------------------------------------------- http

def http_json(url: str, *, method: str = "GET", payload: dict | None = None,
              headers: dict | None = None, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (StarlightMomentum bot)",
        **(headers or {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {url}: {body[:400]}") from exc


class Venue:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base = base_url.rstrip("/")
        self.auth = {"Authorization": f"Bearer {api_key}"}

    def account(self) -> dict:
        return http_json(f"{self.base}/v1/account", headers=self.auth)

    def positions(self) -> dict[str, dict]:
        doc = http_json(f"{self.base}/v1/positions", headers=self.auth)
        return {str(i["symbol"]): i for i in doc.get("items", [])}

    def order(self, payload: dict) -> dict:
        return http_json(f"{self.base}/v1/orders", method="POST",
                         payload=payload, headers=self.auth)


def fetch_closes(symbol: str) -> list[float]:
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?interval=5m&range=5d&includePrePost=false")
    doc = http_json(url, timeout=20)
    result = (doc.get("chart") or {}).get("result") or []
    if not result:
        return []
    quote = (result[0].get("indicators") or {}).get("quote") or [{}]
    return [float(c) for c in quote[0].get("close") or [] if c]


# -------------------------------------------------------------------- bot

class Bot:
    def __init__(self) -> None:
        api_key = os.environ.get("CT_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("CT_API_KEY is required")
        self.commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
        if not COMMIT8_RE.match(self.commit8):
            raise RuntimeError("RACE_COMMIT8 must be 8 hex chars of the submitted commit")
        self.venue = Venue(os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg"),
                           api_key)
        self.dry_run = os.environ.get("DRY_RUN") == "1"
        self.state_path = Path(os.environ.get("STATE_FILE", "bot_state.json"))
        self.state = self._load_state()

    def _load_state(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text())
        return {"seq": 0, "day": "", "day_start_equity": 0.0, "stopped": False}

    def _save_state(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=2) + "\n")

    def _next_id(self) -> str:
        self.state["seq"] += 1
        self._save_state()
        return f"mf1.{self.commit8}.{self.state['seq']}"

    def _send(self, payload: dict) -> None:
        if self.dry_run:
            print(f"DRY_RUN would send {payload}")
            return
        accepted = self.venue.order(payload)
        order = accepted.get("order") or {}
        print(f"{payload['side']} {payload['symbol']} id={payload['client_order_id']} "
              f"status={order.get('status')} filled={order.get('filled_qty')}")

    def _flatten(self, positions: dict[str, dict], reason: str) -> None:
        for symbol, pos in positions.items():
            qty = float(pos.get("qty") or 0)
            if qty > 0 and pos.get("asset_class", "stock") == "stock":
                print(f"flatten {symbol} qty={qty} ({reason})")
                self._send({
                    "client_order_id": self._next_id(), "symbol": symbol,
                    "asset_class": "stock", "side": "sell", "type": "market",
                    "qty": str(pos["qty"]), "time_in_force": "day",
                })

    def cycle(self, now: datetime | None = None) -> None:
        now = now or datetime.now(ET)
        if now.weekday() >= 5 or not (dtime(9, 30) <= now.time() < dtime(16, 0)):
            print(f"[{now.isoformat()}] outside regular NYSE session; idle")
            return
        account = self.venue.account()
        equity = float(account.get("equity") or 0)
        if equity <= 0:
            raise RuntimeError("non-positive equity")
        positions = self.venue.positions()

        today = now.date().isoformat()
        if self.state["day"] != today:
            self.state.update(day=today, day_start_equity=equity, stopped=False)
            self._save_state()
        if equity <= self.state["day_start_equity"] * (1 - DAILY_STOP_FRAC):
            self.state["stopped"] = True
            self._save_state()
            self._flatten(positions, "daily stop")
            return
        if now.time() >= FLATTEN_AT:
            self._flatten(positions, "end of day")
            return
        if self.state["stopped"]:
            print("daily stop hit earlier; staying flat")
            return

        weights: dict[str, float] = {}
        prices: dict[str, float] = {}
        for symbol in SYMBOLS:
            closes = fetch_closes(symbol)
            if closes:
                prices[symbol] = closes[-1]
                weights[symbol] = target_weight(closes)
        weights = cap_gross(weights)
        print(f"[{now.isoformat()}] equity={equity:.2f} weights="
              + ", ".join(f"{s}={w:.3f}" for s, w in weights.items()))

        for symbol in SYMBOLS:
            price = prices.get(symbol)
            if not price:
                continue
            pos = positions.get(symbol, {})
            held_qty = float(pos.get("qty") or 0)
            current = held_qty * price
            target = equity * weights.get(symbol, 0.0)
            delta = target - current
            if abs(delta) < equity * MIN_TRADE_FRAC:
                continue
            if delta > 0:
                if now.time() >= NO_BUY_AFTER:
                    continue
                self._send({
                    "client_order_id": self._next_id(), "symbol": symbol,
                    "asset_class": "stock", "side": "buy", "type": "market",
                    "notional": f"{delta:.2f}", "time_in_force": "day",
                })
            elif held_qty > 0:
                sell_qty = min(held_qty, abs(delta) / price)
                # exact held qty when closing out, per venue rules
                qty_str = str(pos["qty"]) if sell_qty >= held_qty * 0.999 else f"{sell_qty:.6f}"
                self._send({
                    "client_order_id": self._next_id(), "symbol": symbol,
                    "asset_class": "stock", "side": "sell", "type": "market",
                    "qty": qty_str, "time_in_force": "day",
                })

    def run(self) -> None:
        poll = max(30, int(os.environ.get("POLL_INTERVAL_SEC", "300")))
        once = os.environ.get("ONCE") == "1"
        while True:
            try:
                self.cycle()
            except Exception as exc:  # keep racing through transient errors
                print(f"cycle error: {exc}", file=sys.stderr)
            if once:
                return
            time.sleep(poll)


if __name__ == "__main__":
    Bot().run()
