import os
import unittest

from adapters.angel_broker import AngelBrokerError, AngelOneBroker, generate_totp
from adapters.angel_scrip import AngelScripMaster, ScripMasterError, to_angel_symbol


class TestAngelOneBroker(unittest.TestCase):
    def test_totp_rfc6238_vector(self):
        # Standard RFC 6238 SHA1 test vector (secret "12345678901234567890" -> base32 GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ)
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual(generate_totp(secret, for_time=59, digits=8), "94287082")

    def test_hard_live_lock_and_confirmation_required(self):
        def fake_post(url, payload, headers):
            if "loginByPassword" in url:
                return {"status": True, "data": {"jwtToken": "fake-jwt"}}
            return {"status": True, "data": {"orderid": "AO-1001"}}

        broker = AngelOneBroker("key", "client", "pass", "JBSWY3DPEHPK3PXP", http_post=fake_post)
        broker.login()

        os.environ.pop("ENABLE_LIVE_TRADING", None)
        with self.assertRaises(AngelBrokerError):
            broker.place_order("RELIANCE-EQ", "2885", "BUY", 5, 1272.0, 1262.0, 1292.0, "cid-1", confirmed=True)

        os.environ["ENABLE_LIVE_TRADING"] = "true"
        try:
            with self.assertRaises(AngelBrokerError):
                broker.place_order("RELIANCE-EQ", "2885", "BUY", 5, 1272.0, 1262.0, 1292.0, "cid-1", confirmed=False)

            o1 = broker.place_order("RELIANCE-EQ", "2885", "BUY", 5, 1272.0, 1262.0, 1292.0, "cid-1", confirmed=True)
            self.assertEqual(o1["broker_order_id"], "AO-1001")
            self.assertFalse(o1["duplicate"])

            o2 = broker.place_order("RELIANCE-EQ", "2885", "BUY", 5, 1272.0, 1262.0, 1292.0, "cid-1", confirmed=True)
            self.assertTrue(o2["duplicate"])
        finally:
            os.environ.pop("ENABLE_LIVE_TRADING", None)

    def test_reconcile_with_mocked_positions(self):
        broker = AngelOneBroker(
            "key", "client", "pass", "JBSWY3DPEHPK3PXP",
            http_post=lambda u, p, h: {"status": True, "data": {"jwtToken": "jwt"}},
            http_get=lambda u, h: {"status": True, "data": [{"tradingsymbol": "LT-EQ", "netqty": "5"}]},
        )
        broker.login()
        self.assertTrue(broker.reconcile({"LT-EQ": 5})[0])
        ok, diffs = broker.reconcile({"LT-EQ": 0})
        self.assertFalse(ok)
        self.assertEqual(len(diffs), 1)

    def test_scrip_master_and_candle_data(self):
        sm = AngelScripMaster(cache_path="cache/_tmp_scrip.json")
        sm.load_rows([
            {"exch_seg": "NSE", "symbol": "RELIANCE-EQ", "token": "2885", "tick_size": "5", "lotsize": "1"},
            {"exch_seg": "BSE", "symbol": "TCS", "token": "532540", "tick_size": "0.05", "lotsize": "1"},
        ])
        self.assertEqual(to_angel_symbol("RELIANCE.NS"), ("RELIANCE-EQ", "NSE"))
        hit = sm.lookup("RELIANCE.NS")
        self.assertEqual(hit["token"], "2885")
        self.assertEqual(hit["tick_size"], 0.05)
        self.assertEqual(sm.lookup("TCS.BO")["token"], "532540")
        with self.assertRaises(ScripMasterError):
            sm.lookup("UNKNOWN.NS")

        broker = AngelOneBroker(
            "key", "client", "pass", "JBSWY3DPEHPK3PXP",
            http_post=lambda u, p, h: (
                {"status": True, "data": {"jwtToken": "jwt"}}
                if "loginByPassword" in u
                else {"status": True, "data": [["2026-12-16T09:15:00+05:30", 1260.0, 1265.0, 1258.0, 1262.0, 100000]]}
            ),
        )
        broker.login()
        bars = broker.get_candle_data("2885", "2026-12-16 09:15", "2026-12-16 09:30")
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["c"], 1262.0)
        self.assertEqual(bars[0]["t"], 1797392700)


if __name__ == "__main__":
    unittest.main()
