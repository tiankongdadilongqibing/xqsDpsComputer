#!/usr/bin/env python3
"""
Unit & latency P95 benchmark tests for advisor_server.py (WP-3 Task 3.1).
Verifies:
  1. Direct compute_advice returns Top-2 recommendations + hint_line.
  2. 30-request local loopback HTTP /advise benchmark achieves P95 < 400ms.
Strictly ASCII stdout for Windows GBK console safety.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from advisor_server import compute_advice, start_server


SAMPLE_SNAPSHOT = {
    "type": "tick_snapshot",
    "battle_ref": "B-adv-0001",
    "ct": 12,
    "max_ct": 180,
    "wave": 1,
    "phase": "CommandSelect",
    "ally_ex": 260,
    "enemy_ex": 40,
    "rush": 15,
    "player_team": {"hp": 50000, "max_hp": 50000, "ex": 260, "max_ex": 400, "rush": 15},
    "enemy_team": {"hp": 800000, "max_hp": 1000000, "ex": 40, "stun": 4, "max_stun": 8},
    "units": [
        {"slot": 0, "is_player": True, "unit_id": 1001, "name": "Venus", "attr": 4, "role": 2, "base_atk": 6000, "crit": 60, "min_wt": 10, "max_wt": 12, "charge_wt": 10, "weight": 30, "base_ex_rate": 120, "ct_pos": 0},
        {"slot": 1, "is_player": True, "unit_id": 1002, "name": "Carry", "attr": 4, "role": 1, "base_atk": 12000, "crit": 80, "min_wt": 12, "max_wt": 14, "charge_wt": 9, "weight": 30, "base_ex_rate": 100, "ct_pos": 0},
        {"slot": 2, "is_player": True, "unit_id": 1003, "name": "Support", "attr": 4, "role": 2, "base_atk": 5000, "crit": 40, "min_wt": 11, "max_wt": 13, "charge_wt": 10, "weight": 30, "base_ex_rate": 150, "ct_pos": 3},
        {"slot": 3, "is_player": True, "unit_id": 1004, "name": "Tank", "attr": 4, "role": 4, "base_atk": 4000, "crit": 20, "min_wt": 13, "max_wt": 16, "charge_wt": 7, "weight": 80, "base_ex_rate": 80, "ct_pos": 7},
        {"slot": 4, "is_player": True, "unit_id": 1005, "name": "Speed", "attr": 4, "role": 3, "base_atk": 5500, "crit": 50, "min_wt": 9, "max_wt": 11, "charge_wt": 12, "weight": 30, "base_ex_rate": 130, "ct_pos": 5},
        {"slot": 0, "is_player": False, "unit_id": 9001, "name": "DarkBoss", "attr": 5, "role": 1, "base_atk": 3500, "min_wt": 15, "max_wt": 18, "weight": 50, "ct_pos": 11, "boss": True},
    ],
}


class AdvisorServerTests(unittest.TestCase):
    def test_compute_advice_30_runs_p95_under_400ms(self) -> None:
        latencies: list[float] = []
        for _ in range(30):
            t0 = time.perf_counter()
            resp = compute_advice(SAMPLE_SNAPSHOT, beam_width=64, horizon_ct=18, time_budget_ms=220.0)
            latencies.append((time.perf_counter() - t0) * 1000.0)
            self.assertEqual(resp["status"], "ok")
            self.assertGreaterEqual(len(resp["recommendations"]), 1)
            self.assertLessEqual(len(resp["recommendations"]), 2)
            self.assertIn("[建议]", resp["hint_line"])
        latencies.sort()
        p95 = latencies[int(len(latencies) * 0.95) - 1]
        self.assertLess(p95, 400.0, f"direct P95 latency {p95:.1f}ms exceeded 400ms")

    def test_loopback_http_p95_under_400ms(self) -> None:
        try:
            srv = start_server(host="127.0.0.1", port=0, beam_width=64, horizon_ct=18, time_budget_ms=220.0)
        except PermissionError:
            self.skipTest("loopback socket bind restricted in current sandbox")
            return

        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            # 1. Health check
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as r:
                    health = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(health["status"], "ok")
            except urllib.error.URLError as ex:
                if isinstance(ex.reason, PermissionError):
                    self.skipTest("loopback socket connect restricted in current sandbox")
                    return
                raise

            # 2. 30 sequential /advise calls -> check P95 < 400ms
            body = json.dumps(SAMPLE_SNAPSHOT).encode("utf-8")
            latencies: list[float] = []
            for _ in range(30):
                t0 = time.perf_counter()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/advise",
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=2.0) as r:
                    obj = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(obj["status"], "ok")
                    self.assertIn("[建议]", obj["hint_line"])
                latencies.append((time.perf_counter() - t0) * 1000.0)

            latencies.sort()
            p95 = latencies[int(len(latencies) * 0.95) - 1]
            self.assertLess(p95, 400.0, f"P95 latency {p95:.1f}ms exceeded 400ms")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
