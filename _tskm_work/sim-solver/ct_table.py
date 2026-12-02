"""
WP-5 Unified Per-CT Dual-Table Model & Counterfactual Minimal-Edit Analyzer (Single Table Model).

All three report formats (Markdown, JSON, offline HTML) plus Excel UTF-8 BOM CSV exports
consume the exact same CtComparisonBundle produced by this module:
  - Table A (Actual): folded cleanly from raw .jsonl events (0 damage drift vs logged damage_segment)
  - Table B (Optimal): converted from detailed Beam Search replay (with Sister, awakening, CT lock range)
  - First Divergence CT detection with human-readable Chinese explanation
  - Confidence Gate (High / Medium / Low) bound to per-tick calibration & unmodeled effects
  - Minimal Edits Top-3 single-step counterfactual improvements along the actual timeline
  - Compact copy-paste chart & UTF-8 BOM CSV export
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from engine import (
    ActionDecision,
    BattleState,
    SimStepLog,
    apply_player_decision,
    step_until_player_decision,
)
from mechanics import compute_return_ct


def fmt_damage_short(dmg: int) -> str:
    """Compact human-readable damage string for dense per-CT tables (e.g. 19.8M, 403.5B, 1.48T)."""
    v = int(dmg or 0)
    av = abs(v)
    if av >= 1_000_000_000_000:
        return f"{v / 1_000_000_000_000:.2f}T"
    if av >= 1_000_000_000:
        return f"{v / 1_000_000_000:.2f}B"
    if av >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if av >= 1_000:
        return f"{v / 1_000:.1f}K"
    return str(v)


def _format_return_tag(
    ret_ct: Optional[int],
    ret_min: Optional[int],
    ret_max: Optional[int],
    locked: bool,
) -> str:
    if ret_ct is None or ret_ct <= 0:
        return ""
    if locked:
        return f"(→{ret_ct}🔒)"
    if ret_min is not None and ret_max is not None and ret_min < ret_max:
        return f"(→{ret_min}~{ret_max})"
    return f"(→{ret_ct})"


def format_ct_cell(cell: "CtCell") -> str:
    """Canonical compact display text for one character slot on a single CT beat."""
    if cell.acted:
        prefix = "[L] " if cell.is_leader else ""
        if cell.action_kind == "WAIT":
            base = f"{prefix}等Unison"
        elif cell.action_kind == "CHARGE":
            rtag = _format_return_tag(cell.return_ct, cell.return_ct_min, cell.return_ct_max, True)
            base = f"{prefix}蓄力 {rtag}".strip()
        elif cell.action_kind in ("EX1", "EX2"):
            bolt = "⚡" if cell.is_awakening_skill else ""
            rtag = _format_return_tag(cell.return_ct, cell.return_ct_min, cell.return_ct_max, cell.is_ct_locked)
            base = f"{prefix}{cell.action_kind}{bolt} {rtag}".strip()
        else:
            rtag = _format_return_tag(cell.return_ct, cell.return_ct_min, cell.return_ct_max, cell.is_ct_locked)
            base = f"{prefix}普攻 {rtag}".strip()

        if cell.entered_ex2plus:
            return f"{base} ★进EX2+"
        if cell.is_ex2plus_ready and not cell.is_awakening_skill:
            return f"{base} ⚡就绪"
        return base

    if cell.idle_status == "dead":
        return "阵亡"
    if cell.idle_status == "stun":
        base = f"眩晕({cell.stun_ct})" if cell.stun_ct > 0 else "眩晕"
    elif cell.idle_status == "charge":
        if cell.idle_ct_pos is not None and cell.idle_ct_pos > 0:
            base = f"蓄力({cell.idle_ct_pos}CT)"
        else:
            base = "蓄力"
    elif cell.idle_status == "wait":
        base = "待机Unison"
    elif cell.idle_ct_pos is not None:
        base = f"在 {cell.idle_ct_pos}CT"
    else:
        base = "—"

    if cell.entered_ex2plus:
        return f"{base} ★进EX2+" if base != "—" else "★进EX2+"
    if cell.is_ex2plus_ready:
        return f"{base} ⚡就绪" if base != "—" else "⚡就绪"
    return base


@dataclass
class CtCell:
    slot: int
    unit_name: str
    acted: bool = False
    is_leader: bool = False
    action_kind: str = ""  # EX1 | EX2 | NORMAL | CHARGE | WAIT | ""
    skill_name: str = ""
    is_awakening_skill: bool = False
    is_ex2plus_ready: bool = False
    entered_ex2plus: bool = False
    spec_gauge: int = 0
    spec_gauge_max: int = 0
    return_ct: Optional[int] = None
    return_ct_min: Optional[int] = None
    return_ct_max: Optional[int] = None
    is_ct_locked: bool = False
    idle_ct_pos: Optional[int] = None
    idle_status: str = ""  # moving | stun | charge | wait | dead | ""
    stun_ct: int = 0
    unit_damage: int = 0
    display: str = ""

    def to_dict(self) -> dict:
        return {
            "slot": self.slot,
            "unit_name": self.unit_name,
            "acted": self.acted,
            "is_leader": self.is_leader,
            "action_kind": self.action_kind,
            "skill_name": self.skill_name,
            "is_awakening_skill": self.is_awakening_skill,
            "is_ex2plus_ready": self.is_ex2plus_ready,
            "entered_ex2plus": self.entered_ex2plus,
            "spec_gauge": self.spec_gauge,
            "spec_gauge_max": self.spec_gauge_max,
            "return_ct": self.return_ct,
            "return_ct_min": self.return_ct_min,
            "return_ct_max": self.return_ct_max,
            "is_ct_locked": self.is_ct_locked,
            "idle_ct_pos": self.idle_ct_pos,
            "idle_status": self.idle_status,
            "stun_ct": self.stun_ct,
            "unit_damage": self.unit_damage,
            "display": self.display or format_ct_cell(self),
        }


@dataclass
class CtRow:
    step: int
    wave: int
    ct: int
    sub_beat: int
    ct_label: str
    kind: str  # ATTACK | CHARGE | UNISON_WAIT
    leader_slot: int
    actor_slots: List[int]
    cells: List[CtCell]
    sisters: List[str]
    target_slot: int
    target_label: str
    ex_before: int
    ex_after: int
    ex_overflow: int
    rush_before: int
    rush_after: int
    turn_damage: int
    stun_broken: bool = False
    pulled_to_1ct: bool = False
    ex2plus_entered_names: List[str] = field(default_factory=list)
    note: str = ""
    segments: List[dict] = field(default_factory=list)
    active_buffs: Dict[str, List[dict]] = field(default_factory=dict)
    return_cts: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "step": self.step,
            "wave": self.wave,
            "ct": self.ct,
            "sub_beat": self.sub_beat,
            "ct_label": self.ct_label,
            "kind": self.kind,
            "leader_slot": self.leader_slot,
            "actor_slots": list(self.actor_slots),
            "cells": [c.to_dict() for c in self.cells],
            "sisters": list(self.sisters),
            "target_slot": self.target_slot,
            "target_label": self.target_label,
            "ex_before": self.ex_before,
            "ex_after": self.ex_after,
            "ex_overflow": self.ex_overflow,
            "rush_before": self.rush_before,
            "rush_after": self.rush_after,
            "turn_damage": self.turn_damage,
            "stun_broken": self.stun_broken,
            "pulled_to_1ct": self.pulled_to_1ct,
            "ex2plus_entered_names": list(self.ex2plus_entered_names),
            "note": self.note,
            "segments": self.segments,
            "active_buffs": self.active_buffs,
            "return_cts": self.return_cts,
        }


@dataclass
class FirstDivergence:
    step: int
    ct: int
    wave: int
    actual_ct_label: str
    optimal_ct_label: str
    actual_summary: str
    optimal_summary: str
    reason: str

    def to_dict(self) -> dict:
        return {
            "step": self.step,
            "ct": self.ct,
            "wave": self.wave,
            "actual_ct_label": self.actual_ct_label,
            "optimal_ct_label": self.optimal_ct_label,
            "actual_summary": self.actual_summary,
            "optimal_summary": self.optimal_summary,
            "reason": self.reason,
        }


@dataclass
class ConfidenceGate:
    level: str  # high | medium | low
    badge: str
    dmg_err_pct: float
    ct_mismatch: int
    unmodeled_count: int
    unmodeled_effects: List[dict]
    message: str

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "badge": self.badge,
            "dmg_err_pct": self.dmg_err_pct,
            "ct_mismatch": self.ct_mismatch,
            "unmodeled_count": self.unmodeled_count,
            "unmodeled_effects": list(self.unmodeled_effects),
            "message": self.message,
        }


@dataclass
class MinimalEdit:
    rank: int
    step: int
    ct: int
    wave: int
    edit_type: str  # LEADER_SWAP | EX_CHANGE | SISTER_TOGGLE
    description: str
    damage_gain: int
    score_gain: float
    new_total_damage: int
    new_total_war_score: float
    tail_skipped_ex_steps: int = 0
    tail_ct_drift_steps: int = 0
    tail_affected_cts: List[int] = field(default_factory=list)
    tail_warning: str = ""

    def to_dict(self) -> dict:
        return {
            "rank": self.rank,
            "step": self.step,
            "ct": self.ct,
            "wave": self.wave,
            "edit_type": self.edit_type,
            "description": self.description,
            "damage_gain": self.damage_gain,
            "score_gain": self.score_gain,
            "new_total_damage": self.new_total_damage,
            "new_total_war_score": self.new_total_war_score,
            "tail_skipped_ex_steps": self.tail_skipped_ex_steps,
            "tail_ct_drift_steps": self.tail_ct_drift_steps,
            "tail_affected_cts": list(self.tail_affected_cts),
            "tail_warning": self.tail_warning,
        }


@dataclass
class CtComparisonBundle:
    unit_names: List[str]
    max_ct: int
    actual_total_damage: int
    optimal_total_damage: int
    actual_rows: List[CtRow]
    optimal_rows: List[CtRow]
    first_divergence: Optional[FirstDivergence]
    confidence_gate: ConfidenceGate
    minimal_edits: List[MinimalEdit]
    optimal_truncated_at_ct: Optional[int] = None
    pin_until_ct: int = 0
    mode: str = "greedy"
    force_min_ct: bool = False
    robustness: Optional[dict] = None
    ex2plus_timeline: Dict[str, dict] = field(default_factory=dict)
    compact_actual_text: str = ""
    compact_optimal_text: str = ""

    def to_dict(self) -> dict:
        return {
            "unit_names": list(self.unit_names),
            "max_ct": self.max_ct,
            "actual_total_damage": self.actual_total_damage,
            "optimal_total_damage": self.optimal_total_damage,
            "actual_rows": [r.to_dict() for r in self.actual_rows],
            "optimal_rows": [r.to_dict() for r in self.optimal_rows],
            "first_divergence": self.first_divergence.to_dict() if self.first_divergence else None,
            "confidence_gate": self.confidence_gate.to_dict(),
            "minimal_edits": [e.to_dict() for e in self.minimal_edits],
            "optimal_truncated_at_ct": self.optimal_truncated_at_ct,
            "pin_until_ct": self.pin_until_ct,
            "mode": self.mode,
            "force_min_ct": self.force_min_ct,
            "robustness": self.robustness,
            "ex2plus_timeline": self.ex2plus_timeline,
            "compact_actual_text": self.compact_actual_text,
            "compact_optimal_text": self.compact_optimal_text,
        }


def _assign_sub_beats(rows: List[CtRow]) -> None:
    """Assign clean sub-beat labels (e.g. '3' if unique, '3.1'/'3.2' if multiple rows share (wave, ct))."""
    counts: Dict[Tuple[int, int], int] = {}
    for r in rows:
        key = (r.wave, r.ct)
        counts[key] = counts.get(key, 0) + 1
    seen: Dict[Tuple[int, int], int] = {}
    for r in rows:
        key = (r.wave, r.ct)
        if counts[key] > 1:
            idx = seen.get(key, 0) + 1
            seen[key] = idx
            r.sub_beat = idx
            r.ct_label = f"{r.ct}.{idx}"
        else:
            r.sub_beat = 0
            r.ct_label = str(r.ct)


def _extract_unit_metadata_from_events(events: List[dict]) -> Tuple[List[str], Dict[int, dict], Dict[int, str]]:
    """Extract ally names, fastest-CT lock flags, awakening skill ids/names, and sister names from battle_start."""
    start = next((e for e in reversed(events) if e.get("type") == "battle_start"), None) or {}
    allies_raw = start.get("allies") or []
    # Fallback to first tick_snapshot if battle_start lacks allies
    if not allies_raw:
        snap = next((e for e in events if e.get("type") == "tick_snapshot"), None) or {}
        allies_raw = [u for u in (snap.get("units") or []) if u.get("is_player", True)]

    meta: Dict[int, dict] = {}
    for idx, u in enumerate(allies_raw):
        slot = int(u.get("slot", idx))
        name = str(u.get("name") or f"Slot{slot + 1}")
        min_wt = int(u.get("min_wt", 12) or 12)
        max_wt = int(u.get("max_wt", min_wt) or min_wt)
        fastest = min_wt >= max_wt
        awake_ids = set()
        awake_names = set()
        for sk in (u.get("skills") or []):
            sk_type = int(sk.get("sk_type", 0) or 0)
            lv = int(sk.get("lv", 0) or 0)
            sid = int(sk.get("id", -1) or -1)
            sname = str(sk.get("name") or "")
            if sk_type == 8 and lv > 1:
                if sid > 0:
                    awake_ids.add(sid)
                if sname:
                    awake_names.add(sname)
            for ef in (sk.get("effects") or []):
                if int(ef.get("type", 0) or 0) == 3005 and int(ef.get("v1", 0) or 0) >= 10000:
                    fastest = True
        meta[slot] = {
            "name": name,
            "min_wt": min_wt,
            "max_wt": max_wt,
            "fastest_ct_lock": fastest,
            "awake_ids": awake_ids,
            "awake_names": awake_names,
        }

    num_slots = max(max(meta.keys(), default=4) + 1, 1)
    unit_names = [meta.get(s, {}).get("name", f"Slot{s + 1}") for s in range(num_slots)]

    sister_names: Dict[int, str] = {}
    for idx, sis in enumerate(start.get("sisters") or []):
        sl = int(sis.get("slot", idx))
        sister_names[sl] = str(sis.get("name") or f"Sister{sl + 1}")
    return unit_names, meta, sister_names


def _snapshot_ally_map(snap: Optional[dict]) -> Dict[int, dict]:
    if not snap:
        return {}
    out: Dict[int, dict] = {}
    for u in (snap.get("units") or []):
        if u.get("is_player", False):
            out[int(u.get("slot", 0))] = u
    return out


def _snapshot_enemy_map(snap: Optional[dict]) -> Dict[int, dict]:
    if not snap:
        return {}
    out: Dict[int, dict] = {}
    for u in (snap.get("units") or []):
        if not u.get("is_player", True):
            lane = int(u.get("lane", u.get("slot", 0)))
            if lane < 0 and int(u.get("unit_id", 0) or 0) <= 0:
                continue
            out[int(u.get("slot", 0))] = u
    return out


def _snapshot_ct_red_pct(snap_unit: Optional[dict]) -> float:
    if not snap_unit:
        return 0.0
    total = 0.0
    for b in (snap_unit.get("buffs") or []):
        bt = int(b.get("type", 0) or 0)
        val = float(b.get("eff_val", b.get("val", 0)) or 0) / 100.0
        if bt in (302, 333, 355):
            total += val
        elif bt == 402:
            total -= val
    return total


def _snapshot_active_buffs(snap: Optional[dict], actor_slots: List[int]) -> Dict[str, List[dict]]:
    if not snap:
        return {}
    amap = _snapshot_ally_map(snap)
    out: Dict[str, List[dict]] = {}
    for sl in actor_slots:
        u = amap.get(sl)
        if not u:
            continue
        blist = []
        for b in (u.get("buffs") or []):
            rem = int(b.get("rem_ct", 0) or 0)
            if 0 < rem < 9000:
                val = float(b.get("eff_val", b.get("val", 0)) or 0) / 100.0
                blist.append({"type": int(b.get("type", 0) or 0), "val": round(val, 2), "rem_ct": rem})
        if blist:
            out[str(sl)] = blist
    return out


def build_actual_ct_table(events: List[dict]) -> Tuple[List[str], List[CtRow]]:
    """
    Fold raw .jsonl events into clean chronological per-CT rows (Table A: Actual Play).
    Guarantees sum(row.turn_damage) == sum(player damage_segment.damage) with 0 drift.
    """
    unit_names, unit_meta, sister_name_map = _extract_unit_metadata_from_events(events)
    num_slots = len(unit_names)

    # Pre-scan action_commit to get final deduplicated version per seq (capturing appended return_ct/sampled_base_ct)
    latest_commit_by_seq: Dict[int, dict] = {}
    first_idx_by_seq: Dict[int, int] = {}
    for idx, ev in enumerate(events):
        if ev.get("type") == "action_commit" and ev.get("is_player", True):
            seq = int(ev.get("seq", idx))
            if seq not in first_idx_by_seq:
                first_idx_by_seq[seq] = idx
            latest_commit_by_seq[seq] = ev

    # Raw beat accumulator
    raw_beats: List[dict] = []
    latest_snap: Optional[dict] = None
    pending_sisters: List[str] = []
    pending_ex_deltas: List[dict] = []
    orphan_segments: List[dict] = []

    # Normalize wave IDs sequentially (1, 2, ...) as encountered in player actions
    wave_num_map: Dict[int, int] = {}

    def _norm_wave(raw_w: int) -> int:
        if raw_w not in wave_num_map:
            wave_num_map[raw_w] = len(wave_num_map) + 1
        return wave_num_map[raw_w]

    for idx, ev in enumerate(events):
        etype = ev.get("type")
        if etype == "tick_snapshot":
            latest_snap = ev
            # Attach first post-beat snapshot to the most recent beat if it hasn't captured one yet
            if raw_beats and raw_beats[-1]["snap_after"] is None:
                prev_b = raw_beats[-1]
                if int(ev.get("ct", 0)) >= prev_b["ct"]:
                    prev_b["snap_after"] = ev
            continue

        if etype == "ex_delta":
            if ev.get("is_player", False):
                if raw_beats and int(ev.get("ct", 0)) == raw_beats[-1]["ct"] and _norm_wave(int(ev.get("wave", 1) or 1)) == raw_beats[-1]["wave"]:
                    raw_beats[-1]["ex_deltas"].append(ev)
                else:
                    pending_ex_deltas.append(ev)
            continue

        if etype == "damage_segment":
            if ev.get("attacker_is_player", True):
                if raw_beats:
                    raw_beats[-1]["segments"].append(ev)
                else:
                    orphan_segments.append(ev)
            continue

        if etype != "action_commit" or not ev.get("is_player", True):
            continue
        seq = int(ev.get("seq", idx))
        if first_idx_by_seq.get(seq) != idx:
            continue
        c = latest_commit_by_seq[seq]
        cmd = str(c.get("command", ""))
        if cmd == "EnemyDeploy":
            continue

        ct = int(c.get("ct", 0) or 0)
        raw_w = int(c.get("wave", 1) or 1)
        ldr = int(c.get("leader_slot", 0) or 0)
        tgt = int(c.get("target_slot", 0) or 0)
        actors = [int(a) for a in (c.get("actors") or []) if isinstance(a, int)]
        ret_cts = [int(r) for r in (c.get("return_ct") or []) if isinstance(r, int) and r > 0]

        if cmd == "Sister":
            sname = str(c.get("actor_name") or "").strip() or sister_name_map.get(ldr, f"Sister{ldr + 1}")
            # If Sister fired on the exact same (wave, ct) right after an open Attack beat with no new tick_snapshot, attach;
            # otherwise queue onto the upcoming player Attack beat (game fires Sister right before Attack on that CT).
            if (
                raw_beats
                and raw_beats[-1]["kind"] == "ATTACK"
                and raw_beats[-1]["ct"] == ct
                and raw_beats[-1]["raw_wave"] == raw_w
                and raw_beats[-1]["snap_after"] is None
            ):
                raw_beats[-1]["sisters"].append(sname)
            else:
                pending_sisters.append(sname)
            continue

        if cmd in ("Attack", "Charge", "Unison"):
            kind = "ATTACK" if cmd == "Attack" else ("CHARGE" if cmd == "Charge" else "UNISON_WAIT")
            norm_w = _norm_wave(raw_w)
            if not actors:
                amap = _snapshot_ally_map(latest_snap)
                arrived_snap = [
                    sl for sl, u in sorted(amap.items())
                    if not u.get("dead", False) and not u.get("stun", False) and (u.get("arrive", False) or int(u.get("ct_pos", 99)) <= 0)
                ]
                actors = arrived_snap if arrived_snap else [ldr]
            ret_map: Dict[int, int] = {}
            if actors and len(ret_cts) == len(actors):
                for sl, rc in zip(sorted(actors), ret_cts):
                    ret_map[sl] = rc
            elif len(ret_cts) == 1 and len(actors) == 1:
                ret_map[actors[0]] = ret_cts[0]

            # Carry over any pending player ex_deltas belonging to this exact CT (e.g. pre-turn Sister +100 EX)
            beat_ex_deltas = [d for d in pending_ex_deltas if int(d.get("ct", -1)) == ct]
            pending_ex_deltas = [d for d in pending_ex_deltas if int(d.get("ct", -1)) != ct]

            beat = {
                "wave": norm_w,
                "raw_wave": raw_w,
                "ct": ct,
                "kind": kind,
                "leader_slot": ldr,
                "target_slot": tgt,
                "actors": list(actors),
                "ex_by_slot": {},
                "return_cts": ret_map,
                "sisters": list(pending_sisters) if kind == "ATTACK" else [],
                "snap_before": latest_snap,
                "snap_after": None,
                "ex_before_commit": c.get("player_ex_before"),
                "rush_before_commit": int(c.get("rush_before", 0) or 0),
                "ex_deltas": beat_ex_deltas,
                "segments": list(orphan_segments),
            }
            if kind == "ATTACK":
                pending_sisters.clear()
            orphan_segments.clear()
            raw_beats.append(beat)
            continue

        if cmd in ("Ex1", "Ex2"):
            ex_idx = 2 if cmd == "Ex2" else 1
            sid = int(c.get("skill_id", 0) or 0)
            aname = str(c.get("actor_name") or "")
            sname = aname.split(":", 1)[1].strip() if ":" in aname else ""
            um = unit_meta.get(ldr, {})
            is_awake = bool(
                (sid > 0 and sid in um.get("awake_ids", set()))
                or (sname and sname in um.get("awake_names", set()))
            )
            if raw_beats and raw_beats[-1]["kind"] == "ATTACK" and abs(raw_beats[-1]["ct"] - ct) <= 1 and raw_beats[-1]["raw_wave"] == raw_w:
                beat = raw_beats[-1]
            else:
                norm_w = _norm_wave(raw_w)
                beat = {
                    "wave": norm_w,
                    "raw_wave": raw_w,
                    "ct": ct,
                    "kind": "ATTACK",
                    "leader_slot": ldr,
                    "target_slot": tgt,
                    "actors": list(actors) if actors else [ldr],
                    "ex_by_slot": {},
                    "return_cts": {},
                    "sisters": list(pending_sisters),
                    "snap_before": latest_snap,
                    "snap_after": None,
                    "ex_before_commit": c.get("player_ex_before"),
                    "rush_before_commit": int(c.get("rush_before", 0) or 0),
                    "ex_deltas": [],
                    "segments": list(orphan_segments),
                }
                pending_sisters.clear()
                orphan_segments.clear()
                raw_beats.append(beat)

            if ldr not in beat["actors"]:
                beat["actors"].append(ldr)
            beat["ex_by_slot"][ldr] = {
                "ex_index": ex_idx,
                "skill_id": sid,
                "skill_name": sname,
                "is_awakening_skill": is_awake,
            }
            if ret_cts:
                if beat["actors"] and len(ret_cts) == len(beat["actors"]):
                    for sl, rc in zip(sorted(beat["actors"]), ret_cts):
                        beat["return_cts"][sl] = rc
                elif len(ret_cts) == 1:
                    beat["return_cts"][ldr] = ret_cts[0]

    # If any player segments occurred with zero action_commits (synthetic/minimal log), preserve them in a single beat
    if orphan_segments and not raw_beats:
        ct0 = int(orphan_segments[0].get("ct", 0) or 0)
        raw_beats.append(
            {
                "wave": 1,
                "raw_wave": 1,
                "ct": ct0,
                "kind": "ATTACK",
                "leader_slot": int(orphan_segments[0].get("attacker_slot", 0) or 0),
                "target_slot": int(orphan_segments[0].get("target_slot", 0) or 0),
                "actors": [int(orphan_segments[0].get("attacker_slot", 0) or 0)],
                "ex_by_slot": {},
                "return_cts": {},
                "sisters": [],
                "snap_before": latest_snap,
                "snap_after": None,
                "ex_before_commit": 0,
                "rush_before_commit": 0,
                "ex_deltas": [],
                "segments": list(orphan_segments),
            }
        )

    rows: List[CtRow] = []
    prev_awake_by_slot: Dict[int, bool] = {}
    consumed_in_snap_id: Dict[int, int] = {}
    for step_idx, b in enumerate(raw_beats, 1):
        snap_before = b["snap_before"]
        snap_after = b["snap_after"]
        snap_before_id = id(snap_before) if snap_before is not None else -1
        amap_before = _snapshot_ally_map(snap_before)
        amap_after = _snapshot_ally_map(snap_after)
        emap_before = _snapshot_enemy_map(snap_before)
        emap_after = _snapshot_enemy_map(snap_after)

        actor_set = set(b["actors"])
        segs = b["segments"]
        turn_dmg = sum(int(s.get("damage", 0) or 0) for s in segs)

        dmg_by_slot: Dict[int, int] = {}
        for sg in segs:
            asl = int(sg.get("attacker_slot", -1))
            if asl >= 0:
                dmg_by_slot[asl] = dmg_by_slot.get(asl, 0) + int(sg.get("damage", 0) or 0)

        # EX before / after / overflow
        ex_deltas = b["ex_deltas"]
        if ex_deltas:
            ex_before = int(ex_deltas[0].get("before", b["ex_before_commit"] or 0) or 0)
            ex_after = int(ex_deltas[-1].get("after", ex_before) or 0)
            ex_overflow = sum(max(0, int(d.get("overflow", 0) or 0)) for d in ex_deltas)
        else:
            ex_before = int(
                b["ex_before_commit"]
                if b["ex_before_commit"] is not None
                else ((snap_before or {}).get("ally_ex", 0) or 0)
            )
            ex_after = int((snap_after or {}).get("ally_ex", ex_before) or ex_before)
            ex_overflow = 0

        # RUSH before / after
        rush_before = int(b["rush_before_commit"] or (snap_before or {}).get("rush", 0) or 0)
        rush_after = max([rush_before] + [int(sg.get("rush", 0) or 0) for sg in segs])

        # Stun broken check
        pre_stunned_slots = {sl for sl, e in emap_before.items() if e.get("stun", False)}
        stun_broken = any(
            bool(sg.get("target_stunned", False)) and int(sg.get("target_slot", -1)) not in pre_stunned_slots
            for sg in segs
        )
        if not stun_broken and emap_after:
            stun_broken = any(
                bool(e.get("stun", False)) and sl not in pre_stunned_slots
                for sl, e in emap_after.items()
            )

        # Target label
        tgt_slot = int(b["target_slot"])
        if b["kind"] in ("CHARGE", "UNISON_WAIT"):
            target_label = "—"
        else:
            tgt_stunned = (tgt_slot in pre_stunned_slots) or any(
                int(sg.get("target_slot", -1)) == tgt_slot and bool(sg.get("target_stunned", False))
                for sg in segs
            )
            target_label = f"T{tgt_slot + 1}(晕)" if tgt_stunned else f"T{tgt_slot + 1}"

        # 1CT pull check
        pulled_to_1ct = False
        if b["kind"] == "ATTACK":
            if any(rc <= 1 for rc in b["return_cts"].values()):
                pulled_to_1ct = True
            elif snap_after and amap_before:
                dt_snap = max(0, int(snap_after.get("ct", b["ct"])) - b["ct"])
                for sl, u_after in amap_after.items():
                    if u_after.get("dead", False) or u_after.get("stun", False):
                        continue
                    pos_after = int(u_after.get("ct_pos", 99))
                    pos_before = int(amap_before.get(sl, {}).get("ct_pos", 99))
                    if sl not in actor_set and pos_before > dt_snap + 1 and pos_after <= 1:
                        pulled_to_1ct = True
                        break

        # Build 5 character cells
        cells: List[CtCell] = []
        entered_names: List[str] = []
        for sl in range(num_slots):
            uname = unit_names[sl]
            um = unit_meta.get(sl, {})
            u_snap = amap_before.get(sl)
            sg_now = int((u_snap or {}).get("spec_g", 0) or 0)
            sg_max = int((u_snap or {}).get("spec_max", 0) or 0)
            aw_raw = bool((u_snap or {}).get("awake", False))
            if snap_before_id != -1 and consumed_in_snap_id.get(sl) == snap_before_id:
                aw_now = False
            else:
                aw_now = aw_raw
            entered_now = aw_now and not prev_awake_by_slot.get(sl, False)
            if entered_now:
                entered_names.append(uname)

            if sl in actor_set:
                is_ldr = sl == b["leader_slot"]
                ex_info = b["ex_by_slot"].get(sl)
                if b["kind"] == "UNISON_WAIT":
                    akind = "WAIT"
                    sname = ""
                    is_awake = False
                elif b["kind"] == "CHARGE":
                    akind = "CHARGE"
                    sname = ""
                    is_awake = False
                elif ex_info:
                    akind = "EX2" if ex_info["ex_index"] == 2 else "EX1"
                    sname = ex_info["skill_name"]
                    is_awake = ex_info["is_awakening_skill"]
                else:
                    akind = "NORMAL"
                    sname = ""
                    is_awake = False

                rc = b["return_cts"].get(sl)
                if rc is None and snap_after and b["kind"] in ("ATTACK", "CHARGE"):
                    u_aft = amap_after.get(sl)
                    if u_aft is not None:
                        dt_s = max(0, int(snap_after.get("ct", b["ct"])) - b["ct"])
                        cand_rc = int(u_aft.get("ct_pos", 0)) + dt_s
                        if cand_rc > 0:
                            rc = cand_rc

                ct_red = _snapshot_ct_red_pct(u_snap)
                min_w = int((u_snap or {}).get("min_wt", um.get("min_wt", 12)) or 12)
                max_w = int((u_snap or {}).get("max_wt", um.get("max_wt", min_w)) or min_w)
                # Note: tick_snapshot min_wt/max_wt already reflects current CT reduction in live logs,
                # so check direct equality if snapshot has reduced values, else compute_return_ct.
                if u_snap and "min_wt" in u_snap and "max_wt" in u_snap and min_w < um.get("min_wt", 99):
                    r_min, r_max = min_w, max_w
                else:
                    r_min = compute_return_ct(um.get("min_wt", min_w), ct_red)
                    r_max = compute_return_ct(um.get("max_wt", max_w), ct_red)
                is_locked = bool(
                    b["kind"] == "CHARGE"
                    or um.get("fastest_ct_lock", False)
                    or (r_min == r_max)
                    or (rc == 1)
                )
                cell = CtCell(
                    slot=sl,
                    unit_name=uname,
                    acted=True,
                    is_leader=is_ldr,
                    action_kind=akind,
                    skill_name=sname,
                    is_awakening_skill=is_awake,
                    is_ex2plus_ready=aw_now,
                    entered_ex2plus=entered_now,
                    spec_gauge=sg_now,
                    spec_gauge_max=sg_max,
                    return_ct=rc,
                    return_ct_min=r_min,
                    return_ct_max=r_max,
                    is_ct_locked=is_locked,
                    unit_damage=dmg_by_slot.get(sl, 0),
                )
                if is_awake:
                    prev_awake_by_slot[sl] = False
                    if snap_before_id != -1:
                        consumed_in_snap_id[sl] = snap_before_id
                else:
                    prev_awake_by_slot[sl] = aw_now
            else:
                if u_snap is None:
                    cell = CtCell(slot=sl, unit_name=uname, acted=False, idle_status="")
                elif u_snap.get("dead", False):
                    cell = CtCell(slot=sl, unit_name=uname, acted=False, idle_status="dead")
                elif u_snap.get("stun", False):
                    cell = CtCell(
                        slot=sl,
                        unit_name=uname,
                        acted=False,
                        idle_status="stun",
                        stun_ct=int(u_snap.get("stun_ct", 0) or 0),
                        idle_ct_pos=int(u_snap.get("ct_pos", 0) or 0),
                    )
                elif u_snap.get("charged", False):
                    cell = CtCell(
                        slot=sl,
                        unit_name=uname,
                        acted=False,
                        idle_status="charge",
                        idle_ct_pos=int(u_snap.get("ct_pos", 0) or 0),
                    )
                else:
                    cell = CtCell(
                        slot=sl,
                        unit_name=uname,
                        acted=False,
                        idle_status="moving",
                        idle_ct_pos=int(u_snap.get("ct_pos", 0) or 0),
                    )
                cell.is_ex2plus_ready = aw_now and cell.idle_status != "dead"
                cell.entered_ex2plus = entered_now and cell.idle_status != "dead"
                cell.spec_gauge = sg_now
                cell.spec_gauge_max = sg_max
                prev_awake_by_slot[sl] = aw_now
            cell.display = format_ct_cell(cell)
            cells.append(cell)

        seg_dicts = [
            {
                "hit_kind": str(sg.get("hit_kind", "")),
                "attacker": str(sg.get("attacker", "")),
                "target_slot": int(sg.get("target_slot", 0) or 0),
                "damage": int(sg.get("damage", 0) or 0),
                "rush": int(sg.get("rush", 0) or 0),
                "stunned": bool(sg.get("target_stunned", False)),
                "brackets": dict(sg.get("brackets") or {}),
            }
            for sg in segs
        ]

        rows.append(
            CtRow(
                step=step_idx,
                wave=b["wave"],
                ct=b["ct"],
                sub_beat=0,
                ct_label=str(b["ct"]),
                kind=b["kind"],
                leader_slot=b["leader_slot"],
                actor_slots=sorted(actor_set),
                cells=cells,
                sisters=list(b["sisters"]),
                target_slot=tgt_slot,
                target_label=target_label,
                ex_before=ex_before,
                ex_after=ex_after,
                ex_overflow=ex_overflow,
                rush_before=rush_before,
                rush_after=rush_after,
                turn_damage=turn_dmg,
                stun_broken=stun_broken,
                pulled_to_1ct=pulled_to_1ct,
                ex2plus_entered_names=entered_names,
                segments=seg_dicts,
                active_buffs=_snapshot_active_buffs(snap_before, sorted(actor_set)),
                return_cts={str(k): int(v) for k, v in b["return_cts"].items()},
            )
        )

    _assign_sub_beats(rows)
    return unit_names, rows


def build_optimal_ct_table(
    optimal_state: BattleState,
    unit_names_override: Optional[List[str]] = None,
) -> Tuple[List[str], List[CtRow]]:
    """Convert a detailed BattleState.history into the canonical CtRow list (Table B: Optimal)."""
    allies = sorted(optimal_state.allies, key=lambda u: u.slot)
    if unit_names_override:
        unit_names = list(unit_names_override)
    else:
        unit_names = [u.name or f"Slot{u.slot + 1}" for u in allies]
    num_slots = len(unit_names)
    ally_by_slot = {u.slot: u for u in allies}

    rows: List[CtRow] = []
    prev_awake_by_slot: Dict[int, bool] = {}
    for step_idx, s in enumerate(optimal_state.history, 1):
        dec = s.decision
        actor_set = set(s.actor_slots)
        u_before = s.unit_states_before or {}
        ex_used = s.ex_skills_used or {}
        ret_info = s.return_ct_info or {}

        dmg_by_slot: Dict[int, int] = {}
        for sg in s.segments:
            dmg_by_slot[sg.attacker_slot] = dmg_by_slot.get(sg.attacker_slot, 0) + int(sg.damage)

        cells: List[CtCell] = []
        entered_names: List[str] = []
        for sl in range(num_slots):
            uname = unit_names[sl]
            ub = u_before.get(sl, {})
            u_obj = ally_by_slot.get(sl)
            sg_now = int(ub.get("spec_g", 0) or 0)
            sg_max = int(ub.get("spec_max", 0) or 0)
            aw_now = bool(ub.get("is_awakening", False))
            entered_now = aw_now and not prev_awake_by_slot.get(sl, False)
            if entered_now:
                entered_names.append(uname)

            if sl in actor_set:
                is_ldr = sl == dec.leader_slot
                if dec.kind == "UNISON_WAIT":
                    akind = "WAIT"
                    sname = ""
                    is_awake = False
                elif dec.kind == "CHARGE":
                    akind = "CHARGE"
                    sname = ""
                    is_awake = False
                else:
                    ex_choice = int(dec.ex_choices.get(sl, 0) or 0)
                    eu = ex_used.get(sl)
                    if eu:
                        akind = "EX2" if eu.get("ex_index") == 2 else "EX1"
                        sname = str(eu.get("skill_name") or "")
                        is_awake = bool(eu.get("is_awakening_skill", False))
                    elif ex_choice in (1, 2) and not s.unit_states_before:
                        # Fallback only when StepLog was produced with record_details=False
                        akind = f"EX{ex_choice}"
                        sname = str(dec.ex_skill_names.get(sl, "") or "")
                        is_awake = False
                    else:
                        akind = "NORMAL"
                        sname = ""
                        is_awake = False

                ri = ret_info.get(sl)
                if ri:
                    rc = int(ri["ct"])
                    r_min = int(ri["min_ct"])
                    r_max = int(ri["max_ct"])
                    is_locked = bool(ri["locked"])
                else:
                    rc = s.return_cts.get(sl)
                    r_min = rc
                    r_max = rc
                    is_locked = bool(
                        dec.kind == "CHARGE"
                        or (u_obj and (u_obj.fastest_ct_lock or u_obj.min_wt >= u_obj.max_wt))
                        or (rc is not None and rc == 1)
                    )

                cell = CtCell(
                    slot=sl,
                    unit_name=uname,
                    acted=True,
                    is_leader=is_ldr,
                    action_kind=akind,
                    skill_name=sname,
                    is_awakening_skill=is_awake,
                    is_ex2plus_ready=aw_now,
                    entered_ex2plus=entered_now,
                    spec_gauge=sg_now,
                    spec_gauge_max=sg_max,
                    return_ct=rc,
                    return_ct_min=r_min,
                    return_ct_max=r_max,
                    is_ct_locked=is_locked,
                    unit_damage=dmg_by_slot.get(sl, 0),
                )
                prev_awake_by_slot[sl] = False if is_awake else aw_now
            else:
                if not ub:
                    cell = CtCell(slot=sl, unit_name=uname, acted=False, idle_status="")
                elif ub.get("dead", False):
                    cell = CtCell(slot=sl, unit_name=uname, acted=False, idle_status="dead")
                elif ub.get("is_stun", False):
                    cell = CtCell(
                        slot=sl,
                        unit_name=uname,
                        acted=False,
                        idle_status="stun",
                        stun_ct=int(ub.get("stun_wt", 0) or 0),
                        idle_ct_pos=int(ub.get("ct_pos", 0) or 0),
                    )
                elif ub.get("is_charge", False):
                    cell = CtCell(
                        slot=sl,
                        unit_name=uname,
                        acted=False,
                        idle_status="charge",
                        idle_ct_pos=int(ub.get("ct_pos", 0) or 0),
                    )
                elif ub.get("is_waiting_unison", False):
                    cell = CtCell(slot=sl, unit_name=uname, acted=False, idle_status="wait", idle_ct_pos=0)
                else:
                    cell = CtCell(
                        slot=sl,
                        unit_name=uname,
                        acted=False,
                        idle_status="moving",
                        idle_ct_pos=int(ub.get("ct_pos", 0) or 0),
                    )
                cell.is_ex2plus_ready = aw_now and cell.idle_status != "dead"
                cell.entered_ex2plus = entered_now and cell.idle_status != "dead"
                cell.spec_gauge = sg_now
                cell.spec_gauge_max = sg_max
                prev_awake_by_slot[sl] = aw_now
            cell.display = format_ct_cell(cell)
            cells.append(cell)

        if dec.kind in ("CHARGE", "UNISON_WAIT"):
            target_label = "—"
        else:
            target_label = f"T{dec.target_slot + 1}(晕)" if s.target_stunned else f"T{dec.target_slot + 1}"

        seg_dicts = [
            {
                "hit_kind": sg.hit_kind,
                "attacker": sg.attacker_name,
                "target_slot": sg.target_slot,
                "damage": int(sg.damage),
                "rush": int(sg.rush),
                "stunned": bool(sg.target_stunned),
                "brackets": dict(sg.brackets),
            }
            for sg in s.segments
        ]
        buff_dicts = {
            str(slot): [{"type": bt, "val": round(bv, 2), "rem_ct": bct} for bt, bv, bct in blist if 0 < bct < 900]
            for slot, blist in (s.active_buffs_summary or {}).items()
        }
        buff_dicts = {k: v for k, v in buff_dicts.items() if v}

        rows.append(
            CtRow(
                step=step_idx,
                wave=int(s.wave),
                ct=int(s.ct),
                sub_beat=0,
                ct_label=str(s.ct),
                kind=dec.kind,
                leader_slot=int(dec.leader_slot),
                actor_slots=sorted(actor_set),
                cells=cells,
                sisters=list(s.sister_names),
                target_slot=int(dec.target_slot),
                target_label=target_label,
                ex_before=int(s.ex_before),
                ex_after=int(s.ex_after),
                ex_overflow=int(s.ex_overflow),
                rush_before=int(s.rush_before),
                rush_after=int(s.rush_after),
                turn_damage=int(s.damage_dealt),
                stun_broken=bool(s.stun_broken),
                pulled_to_1ct=bool(s.pulled_to_1ct),
                ex2plus_entered_names=entered_names,
                note=str(dec.note or ""),
                segments=seg_dicts,
                active_buffs=buff_dicts,
                return_cts={str(k): int(v) for k, v in (s.return_cts or {}).items()},
            )
        )

    _assign_sub_beats(rows)
    return unit_names, rows


def _row_tactical_signature(row: CtRow) -> tuple:
    ex_sig = tuple(
        (c.slot, c.action_kind)
        for c in row.cells
        if c.acted
    )
    return (row.wave, row.ct, row.kind, row.leader_slot, ex_sig)


def _compact_row_action(row: CtRow) -> str:
    acted_parts = []
    for c in row.cells:
        if not c.acted:
            continue
        pref = "[L]" if c.is_leader else ""
        if c.action_kind == "WAIT":
            acted_parts.append(f"{pref}{c.unit_name}等Unison")
        elif c.action_kind == "CHARGE":
            acted_parts.append(f"{pref}{c.unit_name}蓄力")
        elif c.action_kind in ("EX1", "EX2"):
            bolt = "⚡" if c.is_awakening_skill else ""
            acted_parts.append(f"{pref}{c.unit_name}{c.action_kind}{bolt}")
        else:
            acted_parts.append(f"{pref}{c.unit_name}普攻")
    return " + ".join(acted_parts) if acted_parts else row.kind


def find_first_divergence(
    actual_rows: List[CtRow],
    optimal_rows: List[CtRow],
) -> Optional[FirstDivergence]:
    """Find the first beat where Actual and Optimal diverge and explain the exact tactical difference."""
    n = max(len(actual_rows), len(optimal_rows))
    for i in range(n):
        a = actual_rows[i] if i < len(actual_rows) else None
        o = optimal_rows[i] if i < len(optimal_rows) else None
        if a is None or o is None:
            ref_ct = o.ct if o else (a.ct if a else 0)
            ref_w = o.wave if o else (a.wave if a else 1)
            reason = (
                f"CT {ref_ct}：最优解继续延长循环至更多拍"
                if a is None
                else f"CT {ref_ct}：最优解已提前结束/收尾"
            )
            return FirstDivergence(
                step=i + 1,
                ct=ref_ct,
                wave=ref_w,
                actual_ct_label=a.ct_label if a else "—",
                optimal_ct_label=o.ct_label if o else "—",
                actual_summary=_compact_row_action(a) if a else "—",
                optimal_summary=_compact_row_action(o) if o else "—",
                reason=reason,
            )
        if _row_tactical_signature(a) != _row_tactical_signature(o):
            reasons: List[str] = []
            if a.ct != o.ct:
                reasons.append(f"出手时机变化（实战 CT {a.ct} vs 最优 CT {o.ct}）")
            if a.kind != o.kind:
                kind_zh = {"ATTACK": "进攻", "CHARGE": "蓄力", "UNISON_WAIT": "等Unison"}
                reasons.append(f"指令切换（{kind_zh.get(a.kind, a.kind)} → {kind_zh.get(o.kind, o.kind)}）")
            if a.leader_slot != o.leader_slot and a.kind == "ATTACK" and o.kind == "ATTACK":
                o_ldr = o.cells[o.leader_slot].unit_name if o.leader_slot < len(o.cells) else f"S{o.leader_slot}"
                reasons.append(f"改由 {o_ldr} 做队长")
            a_map = {c.slot: c for c in a.cells if c.acted}
            o_map = {c.slot: c for c in o.cells if c.acted}
            for sl in sorted(set(a_map.keys()) | set(o_map.keys())):
                ac = a_map.get(sl)
                oc = o_map.get(sl)
                if ac and oc and ac.action_kind != oc.action_kind:
                    reasons.append(f"{oc.unit_name} 由 {ac.action_kind} 改放 {oc.action_kind}")
                elif oc and not ac:
                    reasons.append(f"新增 {oc.unit_name} 参与 ({oc.action_kind})")
                elif ac and not oc:
                    reasons.append(f"{ac.unit_name} 本拍未参与")
            if not reasons:
                reasons.append("操作组合微调")
            return FirstDivergence(
                step=i + 1,
                ct=o.ct,
                wave=o.wave,
                actual_ct_label=a.ct_label,
                optimal_ct_label=o.ct_label,
                actual_summary=_compact_row_action(a),
                optimal_summary=_compact_row_action(o),
                reason=f"CT {o.ct}：" + "；".join(reasons[:4]),
            )
    return None


def build_confidence_gate(calibration: dict) -> ConfidenceGate:
    """Bind Table B confidence level directly to calibration error, CT drift, and unmodeled opcodes."""
    dmg_err = float(calibration.get("total_dmg_rel_err", 0.0) or 0.0)
    dmg_err_pct = round(dmg_err * 100.0, 2)
    ct_mis = int(calibration.get("ct_mismatch_count", 0) or 0)
    unmodeled = list(calibration.get("unmodeled_effects", []) or [])
    u_cnt = len(unmodeled)

    if dmg_err < 0.01 and ct_mis == 0 and u_cnt == 0:
        return ConfidenceGate(
            level="high",
            badge="高置信度（L1 通过，可直接照抄）",
            dmg_err_pct=dmg_err_pct,
            ct_mismatch=ct_mis,
            unmodeled_count=u_cnt,
            unmodeled_effects=unmodeled,
            message=f"前向模拟总伤误差 {dmg_err_pct:.2f}% (<1%)，CT 偏差 0，未建模词条 0，表 B 可直接作为实机排轴参考。",
        )
    if dmg_err <= 0.05 and ct_mis == 0 and u_cnt == 0:
        return ConfidenceGate(
            level="medium",
            badge="中置信度（建议核对首分叉后几拍）",
            dmg_err_pct=dmg_err_pct,
            ct_mismatch=ct_mis,
            unmodeled_count=u_cnt,
            unmodeled_effects=unmodeled,
            message=f"前向模拟总伤误差 {dmg_err_pct:.2f}% (1%–5%)，CT 偏差 0，未建模词条 0；建议优先对照首分叉后的关键几拍与最小改动建议。",
        )
    parts = []
    if dmg_err > 0.05:
        parts.append(f"总伤误差 {dmg_err_pct:.2f}% (>5%)")
    if ct_mis > 0:
        parts.append(f"CT 偏差 {ct_mis} 处")
    if u_cnt > 0:
        parts.append(f"存在 {u_cnt} 条未建模技能词条")
    detail = "、".join(parts) if parts else f"总伤误差 {dmg_err_pct:.2f}%"
    return ConfidenceGate(
        level="low",
        badge="低置信度警告（存在未建模词条或误差偏大，仅供参考）",
        dmg_err_pct=dmg_err_pct,
        ct_mismatch=ct_mis,
        unmodeled_count=u_cnt,
        unmodeled_effects=unmodeled,
        message=f"当前校准检出 {detail}；表 B 仍可作方向参考（CT 序列若 0 偏差则行动节奏可靠），建议优先参考「最小改动 Top-3」并补齐残差词条。",
    )


def _clone_decision(
    dec: ActionDecision,
    *,
    leader_slot: Optional[int] = None,
    ex_choices: Optional[Dict[int, int]] = None,
    sister_triggers: Optional[List[int]] = None,
    hold_sisters: Optional[bool] = None,
    strip_recorded_skill_for_slot: Optional[int] = None,
    keep_recorded_return: bool = True,
) -> ActionDecision:
    sk_ids = dict(dec.ex_skill_ids)
    sk_names = dict(dec.ex_skill_names)
    sk_costs = dict(dec.ex_costs)
    if strip_recorded_skill_for_slot is not None:
        sk_ids.pop(strip_recorded_skill_for_slot, None)
        sk_names.pop(strip_recorded_skill_for_slot, None)
        sk_costs.pop(strip_recorded_skill_for_slot, None)
    return ActionDecision(
        ct=dec.ct,
        kind=dec.kind,
        leader_slot=dec.leader_slot if leader_slot is None else leader_slot,
        target_slot=dec.target_slot,
        ex_choices=dict(dec.ex_choices) if ex_choices is None else dict(ex_choices),
        note=dec.note,
        ex_skill_ids=sk_ids,
        ex_skill_names=sk_names,
        ex_costs=sk_costs,
        recorded_return_cts=dict(dec.recorded_return_cts) if keep_recorded_return else {},
        logged_actors=list(dec.logged_actors),
        sister_triggers=list(dec.sister_triggers) if sister_triggers is None else list(sister_triggers),
        hold_sisters=dec.hold_sisters if hold_sisters is None else hold_sisters,
    )


def compute_minimal_edits(
    initial_state: BattleState,
    actual_decisions: List[ActionDecision],
    actual_replay: BattleState,
    recorded_base_cts: Optional[List[int]] = None,
    base_ct_mode: str = "avg",
    recorded_return_cts: Optional[List[int]] = None,
    recorded_enemy_return_cts: Optional[List[int]] = None,
    objective: str = "total_war",
    top_k: int = 3,
) -> List[MinimalEdit]:
    """
    Lightweight counterfactual 1-step scan along actual_decisions:
    At each decision beat, try changing ONLY ONE thing (swap leader, swap EX1<->EX2/Normal, or toggle Sister)
    while keeping all subsequent steps aligned to the actual strategy, returning Top-K highest marginal gains.
    """
    if not actual_decisions:
        return []

    base_dmg = int(actual_replay.total_player_damage)
    base_score = float(actual_replay.total_war_score())
    unit_names = {u.slot: u.name for u in initial_state.allies}

    prefix_state = initial_state.clone()
    step_until_player_decision(
        prefix_state,
        base_ct_mode=base_ct_mode,
        recorded_enemy_return_cts=recorded_enemy_return_cts,
    )

    candidates: List[Tuple[tuple, MinimalEdit, BattleState, ActionDecision, int]] = []

    def _rollout_from(
        pre_st: BattleState,
        mod_dec: ActionDecision,
        step_idx: int,
        keep_tail_ret: bool = True,
    ) -> BattleState:
        sim = pre_st.clone()
        apply_player_decision(
            sim,
            mod_dec,
            recorded_base_cts=recorded_base_cts,
            base_ct_mode=base_ct_mode,
            recorded_return_cts=recorded_return_cts if keep_tail_ret else None,
            record_details=False,
        )
        step_until_player_decision(
            sim,
            base_ct_mode=base_ct_mode,
            recorded_enemy_return_cts=recorded_enemy_return_cts,
        )
        for tail_dec in actual_decisions[step_idx + 1:]:
            if sim.done:
                break
            clean_tail = _clone_decision(tail_dec, keep_recorded_return=keep_tail_ret)
            clean_tail.ex_skill_ids.clear()
            clean_tail.ex_skill_names.clear()
            clean_tail.ex_costs.clear()
            apply_player_decision(
                sim,
                clean_tail,
                recorded_base_cts=recorded_base_cts,
                base_ct_mode=base_ct_mode,
                recorded_return_cts=recorded_return_cts if keep_tail_ret else None,
                record_details=False,
            )
            step_until_player_decision(
                sim,
                base_ct_mode=base_ct_mode,
                recorded_enemy_return_cts=recorded_enemy_return_cts,
            )
        return sim

    def _audit_tail_mismatches(
        pre_st: BattleState,
        mod_dec: ActionDecision,
        step_idx: int,
        keep_tail_ret: bool = True,
    ) -> Tuple[int, int, List[int], str]:
        """Replay the picked counterfactual edit with record_details=True to detect EX skips & tail CT/arrival drift."""
        sim = pre_st.clone()
        skipped_ex_steps = 0
        ct_drift_steps = 0
        affected_cts: List[int] = []

        def _mark_ct(ct_val: int) -> None:
            if ct_val not in affected_cts:
                affected_cts.append(ct_val)

        # Audit edited step itself (e.g. EX shortage on the edited beat)
        apply_player_decision(
            sim,
            mod_dec,
            recorded_base_cts=recorded_base_cts,
            base_ct_mode=base_ct_mode,
            recorded_return_cts=recorded_return_cts if keep_tail_ret else None,
            record_details=True,
        )
        if sim.history:
            h0 = sim.history[-1]
            want0 = {sl: int(v) for sl, v in (mod_dec.ex_choices or {}).items() if int(v) in (1, 2)}
            fired0 = {sl: int(info["ex_index"]) for sl, info in (h0.ex_skills_used or {}).items()}
            if any(fired0.get(sl) != ex_i for sl, ex_i in want0.items()):
                skipped_ex_steps += 1
                _mark_ct(int(h0.ct))

        step_until_player_decision(
            sim,
            base_ct_mode=base_ct_mode,
            recorded_enemy_return_cts=recorded_enemy_return_cts,
        )

        # Audit every subsequent reused actual tail step
        for tail_dec in actual_decisions[step_idx + 1:]:
            if sim.done:
                ct_drift_steps += 1
                _mark_ct(int(tail_dec.ct))
                continue
            arrived_slots = {u.slot for u in sim.arrived_allies()}
            want_t = {sl: int(v) for sl, v in (tail_dec.ex_choices or {}).items() if int(v) in (1, 2)}
            ct_drifted = bool(
                (tail_dec.ct > 0 and sim.ct != tail_dec.ct)
                or (tail_dec.kind == "ATTACK" and any(sl not in arrived_slots for sl in want_t))
            )
            if ct_drifted:
                ct_drift_steps += 1
                _mark_ct(int(sim.ct if sim.ct > 0 else tail_dec.ct))

            clean_tail = _clone_decision(tail_dec, keep_recorded_return=keep_tail_ret)
            clean_tail.ex_skill_ids.clear()
            clean_tail.ex_skill_names.clear()
            clean_tail.ex_costs.clear()
            apply_player_decision(
                sim,
                clean_tail,
                recorded_base_cts=recorded_base_cts,
                base_ct_mode=base_ct_mode,
                recorded_return_cts=recorded_return_cts if keep_tail_ret else None,
                record_details=True,
            )
            if sim.history:
                ht = sim.history[-1]
                fired_t = {sl: int(info["ex_index"]) for sl, info in (ht.ex_skills_used or {}).items()}
                if any(fired_t.get(sl) != ex_i for sl, ex_i in want_t.items()):
                    skipped_ex_steps += 1
                    _mark_ct(int(ht.ct))
            step_until_player_decision(
                sim,
                base_ct_mode=base_ct_mode,
                recorded_enemy_return_cts=recorded_enemy_return_cts,
            )

        affected_cts.sort()
        if skipped_ex_steps == 0 and ct_drift_steps == 0:
            return 0, 0, [], ""
        parts = []
        if skipped_ex_steps > 0:
            parts.append(f"{skipped_ex_steps} 拍 EX 降级/跳过")
        if ct_drift_steps > 0:
            parts.append(f"{ct_drift_steps} 拍到线/CT 偏移")
        ct_preview = ", ".join(f"CT {c}" for c in affected_cts[:4]) + (" 等" if len(affected_cts) > 4 else "")
        warn = f"连带影响 {'、'.join(parts)}（{ct_preview}）"
        return skipped_ex_steps, ct_drift_steps, affected_cts, warn

    ex_lbl = {0: "普攻", 1: "EX1", 2: "EX2"}

    for idx, dec in enumerate(actual_decisions):
        if prefix_state.done:
            break
        arrived = prefix_state.arrived_allies()
        cur_ct = int(prefix_state.ct)
        cur_wave = int(prefix_state.wave)

        if dec.kind == "ATTACK" and arrived:
            # 1. Leader swap among arrived allies in Unison
            if len(arrived) >= 2:
                old_ldr_name = unit_names.get(dec.leader_slot, f"S{dec.leader_slot + 1}")
                for u in arrived:
                    if u.slot == dec.leader_slot:
                        continue
                    mod = _clone_decision(dec, leader_slot=u.slot)
                    sim = _rollout_from(prefix_state, mod, idx, keep_tail_ret=True)
                    dg = int(sim.total_player_damage) - base_dmg
                    sg = round(float(sim.total_war_score()) - base_score, 2)
                    if dg > 0 or sg > 0:
                        desc = f"仅在 CT {cur_ct} 把队长从 {old_ldr_name} 改为 {u.name}"
                        rank_key = (dg, sg) if initial_state.infinite_hp else (sg, dg)
                        candidates.append(
                            (
                                rank_key,
                                MinimalEdit(
                                    rank=0,
                                    step=idx + 1,
                                    ct=cur_ct,
                                    wave=cur_wave,
                                    edit_type="LEADER_SWAP",
                                    description=desc,
                                    damage_gain=dg,
                                    score_gain=sg,
                                    new_total_damage=int(sim.total_player_damage),
                                    new_total_war_score=round(float(sim.total_war_score()), 2),
                                ),
                                prefix_state.clone(),
                                mod,
                                idx,
                            )
                        )

            # 2. Single-actor EX swap (Normal / EX1 / EX2)
            for u in arrived:
                old_ex = int(dec.ex_choices.get(u.slot, 0) or 0)
                act_sk = u.active_ex_skills()
                for new_ex in (0, 1, 2):
                    if new_ex == old_ex:
                        continue
                    if new_ex == 1 and len(act_sk) < 1:
                        continue
                    if new_ex == 2 and len(act_sk) < 2:
                        continue
                    new_choices = dict(dec.ex_choices)
                    new_choices[u.slot] = new_ex
                    mod = _clone_decision(
                        dec,
                        ex_choices=new_choices,
                        strip_recorded_skill_for_slot=u.slot,
                        keep_recorded_return=True,
                    )
                    sim = _rollout_from(prefix_state, mod, idx, keep_tail_ret=True)
                    dg = int(sim.total_player_damage) - base_dmg
                    sg = round(float(sim.total_war_score()) - base_score, 2)
                    if dg > 0 or sg > 0:
                        desc = f"仅在 CT {cur_ct} 把 {u.name} 从 {ex_lbl[old_ex]} 改为 {ex_lbl[new_ex]}"
                        rank_key = (dg, sg) if initial_state.infinite_hp else (sg, dg)
                        candidates.append(
                            (
                                rank_key,
                                MinimalEdit(
                                    rank=0,
                                    step=idx + 1,
                                    ct=cur_ct,
                                    wave=cur_wave,
                                    edit_type="EX_CHANGE",
                                    description=desc,
                                    damage_gain=dg,
                                    score_gain=sg,
                                    new_total_damage=int(sim.total_player_damage),
                                    new_total_war_score=round(float(sim.total_war_score()), 2),
                                ),
                                prefix_state.clone(),
                                mod,
                                idx,
                            )
                        )

            # 3. Sister trigger timing toggle (if Sister fired here, test delaying; if ready & unfired, test firing)
            if prefix_state.sisters:
                if dec.sister_triggers and idx + 1 < len(actual_decisions):
                    mod = _clone_decision(dec, sister_triggers=[], hold_sisters=True)
                    sim = _rollout_from(prefix_state, mod, idx, keep_tail_ret=True)
                    dg = int(sim.total_player_damage) - base_dmg
                    sg = round(float(sim.total_war_score()) - base_score, 2)
                    if dg > 0 or sg > 0:
                        desc = f"仅在 CT {cur_ct} 延后本次 Sister 发动"
                        rank_key = (dg, sg) if initial_state.infinite_hp else (sg, dg)
                        candidates.append(
                            (
                                rank_key,
                                MinimalEdit(
                                    rank=0,
                                    step=idx + 1,
                                    ct=cur_ct,
                                    wave=cur_wave,
                                    edit_type="SISTER_TOGGLE",
                                    description=desc,
                                    damage_gain=dg,
                                    score_gain=sg,
                                    new_total_damage=int(sim.total_player_damage),
                                    new_total_war_score=round(float(sim.total_war_score()), 2),
                                ),
                                prefix_state.clone(),
                                mod,
                                idx,
                            )
                        )
                elif not dec.sister_triggers:
                    ready = [s for s in prefix_state.sisters if s.gauge_max > 0 and s.gauge_now >= s.gauge_max and s.skills]
                    if ready:
                        mod = _clone_decision(dec, sister_triggers=[ready[0].slot], hold_sisters=False)
                        sim = _rollout_from(prefix_state, mod, idx, keep_tail_ret=True)
                        dg = int(sim.total_player_damage) - base_dmg
                        sg = round(float(sim.total_war_score()) - base_score, 2)
                        if dg > 0 or sg > 0:
                            desc = f"仅在 CT {cur_ct} 提前发动 Sister ({ready[0].name})"
                            rank_key = (dg, sg) if initial_state.infinite_hp else (sg, dg)
                            candidates.append(
                                (
                                    rank_key,
                                    MinimalEdit(
                                        rank=0,
                                        step=idx + 1,
                                        ct=cur_ct,
                                        wave=cur_wave,
                                        edit_type="SISTER_TOGGLE",
                                        description=desc,
                                        damage_gain=dg,
                                        score_gain=sg,
                                        new_total_damage=int(sim.total_player_damage),
                                        new_total_war_score=round(float(sim.total_war_score()), 2),
                                    ),
                                    prefix_state.clone(),
                                    mod,
                                    idx,
                                )
                            )

        # Advance prefix_state along actual trajectory
        apply_player_decision(
            prefix_state,
            dec,
            recorded_base_cts=recorded_base_cts,
            base_ct_mode=base_ct_mode,
            recorded_return_cts=recorded_return_cts,
            record_details=False,
        )
        step_until_player_decision(
            prefix_state,
            base_ct_mode=base_ct_mode,
            recorded_enemy_return_cts=recorded_enemy_return_cts,
        )

    candidates.sort(key=lambda item: item[0], reverse=True)
    picked: List[MinimalEdit] = []
    seen_keys = set()
    for _rk, ed, pre_st_snap, mod_dec, step_i in candidates:
        dedup = (ed.ct, ed.edit_type)
        if dedup in seen_keys:
            continue
        seen_keys.add(dedup)
        sk_ex, ct_dr, aff_cts, twarn = _audit_tail_mismatches(pre_st_snap, mod_dec, step_i, keep_tail_ret=True)
        ed.tail_skipped_ex_steps = sk_ex
        ed.tail_ct_drift_steps = ct_dr
        ed.tail_affected_cts = aff_cts
        ed.tail_warning = twarn
        ed.rank = len(picked) + 1
        picked.append(ed)
        if len(picked) >= top_k:
            break
    return picked


def render_ct_table_markdown(
    rows: List[CtRow],
    unit_names: List[str],
    highlight_ct: Optional[int] = None,
) -> str:
    """Render a clean Markdown per-CT 5-character table sharing the Single Table Model."""
    header_cols = ["CT"] + list(unit_names) + ["Sister", "目标", "EX (前→后)", "RUSH", "当拍伤害"]
    align_cols = ["---:"] + [":---"] * len(unit_names) + [":---", ":---", ":---:", ":---:", "---:"]
    lines = [
        "| " + " | ".join(header_cols) + " |",
        "| " + " | ".join(align_cols) + " |",
    ]
    prev_wave: Optional[int] = None
    col_count = len(header_cols)
    for r in rows:
        if prev_wave is not None and r.wave != prev_wave:
            sep_cells = [f"**=== Wave {r.wave} ===**"] + [""] * (col_count - 1)
            lines.append("| " + " | ".join(sep_cells) + " |")
        prev_wave = r.wave

        ct_txt = f"**{r.ct_label} ⚡**" if (highlight_ct is not None and r.ct == highlight_ct) else r.ct_label
        unit_cells = [c.display or format_ct_cell(c) for c in r.cells]
        while len(unit_cells) < len(unit_names):
            unit_cells.append("—")
        sis_txt = ", ".join(r.sisters) if r.sisters else "—"
        ex_txt = f"{r.ex_before}→{r.ex_after}" + (f" ⚠+{r.ex_overflow}" if r.ex_overflow > 0 else "")
        rush_txt = f"{r.rush_before}→{r.rush_after}"
        badges = []
        if r.stun_broken:
            badges.append("★破晕")
        if r.pulled_to_1ct:
            badges.append("🔗1CT")
        dmg_txt = fmt_damage_short(r.turn_damage) + (" " + " ".join(badges) if badges else "")
        row_vals = [ct_txt] + unit_cells[: len(unit_names)] + [sis_txt, r.target_label, ex_txt, rush_txt, dmg_txt]
        lines.append("| " + " | ".join(row_vals) + " |")
    return "\n".join(lines)


def render_compact_chart(rows: List[CtRow]) -> str:
    """Render 1-line-per-beat ultra-compact copy-paste chart for quick in-game reference."""
    lines: List[str] = []
    prev_wave: Optional[int] = None
    for r in rows:
        if prev_wave is not None and r.wave != prev_wave:
            lines.append(f"=== Wave {r.wave} ===")
        prev_wave = r.wave
        ct_pad = f"CT {r.ct_label:>4}" if "." in r.ct_label else f"CT {r.ct:02d}"
        act_txt = _compact_row_action(r)
        tgt_part = f" → {r.target_label}" if r.target_label and r.target_label != "—" else ""
        sis_part = ", ".join(r.sisters) if r.sisters else "—"
        tags = []
        if r.stun_broken:
            tags.append("★破晕")
        if r.ex_overflow > 0:
            tags.append(f"⚠EX+{r.ex_overflow}")
        if r.pulled_to_1ct:
            tags.append("🔗1CT")
        tag_str = (" | " + " ".join(tags)) if tags else ""
        lines.append(f"{ct_pad} | {act_txt}{tgt_part} | Sister: {sis_part}{tag_str}")
    return "\n".join(lines)


def build_ex2plus_timeline(
    rows: List[CtRow],
    unit_names: List[str],
    max_ct: int = 30,
) -> dict:
    """Summarize exact EX2+ (awakening/specific skill) entry & release cycles per character."""
    cycles: List[dict] = []
    open_cycle: Dict[int, dict] = {}

    for r in rows:
        for c in r.cells:
            sl = c.slot
            if c.entered_ex2plus:
                if sl in open_cycle:
                    prev = open_cycle.pop(sl)
                    prev["hold_cts"] = max(0, r.ct - int(prev["enter_ct"]))
                    prev["status"] = "已覆盖"
                    cycles.append(prev)
                open_cycle[sl] = {
                    "slot": sl,
                    "unit_name": c.unit_name,
                    "enter_ct": r.ct,
                    "enter_ct_label": r.ct_label,
                    "cast_ct": None,
                    "cast_ct_label": None,
                    "skill_name": "",
                    "hold_cts": None,
                    "status": "未释放",
                }
            if c.acted and c.is_awakening_skill:
                if sl in open_cycle:
                    cyc = open_cycle.pop(sl)
                    cyc["cast_ct"] = r.ct
                    cyc["cast_ct_label"] = r.ct_label
                    cyc["skill_name"] = c.skill_name
                    cyc["hold_cts"] = max(0, r.ct - int(cyc["enter_ct"]))
                    cyc["status"] = "已释放"
                    cycles.append(cyc)
                else:
                    cycles.append(
                        {
                            "slot": sl,
                            "unit_name": c.unit_name,
                            "enter_ct": None,
                            "enter_ct_label": "—",
                            "cast_ct": r.ct,
                            "cast_ct_label": r.ct_label,
                            "skill_name": c.skill_name,
                            "hold_cts": None,
                            "status": "已释放",
                        }
                    )

    for sl, cyc in sorted(open_cycle.items()):
        cyc["hold_cts"] = max(0, max_ct - int(cyc["enter_ct"]))
        cyc["status"] = "未释放"
        cycles.append(cyc)

    cycles.sort(key=lambda x: (x["enter_ct"] if x["enter_ct"] is not None else (x["cast_ct"] or 0), x["slot"]))

    per_unit: List[dict] = []
    for sl, uname in enumerate(unit_names):
        uc = [c for c in cycles if c["slot"] == sl]
        enter_cts = [c["enter_ct"] for c in uc if c["enter_ct"] is not None]
        cast_cts = [c["cast_ct"] for c in uc if c["cast_ct"] is not None]
        unspent = sum(1 for c in uc if c["status"] == "未释放")
        parts: List[str] = []
        for c in uc:
            if c["enter_ct"] is not None and c["cast_ct"] is not None:
                parts.append(f"CT{c['enter_ct']}进→CT{c['cast_ct']}放")
            elif c["enter_ct"] is not None:
                parts.append(f"CT{c['enter_ct']}进→未释放")
            elif c["cast_ct"] is not None:
                parts.append(f"CT{c['cast_ct']}放")
        per_unit.append(
            {
                "slot": sl,
                "unit_name": uname,
                "entries": len(enter_cts),
                "casts": len(cast_cts),
                "unspent": unspent,
                "enter_cts": enter_cts,
                "cast_cts": cast_cts,
                "summary": ", ".join(parts) if parts else "—",
            }
        )

    return {
        "total_entries": sum(u["entries"] for u in per_unit),
        "total_casts": sum(u["casts"] for u in per_unit),
        "total_unspent": sum(u["unspent"] for u in per_unit),
        "per_unit": per_unit,
        "cycles": cycles,
    }


def export_ct_table_csv(rows: List[CtRow], unit_names: List[str], csv_path: str) -> None:
    """Export per-CT 5-character table as UTF-8 with BOM CSV (opens cleanly in Excel without garbled CJK)."""
    headers = ["Wave", "CT", "指令"] + list(unit_names) + ["进EX2+", "Sister", "目标", "EX前", "EX后", "EX溢出", "RUSH前", "RUSH后", "当拍伤害", "角标"]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        for r in rows:
            unit_cells = [c.display or format_ct_cell(c) for c in r.cells]
            while len(unit_cells) < len(unit_names):
                unit_cells.append("—")
            badges = []
            if r.stun_broken:
                badges.append("★破晕")
            if r.ex_overflow > 0:
                badges.append(f"⚠EX+{r.ex_overflow}")
            if r.pulled_to_1ct:
                badges.append("🔗1CT")
            w.writerow(
                [r.wave, r.ct_label, r.kind]
                + unit_cells[: len(unit_names)]
                + [
                    ", ".join(r.ex2plus_entered_names) if r.ex2plus_entered_names else "—",
                    ", ".join(r.sisters) if r.sisters else "—",
                    r.target_label,
                    r.ex_before,
                    r.ex_after,
                    r.ex_overflow,
                    r.rush_before,
                    r.rush_after,
                    r.turn_damage,
                    " ".join(badges),
                ]
            )


def build_ct_comparison_bundle(
    events: List[dict],
    initial_state: BattleState,
    actual_decisions: List[ActionDecision],
    actual_replay: BattleState,
    optimal_state: BattleState,
    calibration: dict,
    robustness: Optional[dict] = None,
    recorded_base_cts: Optional[List[int]] = None,
    base_ct_mode: str = "avg",
    recorded_return_cts: Optional[List[int]] = None,
    recorded_enemy_return_cts: Optional[List[int]] = None,
    objective: str = "total_war",
    optimal_truncated_at_ct: Optional[int] = None,
    pin_until_ct: int = 0,
    mode: str = "greedy",
    force_min_ct: bool = False,
    run_minimal_edits: bool = True,
) -> CtComparisonBundle:
    """Assemble the complete WP-5 Single Table Model bundle for Markdown, JSON, HTML, and CSV outputs."""
    unit_names, actual_rows = build_actual_ct_table(events)
    _, optimal_rows = build_optimal_ct_table(optimal_state, unit_names_override=unit_names)
    first_div = find_first_divergence(actual_rows, optimal_rows)
    gate = build_confidence_gate(calibration)
    edits = (
        compute_minimal_edits(
            initial_state=initial_state,
            actual_decisions=actual_decisions,
            actual_replay=actual_replay,
            recorded_base_cts=recorded_base_cts,
            base_ct_mode=base_ct_mode,
            recorded_return_cts=recorded_return_cts,
            recorded_enemy_return_cts=recorded_enemy_return_cts,
            objective=objective,
            top_k=3,
        )
        if run_minimal_edits
        else []
    )
    max_ct = max(
        int(initial_state.max_ct or 30),
        max((r.ct for r in actual_rows), default=0),
        max((r.ct for r in optimal_rows), default=0),
    )
    ex2plus_timeline = {
        "actual": build_ex2plus_timeline(actual_rows, unit_names, max_ct=max_ct),
        "optimal": build_ex2plus_timeline(optimal_rows, unit_names, max_ct=max_ct),
    }
    return CtComparisonBundle(
        unit_names=unit_names,
        max_ct=max_ct,
        actual_total_damage=sum(r.turn_damage for r in actual_rows),
        optimal_total_damage=sum(r.turn_damage for r in optimal_rows),
        actual_rows=actual_rows,
        optimal_rows=optimal_rows,
        first_divergence=first_div,
        confidence_gate=gate,
        minimal_edits=edits,
        optimal_truncated_at_ct=optimal_truncated_at_ct,
        pin_until_ct=pin_until_ct,
        mode=mode,
        force_min_ct=force_min_ct,
        robustness=robustness,
        ex2plus_timeline=ex2plus_timeline,
        compact_actual_text=render_compact_chart(actual_rows),
        compact_optimal_text=render_compact_chart(optimal_rows),
    )
