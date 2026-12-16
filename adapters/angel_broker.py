"""Angel One SmartAPI broker adapter with hard ENABLE_LIVE_TRADING lock, TOTP, and reconciliation."""

import base64
import hashlib
import hmac
import json
import os
import struct
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple


class AngelBrokerError(Exception):
    """Raised on Angel One SmartAPI auth, lock, or order errors."""


def generate_totp(secret_b32: str, for_time: Optional[int] = None, step: int = 30, digits: int = 6) -> str:
    """RFC 6238 TOTP using Python stdlib only."""
    cleaned = secret_b32.strip().replace(" ", "").upper()
    pad = (-len(cleaned)) % 8
    key = base64.b32decode(cleaned + ("=" * pad))
    counter = int((time.time() if for_time is None else for_time) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10**digits)).zfill(digits)


class AngelOneBroker:
    """Angel One SmartAPI adapter enforcing ENABLE_LIVE_TRADING=true + explicit confirmation."""

    BASE_URL = "https://apiconnect.angelone.in"

    def __init__(
        self,
        api_key: str,
        client_code: str,
        password: str,
        totp_secret: str,
        audit: Optional[Any] = None,
        http_post: Optional[Callable[[str, Dict[str, Any], Dict[str, str]], Dict[str, Any]]] = None,
        http_get: Optional[Callable[[str, Dict[str, str]], Dict[str, Any]]] = None,
    ):
        self.api_key = api_key
        self.client_code = client_code
        self.password = password
        self.totp_secret = totp_secret
        self.audit = audit
        self._http_post = http_post or self._default_post
        self._http_get = http_get or self._default_get
        self.jwt_token: Optional[str] = None
        self._submitted_ids: Dict[str, Dict[str, Any]] = {}

    def _headers(self) -> Dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": "127.0.0.1",
            "X-ClientPublicIP": "127.0.0.1",
            "X-MACAddress": "00:00:00:00:00:00",
            "X-PrivateKey": self.api_key,
        }
        if self.jwt_token:
            hdrs["Authorization"] = f"Bearer {self.jwt_token}"
        return hdrs

    def _default_post(self, url: str, payload: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _default_get(self, url: str, headers: Dict[str, str]) -> Dict[str, Any]:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def login(self) -> str:
        """Authenticate with Angel One SmartAPI using TOTP and store JWT token."""
        url = f"{self.BASE_URL}/rest/auth/angelbroking/user/v1/loginByPassword"
        payload = {
            "clientcode": self.client_code,
            "password": self.password,
            "totp": generate_totp(self.totp_secret),
        }
        res = self._http_post(url, payload, self._headers())
        if not res.get("status"):
            raise AngelBrokerError(f"Angel One login failed: {res.get('message', res)}")
        token = (res.get("data") or {}).get("jwtToken")
        if not token:
            raise AngelBrokerError("Angel One login response missing jwtToken")
        self.jwt_token = token
        if self.audit:
            self.audit.log("ANGEL_LOGIN", {"client_code": self.client_code, "status": "ok"})
        return token

    def get_positions(self) -> Dict[str, int]:
        """Fetch live net positions from Angel One as {symbol: netqty}."""
        if not self.jwt_token:
            raise AngelBrokerError("Not logged in: call login() before get_positions()")
        url = f"{self.BASE_URL}/rest/secure/angelbroking/order/v1/getPosition"
        res = self._http_get(url, self._headers())
        if not res.get("status"):
            raise AngelBrokerError(f"getPosition failed: {res.get('message', res)}")
        out: Dict[str, int] = {}
        for row in res.get("data") or []:
            sym = str(row.get("tradingsymbol") or "").strip().upper()
            netqty = int(float(row.get("netqty") or 0))
            if sym and netqty != 0:
                out[sym] = netqty
        return out

    def reconcile(self, local_positions: Dict[str, int]) -> Tuple[bool, List[str]]:
        """Compare local tracked positions against Angel One broker truth."""
        broker_pos = self.get_positions()
        diffs: List[str] = []
        for sym, lqty in local_positions.items():
            bqty = broker_pos.get(sym, 0)
            if bqty != lqty:
                diffs.append(f"{sym}: local={lqty}, broker={bqty}")
        for sym, bqty in broker_pos.items():
            if sym not in local_positions and bqty != 0:
                diffs.append(f"{sym}: local=0, broker={bqty}")
        return len(diffs) == 0, diffs

    def place_order(
        self,
        symbol: str,
        symbol_token: str,
        side: str,
        qty: int,
        price: float,
        stop_loss: float,
        target: float,
        client_order_id: str,
        exchange: str = "NSE",
        product_type: str = "INTRADAY",
        confirmed: bool = False,
    ) -> Dict[str, Any]:
        """Place an idempotent live order ONLY if ENABLE_LIVE_TRADING=true and confirmed=True."""
        if os.environ.get("ENABLE_LIVE_TRADING") != "true":
            raise AngelBrokerError("Live trading is locked (ENABLE_LIVE_TRADING != 'true')")
        if confirmed is not True:
            raise AngelBrokerError("Live order requires explicit human confirmation (confirmed=True)")
        if client_order_id in self._submitted_ids:
            existing = dict(self._submitted_ids[client_order_id])
            existing["duplicate"] = True
            return existing
        if not self.jwt_token:
            raise AngelBrokerError("Not logged in: call login() before place_order()")

        url = f"{self.BASE_URL}/rest/secure/angelbroking/order/v1/placeOrder"
        payload = {
            "variety": "ROBO",
            "tradingsymbol": symbol,
            "symboltoken": str(symbol_token),
            "transactiontype": side.upper(),
            "exchange": exchange.upper(),
            "ordertype": "LIMIT",
            "producttype": product_type.upper(),
            "duration": "DAY",
            "price": f"{price:.2f}",
            "squareoff": f"{abs(target - price):.2f}",
            "stoploss": f"{abs(price - stop_loss):.2f}",
            "quantity": str(int(qty)),
            "ordertag": client_order_id[:20],
        }
        res = self._http_post(url, payload, self._headers())
        if not res.get("status"):
            raise AngelBrokerError(f"Angel One order rejected: {res.get('message', res)}")
        rec = {
            "client_order_id": client_order_id,
            "broker_order_id": (res.get("data") or {}).get("orderid"),
            "symbol": symbol,
            "qty": qty,
            "price": price,
            "duplicate": False,
        }
        self._submitted_ids[client_order_id] = rec
        if self.audit:
            self.audit.log("ANGEL_ORDER", rec)
        return dict(rec)

    def get_candle_data(
        self,
        symbol_token: str,
        from_date_ist: str,
        to_date_ist: str,
        interval: str = "FIVE_MINUTE",
        exchange: str = "NSE",
    ) -> List[Dict[str, Any]]:
        """Fetch historical/intraday OHLCV candles from Angel One and normalize to UTC bar dicts."""
        if not self.jwt_token:
            raise AngelBrokerError("Not logged in: call login() before get_candle_data()")
        url = f"{self.BASE_URL}/rest/secure/angelbroking/historical/v1/getCandleData"
        payload = {
            "exchange": exchange.upper(),
            "symboltoken": str(symbol_token),
            "interval": interval,
            "fromdate": from_date_ist,
            "todate": to_date_ist,
        }
        res = self._http_post(url, payload, self._headers())
        if not res.get("status"):
            raise AngelBrokerError(f"getCandleData failed: {res.get('message', res)}")
        bars: List[Dict[str, Any]] = []
        ist_tz = timezone(timedelta(hours=5, minutes=30))
        for row in res.get("data") or []:
            ts_str, o, h, l, c, v = row[0], row[1], row[2], row[3], row[4], row[5]
            dt = datetime.fromisoformat(str(ts_str))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ist_tz)
            bars.append({
                "t": int(dt.astimezone(timezone.utc).timestamp()),
                "o": float(o),
                "h": float(h),
                "l": float(l),
                "c": float(c),
                "v": int(v),
            })
        return bars
