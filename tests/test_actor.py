from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import engine, main as actor_main


class TestDefiStableYieldMcp(unittest.TestCase):
    def test_scan_stablecoin_yields_tiering(self) -> None:
        fake = {"data": [
            {"pool": "p1", "project": "aave-v3", "chain": "Ethereum", "symbol": "USDC", "stablecoin": True, "tvlUsd": 90e6, "apy": 4.5, "apyBase": 4.5, "apyReward": 0.0},
            {"pool": "p2", "project": "sky-lending", "chain": "Ethereum", "symbol": "STUSDS", "stablecoin": True, "tvlUsd": 50e6, "apy": 9.0, "apyBase": 9.0, "apyReward": 0.0},
            {"pool": "p3", "project": "small-farm", "chain": "Arbitrum", "symbol": "USDT", "stablecoin": True, "tvlUsd": 10e6, "apy": 18.0, "apyBase": 3.0, "apyReward": 15.0},
            {"pool": "p4", "project": "aave-v3", "chain": "Base", "symbol": "USDC", "stablecoin": True, "tvlUsd": 100e3, "apy": 5.0, "apyBase": 5.0, "apyReward": 0.0},
        ]}
        with patch.object(engine, "_http_json", return_value=fake):
            res = engine.scan_stablecoin_yields(min_tvl_usd=5e6)
        self.assertEqual(res["counts"]["tier1_bluechip"], 1)
        self.assertEqual(res["counts"]["tier2_credit_curated"], 1)
        self.assertEqual(res["counts"]["tier3_incentive_other"], 1)
        self.assertAlmostEqual(res["tier3_incentive_other"][0]["base_share_pct"], 16.7, places=1)

    def test_scan_pendle_fixed_yields_paginated_and_fallback(self) -> None:
        def _fake(url: str, **kwargs):
            if "/1/markets?" in url:
                return {"results": [
                    {"name": "PT-sUSDe", "expiry": "2028-01-01T00:00:00Z", "impliedApy": 0.12, "underlyingApy": 0.08, "liquidity": {"usd": 5_000_000}, "address": "0x1"},
                ]}
            if "/42161/markets?" in url:
                raise RuntimeError("404")
            if "/42161/markets/active" in url:
                return {"markets": [
                    {"name": "PT-USDC", "expiry": "2028-01-01T00:00:00Z", "details": {"impliedApy": 0.09, "underlyingApy": 0.05, "liquidity": 2_000_000}, "address": "0x2"},
                ]}
            return {"results": [], "markets": []}

        with patch.object(engine, "_http_json", side_effect=_fake):
            res = engine.scan_pendle_fixed_yields(min_liquidity_usd=500_000, stablecoins_only=True, min_days_left=5)
        self.assertEqual(res["chain_sources"]["Ethereum"], "v2_paginated")
        self.assertEqual(res["chain_sources"]["Arbitrum"], "v1_active_fallback")
        self.assertEqual(res["matched_count"], 2)
        self.assertAlmostEqual(res["markets"][0]["fixed_vs_floating_spread_pct"], 4.0, places=2)

    def test_compare_yield_risk_adjusted_with_hlp_and_fallback(self) -> None:
        fake_hlp = {"apr": 0.16, "portfolio": [["day", {"accountValueHistory": [[0, "100000000"]]}]]}
        with patch.object(engine, "_http_json", return_value=fake_hlp):
            res = engine.compare_yield_risk_adjusted(capital_usd=10000, horizon_days=90, risk_profile="balanced")
        self.assertEqual(res["hlp_live"]["source"], "live")
        self.assertEqual(res["hlp_live"]["apr_pct"], 16.0)
        self.assertGreater(res["summary"]["net_yield_usd"], 100.0)

        with patch.object(engine, "_http_json", side_effect=RuntimeError("timeout")):
            res2 = engine.compare_yield_risk_adjusted(capital_usd=10000, horizon_days=90, risk_profile="conservative")
        self.assertEqual(res2["hlp_live"]["source"], "fallback")
        self.assertEqual(len(res2["allocations"]), 2)

    def test_mcp_http_server_and_proxy_guard(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), actor_main.make_handler())
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).read().decode())
            self.assertTrue(health["ok"])
            self.assertEqual(len(health["tools"]), 3)
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            tools = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
            self.assertEqual(len(tools["result"]["tools"]), 3)
        finally:
            srv.shutdown()
            srv.server_close()
        with self.assertRaises(ValueError):
            engine._resolve_proxy("http://127.0.0.1:7907")


class TestDirectoryHandshake(unittest.TestCase):
    def test_public_metadata_without_charging(self):
        with patch.object(actor_main, "_charge_ppe_event") as charge:
            for requested, expected in (("2024-11-05", "2024-11-05"),
                                        ("2025-03-26", "2025-03-26"),
                                        ("2025-06-18", "2025-06-18"),
                                        ("2025-11-25", "2025-11-25"),
                                        ("unknown", "2025-11-25")):
                reply = actor_main.handle_jsonrpc({
                    "jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": requested},
                })
                self.assertEqual(reply["result"]["protocolVersion"], expected)
                self.assertEqual(reply["id"], 0)
            self.assertEqual(actor_main.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 1, "method": "ping"}
            )["result"], {})
            charge.assert_not_called()

    def test_http_notification_and_get(self):
        from http.client import HTTPConnection

        with ThreadingHTTPServer(("127.0.0.1", 0), actor_main.make_handler()) as server:
            worker = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
            worker.start()
            try:
                conn = HTTPConnection(*server.server_address, timeout=3)
                self.addCleanup(conn.close)
                conn.request("POST", "/mcp", json.dumps({
                    "jsonrpc": "2.0", "method": "notifications/initialized"
                }), {"Content-Type": "application/json"})
                result = conn.getresponse()
                self.assertEqual((result.status, result.read()), (202, b""))
                conn.request("GET", "/mcp", headers={"Accept": "text/event-stream"})
                result = conn.getresponse()
                self.assertEqual(result.status, 405)
                self.assertEqual(result.getheader("Allow"), "POST")
                result.read()
            finally:
                server.shutdown()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
