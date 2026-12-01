#!/usr/bin/env python3
"""
Local loopback-only read-only Live Advisor sidecar for TskAnalyzer (WP-3 Task 3.1).
Binds strictly to 127.0.0.1:28972 (never exposed to network).
Endpoints:
  GET  /health -> {"status":"ok","service":"tsk_live_advisor"}
  POST /advise -> runs a 15-20 CT lookahead time-budgeted Beam Search (<400ms P95)
                  and returns Top-2 read-only action recommendations + summary hint_line.

Strictly read-only advisory: never sends any input or modifies game memory.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from beam_search import evaluate_state, run_beam_search
from engine import (
    ActionDecision,
    BattleState,
    SimBuff,
    SimEffect,
    SimSkill,
    SimUnit,
)
from reconcile_replay import format_decision


def build_state_from_live_snapshot(payload: dict) -> BattleState:
    """Convert a live TskAnalyzer tick_snapshot JSON payload into a BattleState."""
    pt = payload.get("player_team") or {}
    et = payload.get("enemy_team") or {}
    ct = int(payload.get("ct", 0) or 0)
    max_ct = int(payload.get("max_ct", 180) or 180)
    wave = int(payload.get("wave", 1) or 1)

    allies: List[SimUnit] = []
    enemies: List[SimUnit] = []

    for u in payload.get("units", []) or []:
        is_player = bool(u.get("is_player", True))
        buffs = [
            SimBuff(
                skill_type=int(b.get("type", 0) or 0),
                value=(float(b.get("val", 0) or 0) if int(b.get("type", 0) or 0) in (339, 370) else float(b.get("val", 0) or 0) / 100.0),
                rem_ct=max(1, int(b.get("rem_ct", 10) or 10)),
            )
            for b in (u.get("buffs") or [])
        ]
        # Default fallback EX1/EX2 templates if full battle_start skills weren't attached
        skills: List[SimSkill] = []
        for sk in (u.get("skills") or []):
            cost = int(sk.get("cost_ex", 100))
            if cost < 0:
                continue
            effs = [
                SimEffect(
                    effect_type=int(ef.get("type", 0) or 0),
                    v1=int(ef.get("v1", 0) or 0),
                    v2=int(ef.get("v2", 0) or 0),
                    v3=int(ef.get("v3", 0) or 0),
                    time=int(ef.get("time", 20) or 20),
                    target=int(ef.get("target", 2) or 2),
                )
                for ef in (sk.get("effects") or [])
            ]
            skills.append(SimSkill(skill_id=int(sk.get("id", 0) or 0), name=str(sk.get("name", "") or ""), cost_ex=cost, effects=effs))

        if is_player and not skills:
            # Lightweight generic EX1 (buff+pull) / EX2 (nuke) fallback when live snapshot omits skill_effects
            skills = [
                SimSkill(skill_id=1, name="EX1", cost_ex=100, effects=[SimEffect(300, 8000, time=20, target=3), SimEffect(705, 5, target=3)]),
                SimSkill(skill_id=2, name="EX2", cost_ex=200, effects=[SimEffect(100, 50000, v2=1, target=2)]),
            ]

        su = SimUnit(
            slot=int(u.get("slot", 0) or 0),
            is_player=is_player,
            unit_id=int(u.get("unit_id", 0) or 0),
            name=str(u.get("name", f"U{u.get('slot', 0)}") or f"U{u.get('slot', 0)}"),
            attr=int(u.get("attr", 0) or 0),
            role=int(u.get("role", 0) or 0),
            base_atk=max(1, int(u.get("base_atk", u.get("battle_atk", 3000)) or 3000)),
            crit_rate=int(u.get("crit", 20) or 20),
            min_wt=max(5, int(u.get("min_wt", 12) or 12)),
            max_wt=max(5, int(u.get("max_wt", 15) or 15)),
            charge_wt=max(1, int(u.get("charge_wt", 9) or 9)),
            weight=max(1, int(u.get("weight", 30) or 30)),
            ex_rate=int(u.get("base_ex_rate", 0) or 0),
            is_boss=bool(u.get("boss", False)),
            ct_pos=max(0, int(u.get("ct_pos", 0) or 0)),
            is_charge=bool(u.get("charged", False)),
            is_stun=bool(u.get("stun", False)),
            stun_wt=int(u.get("stun_ct", 0) or 0),
            stun_count=int(u.get("stun_decay", 0) or 0),
            dead=bool(u.get("dead", False)),
            skills=skills[:2],
            buffs=buffs,
        )
        if is_player:
            allies.append(su)
        else:
            enemies.append(su)

    return BattleState(
        ct=ct,
        max_ct=max(ct + 1, max_ct),
        wave=wave,
        player_hp=max(1, int(pt.get("hp", 50000) or 50000)),
        player_max_hp=max(1, int(pt.get("max_hp", 50000) or 50000)),
        player_barrier_hp=int(pt.get("barrier_hp", 0) or 0),
        player_overheal=int(pt.get("overheal", 0) or 0),
        enemy_hp=max(1, int(et.get("hp", 500000) or 500000)),
        enemy_max_hp=max(1, int(et.get("max_hp", 500000) or 500000)),
        player_ex=int(pt.get("ex", payload.get("ally_ex", 100)) or 0),
        enemy_ex=int(et.get("ex", payload.get("enemy_ex", 0)) or 0),
        player_rush=int(pt.get("rush", payload.get("rush", 0)) or 0),
        enemy_rush=int(et.get("rush", payload.get("enemy_rush", 0)) or 0),
        enemy_stun_gauge=max(1, int(et.get("stun", 8) or 8)),
        enemy_max_stun_gauge=max(1, int(et.get("max_stun", 8) or 8)),
        allies=allies,
        enemies=enemies,
    )


def compute_advice(
    payload: dict,
    objective: str = "total_war",
    beam_width: int = 64,
    horizon_ct: int = 18,
    time_budget_ms: float = 260.0,
) -> dict:
    t0 = time.perf_counter()
    state = build_state_from_live_snapshot(payload)
    unit_names = {u.slot: u.name for u in state.allies}

    res = run_beam_search(
        state,
        objective=objective,
        beam_width=beam_width,
        max_decisions=8,
        horizon_ct=horizon_ct,
        time_budget_ms=time_budget_ms,
    )

    # Extract distinct Top-2 first actions from top_candidates using tactical-fingerprint deduplication:
    # Pass 1 prefers strictly distinct (kind, ex_choices, target_slot) so Rank 2 always presents a
    # substantively different tactical alternative; Pass 2 falls back to leader-order variants if needed.
    recs: List[dict] = []
    seen_first = set()
    seen_fingerprints: Dict[tuple, int] = {}
    fallback_cands: List[tuple] = []
    baseline_dmg = max(1, res.top_candidates[-1].total_player_damage) if res.top_candidates else 1

    def _append_rec(cand, dec, action_str: str) -> None:
        rel_pct = ((cand.total_player_damage - baseline_dmg) / float(baseline_dmg)) * 100.0 if baseline_dmg > 0 else 0.0
        recs.append(
            {
                "rank": len(recs) + 1,
                "action": action_str,
                "kind": dec.kind,
                "leader_slot": dec.leader_slot,
                "target_slot": dec.target_slot,
                "ex_choices": dec.ex_choices,
                "est_horizon_damage": cand.total_player_damage,
                "est_gain_pct": round(rel_pct, 1),
                "reason": dec.note or action_str,
            }
        )

    for cand in res.top_candidates:
        if not cand.history:
            continue
        first = cand.history[0]
        dec = first.decision
        action_str = format_decision(dec, unit_names)
        if action_str in seen_first:
            continue
        fp = (
            dec.kind,
            tuple(sorted((int(k), int(v)) for k, v in (dec.ex_choices or {}).items() if int(v) > 0)),
            int(dec.target_slot),
        )
        prev_dmg = seen_fingerprints.get(fp)
        if prev_dmg is not None:
            rel_diff = abs(cand.total_player_damage - prev_dmg) / float(max(prev_dmg, 1))
            if rel_diff >= 0.001:
                fallback_cands.append((cand, dec, action_str))
            continue
        seen_first.add(action_str)
        seen_fingerprints[fp] = cand.total_player_damage
        _append_rec(cand, dec, action_str)
        if len(recs) >= 2:
            break

    if len(recs) < 2:
        for cand, dec, action_str in fallback_cands:
            if action_str in seen_first:
                continue
            seen_first.add(action_str)
            _append_rec(cand, dec, action_str)
            if len(recs) >= 2:
                break

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if recs:
        r1 = recs[0]
        gain_txt = f" (+{r1['est_gain_pct']:.1f}%)" if r1["est_gain_pct"] > 0.5 else ""
        hint_line = f"[建议] {r1['action']}{gain_txt}"
        if len(recs) >= 2:
            hint_line += f" | 备选: {recs[1]['action']}"
    else:
        hint_line = "[建议] 当前无待决策角色"

    return {
        "status": "ok",
        "ct": state.ct,
        "elapsed_ms": elapsed_ms,
        "explored_nodes": res.explored_nodes,
        "recommendations": recs,
        "hint_line": hint_line,
    }


def make_handler(objective: str, beam_width: int, horizon_ct: int, time_budget_ms: float):
    class AdvisorHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            # Keep stdout quiet & GBK-safe
            return

        def _send_json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"status": "ok", "service": "tsk_live_advisor"})
            else:
                self._send_json(404, {"status": "not_found"})

        def do_POST(self) -> None:
            if self.path != "/advise":
                self._send_json(404, {"status": "not_found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                resp = compute_advice(
                    payload,
                    objective=str(payload.get("objective", objective) or objective),
                    beam_width=beam_width,
                    horizon_ct=horizon_ct,
                    time_budget_ms=time_budget_ms,
                )
                self._send_json(200, resp)
            except Exception as ex:
                self._send_json(400, {"status": "error", "error": str(ex)})

    return AdvisorHandler


def start_server(
    host: str = "127.0.0.1",
    port: int = 28972,
    objective: str = "total_war",
    beam_width: int = 64,
    horizon_ct: int = 18,
    time_budget_ms: float = 260.0,
) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("Live advisor must bind strictly to loopback 127.0.0.1")
    handler_cls = make_handler(objective, beam_width, horizon_ct, time_budget_ms)
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> int:
    ap = argparse.ArgumentParser(description="TskAnalyzer local read-only Live Advisor sidecar (127.0.0.1:28972)")
    ap.add_argument("--port", type=int, default=28972)
    ap.add_argument("--objective", choices=["total_war", "max_damage", "fastest_clear"], default="total_war")
    ap.add_argument("--beam", type=int, default=64)
    ap.add_argument("--horizon", type=int, default=18)
    ap.add_argument("--budget-ms", type=float, default=260.0)
    args = ap.parse_args()

    srv = start_server(
        host="127.0.0.1",
        port=args.port,
        objective=args.objective,
        beam_width=args.beam,
        horizon_ct=args.horizon,
        time_budget_ms=args.budget_ms,
    )
    print(f"[ADVISOR] listening on http://127.0.0.1:{args.port} (read-only, budget={args.budget_ms}ms)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
