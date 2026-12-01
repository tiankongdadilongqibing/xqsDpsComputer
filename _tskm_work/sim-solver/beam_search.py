"""
180-CT Beam Search optimal strategy solver for Twinkle Star Knights.
Supports:
  - Three optimization objectives: total_war | max_damage | fastest_clear
  - Full Unison leader candidate enumeration (all arrived allies)
  - 1CT loop continuity heuristic & EX overflow penalty
  - Optional time_budget_ms and horizon_ct for sub-400ms live advisor (WP-3)
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from engine import (
    ActionDecision,
    BattleState,
    apply_player_decision,
    step_until_player_decision,
)


@dataclass
class BeamSearchResult:
    objective: str
    beam_width: int
    explored_nodes: int
    elapsed_ms: float
    best_state: BattleState
    top_candidates: List[BattleState]
    tt_pruned: int = 0


def evaluate_state(state: BattleState, objective: str) -> float:
    """Heuristic + terminal evaluation score for Beam Search pruning."""
    rem_ct = max(0, state.max_ct - state.ct)
    win_bonus = 5_000_000.0 if state.result == "WIN" else 0.0
    lose_penalty = -10_000_000.0 if state.result == "LOSE" else 0.0
    hp_progress = 1.0 - (state.enemy_hp / max(1, state.enemy_max_hp))

    # 1CT loop continuity heuristic: reward allies positioned at 1 CT or with strong CT reduction
    alive_allies = state.alive_allies()
    one_ct_ready = sum(1 for u in alive_allies if not u.is_stun and u.ct_pos == 1)
    ct_red_bonus = sum(max(0.0, u.ct_reduction_pct()) for u in alive_allies) * 25.0
    loop_bonus = one_ct_ready * 1800.0 + ct_red_bonus
    ex_overflow_penalty = state.total_ex_overflow * 18.0

    if objective == "fastest_clear":
        return (
            win_bonus
            + lose_penalty
            + (rem_ct * 20_000.0 if state.result == "WIN" else hp_progress * 1_000_000.0)
            + state.player_rush * 250.0
            + state.player_ex * 15.0
            + loop_bonus
            - ex_overflow_penalty
        )

    if objective == "max_damage":
        return (
            lose_penalty
            + state.total_player_damage
            + state.max_turn_damage * 1.5
            + state.player_rush * 500.0
            + state.player_ex * 40.0
            + loop_bonus
            - ex_overflow_penalty
        )

    # Default: total_war (総力戦)
    tw_score = state.total_war_score()
    atk_buff_potential = sum(u.atk_pct_sum() for u in alive_allies)
    debuff_potential = sum(e.dmg_taken_up_pct() + e.named_debuff_pct() for e in state.alive_enemies())
    stun_potential = 15000.0 if any(e.is_stun for e in state.alive_enemies()) else 0.0
    return (
        win_bonus * 0.25
        + lose_penalty
        + tw_score
        + state.total_player_damage * 0.02
        + state.player_rush * 120.0
        + state.player_ex * 25.0
        + atk_buff_potential * 30.0
        + debuff_potential * 60.0
        + stun_potential
        + loop_bonus
        + rem_ct * 50.0
        - ex_overflow_penalty
    )


def generate_candidate_decisions(state: BattleState) -> List[ActionDecision]:
    """Generate smart, domain-pruned candidate actions at a player decision point."""
    arrived = state.arrived_allies()
    enemies = state.alive_enemies()
    if not arrived or not enemies:
        return []

    primary_target = min(enemies, key=lambda e: (0 if e.is_stun else 1, 0 if e.is_boss else 1, e.slot))
    leader = arrived[0]

    candidates: List[ActionDecision] = []

    # 1. Pure Attack (Normal only, conserve EX) — enumerate all arrived allies as leader in Unison
    if len(arrived) == 1:
        candidates.append(
            ActionDecision(
                ct=state.ct,
                kind="ATTACK",
                leader_slot=leader.slot,
                target_slot=primary_target.slot,
                ex_choices={leader.slot: 0},
                note="Normal(save EX)",
            )
        )
    else:
        for ldr in arrived:
            candidates.append(
                ActionDecision(
                    ct=state.ct,
                    kind="ATTACK",
                    leader_slot=ldr.slot,
                    target_slot=primary_target.slot,
                    ex_choices={u.slot: 0 for u in arrived},
                    note=f"Unison-Normal(L={ldr.name})",
                )
            )

    # 2. Attack + EX options
    if len(arrived) == 1:
        u = arrived[0]
        if len(u.skills) >= 1 and state.player_ex >= u.skills[0].cost_ex:
            candidates.append(
                ActionDecision(
                    ct=state.ct,
                    kind="ATTACK",
                    leader_slot=u.slot,
                    target_slot=primary_target.slot,
                    ex_choices={u.slot: 1},
                    note=f"EX1({u.skills[0].name or 'EX1'})",
                )
            )
        if len(u.skills) >= 2 and state.player_ex >= u.skills[1].cost_ex:
            candidates.append(
                ActionDecision(
                    ct=state.ct,
                    kind="ATTACK",
                    leader_slot=u.slot,
                    target_slot=primary_target.slot,
                    ex_choices={u.slot: 2},
                    note=f"EX2({u.skills[1].name or 'EX2'})",
                )
            )
    else:
        # Unison: explore ALL arrived allies as leader + key EX combinations within EX budget
        ex_combos: List[Tuple[str, Dict[int, int]]] = []

        # Combo A: maximize EX2 from left to right
        rem_ex = state.player_ex
        combo_ex2: Dict[int, int] = {}
        for u in arrived:
            if len(u.skills) >= 2 and rem_ex >= u.skills[1].cost_ex:
                combo_ex2[u.slot] = 2
                rem_ex -= u.skills[1].cost_ex
            elif len(u.skills) >= 1 and rem_ex >= u.skills[0].cost_ex:
                combo_ex2[u.slot] = 1
                rem_ex -= u.skills[0].cost_ex
            else:
                combo_ex2[u.slot] = 0
        if any(v > 0 for v in combo_ex2.values()):
            ex_combos.append(("Unison-MaxEX2", combo_ex2))

        # Combo B: all EX1 (cheaper buffs / pull forward for 1CT loop)
        rem_ex = state.player_ex
        combo_ex1: Dict[int, int] = {}
        for u in arrived:
            if len(u.skills) >= 1 and rem_ex >= u.skills[0].cost_ex:
                combo_ex1[u.slot] = 1
                rem_ex -= u.skills[0].cost_ex
            else:
                combo_ex1[u.slot] = 0
        if any(v > 0 for v in combo_ex1.values()) and combo_ex1 != combo_ex2:
            ex_combos.append(("Unison-EX1", combo_ex1))

        # Combo C: highest-ATK carry uses EX2, others buff/pull with EX1 if affordable
        carry = max(arrived, key=lambda u: u.battle_atk())
        rem_ex = state.player_ex
        combo_burst: Dict[int, int] = {u.slot: 0 for u in arrived}
        if len(carry.skills) >= 2 and rem_ex >= carry.skills[1].cost_ex:
            combo_burst[carry.slot] = 2
            rem_ex -= carry.skills[1].cost_ex
        for u in arrived:
            if u.slot == carry.slot:
                continue
            if len(u.skills) >= 1 and rem_ex >= u.skills[0].cost_ex:
                combo_burst[u.slot] = 1
                rem_ex -= u.skills[0].cost_ex
        if any(v > 0 for v in combo_burst.values()) and combo_burst not in (combo_ex1, combo_ex2):
            ex_combos.append(("Unison-BuffThenBurst", combo_burst))

        # Enumerate ALL arrived allies as Unison leader (affects Unison attribute compat & break-before-burst order!)
        for ldr in arrived:
            for tag, combo in ex_combos:
                candidates.append(
                    ActionDecision(
                        ct=state.ct,
                        kind="ATTACK",
                        leader_slot=ldr.slot,
                        target_slot=primary_target.slot,
                        ex_choices=dict(combo),
                        note=f"{tag}(L={ldr.name})",
                    )
                )

    # 3. Charge (illegal if already charging!)
    if not any(u.is_charge for u in arrived):
        candidates.append(
            ActionDecision(
                ct=state.ct,
                kind="CHARGE",
                leader_slot=leader.slot,
                target_slot=primary_target.slot,
                note="Charge(+50%ATK,+EX)",
            )
        )

    # 4. Unison Wait (only meaningful if another ally is within 1..6 CT and no enemy arrives sooner)
    other_allies = [u for u in state.alive_allies() if u not in arrived and not u.is_stun and u.ct_pos > 0]
    if other_allies and len(arrived) < len(state.alive_allies()):
        min_ally_ct = min(u.ct_pos for u in other_allies)
        min_enemy_ct = min((e.ct_pos for e in enemies if not e.is_stun), default=99)
        if 1 <= min_ally_ct <= 6 and min_ally_ct < min_enemy_ct:
            candidates.append(
                ActionDecision(
                    ct=state.ct,
                    kind="UNISON_WAIT",
                    leader_slot=leader.slot,
                    target_slot=primary_target.slot,
                    note=f"WaitUnison({min_ally_ct}CT)",
                )
            )

    return candidates


def _state_signature(s: BattleState) -> tuple:
    """
    Transposition-table signature grouping truly isomorphic states while separating
    distinct buff/awakening/stack/damage regimes (safe for both finite-HP and infinite-HP 30CT bosses).
    """
    hp_or_dmg = (
        s.total_player_damage // 50_000_000
        if getattr(s, "infinite_hp", False)
        else (s.enemy_hp // 1000)
    )
    atk_bucket = int(sum(u.atk_pct_sum() for u in s.allies if not u.dead) // 100)
    vuln_bucket = int(sum(e.dmg_taken_up_pct() for e in s.enemies if not e.dead) // 50)
    return (
        s.ct,
        s.wave,
        hp_or_dmg,
        s.player_ex // 10,
        s.player_rush // 5,
        atk_bucket,
        vuln_bucket,
        tuple((u.ct_pos, u.is_charge, u.is_stun, u.is_awakening, u.stack_level) for u in s.allies),
    )


def run_beam_search(
    initial_state: BattleState,
    recorded_base_cts: Optional[List[int]] = None,
    objective: str = "total_war",
    beam_width: int = 24,
    max_decisions: int = 45,
    base_ct_mode: str = "avg",
    time_budget_ms: Optional[float] = None,
    horizon_ct: Optional[int] = None,
) -> BeamSearchResult:
    t0 = time.perf_counter()
    deadline = (t0 + time_budget_ms / 1000.0) if time_budget_ms is not None and time_budget_ms > 0 else None

    root = initial_state.clone()
    if horizon_ct is not None and horizon_ct > 0:
        root.max_ct = min(root.max_ct, root.ct + horizon_ct)
    step_until_player_decision(root, base_ct_mode=base_ct_mode)

    beam: List[BattleState] = [root]
    finished: List[BattleState] = []
    # Track highest-scoring state per distinct first-step tactical fingerprint so Rank 2+ advice
    # always has genuine tactical alternatives even when Rank 1's subtree dominates later depths.
    best_by_first_fp: Dict[tuple, Tuple[float, BattleState]] = {}
    explored = 1
    tt_pruned = 0
    # Cross-depth transposition table: sig -> best heuristic score seen so far (best-score wins!)
    global_tt: Dict[tuple, float] = {}

    def _first_fp(st: BattleState) -> Optional[tuple]:
        if not st.history:
            return None
        d0 = st.history[0].decision
        return (
            d0.kind,
            tuple(sorted((int(k), int(v)) for k, v in (d0.ex_choices or {}).items() if int(v) > 0)),
            int(d0.target_slot),
        )

    for _depth in range(max_decisions):
        if deadline is not None and time.perf_counter() >= deadline:
            break

        layer_best: Dict[tuple, Tuple[float, BattleState]] = {}

        for st in beam:
            if deadline is not None and time.perf_counter() >= deadline:
                break
            if st.done:
                finished.append(st)
                continue
            decisions = generate_candidate_decisions(st)
            if not decisions:
                st.done = True
                finished.append(st)
                continue

            for dec in decisions:
                if deadline is not None and time.perf_counter() >= deadline:
                    break
                child = st.clone()
                apply_player_decision(child, dec, recorded_base_cts=recorded_base_cts, base_ct_mode=base_ct_mode)
                step_until_player_decision(child, base_ct_mode=base_ct_mode)
                explored += 1
                score = evaluate_state(child, objective)
                fp0 = _first_fp(child)
                if fp0 is not None:
                    prev_fp = best_by_first_fp.get(fp0)
                    if prev_fp is None or score > prev_fp[0]:
                        best_by_first_fp[fp0] = (score, child)
                if child.done:
                    finished.append(child)
                else:
                    sig = _state_signature(child)
                    prev_global = global_tt.get(sig)
                    if prev_global is not None and score <= prev_global:
                        tt_pruned += 1
                        continue
                    prev_layer = layer_best.get(sig)
                    if prev_layer is not None and score <= prev_layer[0]:
                        tt_pruned += 1
                        continue
                    global_tt[sig] = score
                    layer_best[sig] = (score, child)

        if not layer_best:
            break
        ranked = sorted(layer_best.values(), key=lambda pair: pair[0], reverse=True)
        beam = [st for _sc, st in ranked[:beam_width]]

    all_candidates = finished + beam
    all_candidates.sort(key=lambda s: evaluate_state(s, objective), reverse=True)
    best = all_candidates[0] if all_candidates else root
    # Build top_candidates starting with top beam leaves, followed by best distinct first-step alternatives
    top_cands: List[BattleState] = list(all_candidates[:8])
    seen_ids = {id(s) for s in top_cands}
    alt_ranked = sorted(best_by_first_fp.values(), key=lambda pair: pair[0], reverse=True)
    for _sc, alt_st in alt_ranked:
        if len(top_cands) >= 16:
            break
        if id(alt_st) not in seen_ids:
            seen_ids.add(id(alt_st))
            top_cands.append(alt_st)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return BeamSearchResult(
        objective=objective,
        beam_width=beam_width,
        explored_nodes=explored,
        elapsed_ms=round(elapsed_ms, 2),
        best_state=best,
        top_candidates=top_cands[:16],
        tt_pruned=tt_pruned,
    )


def evaluate_plan_robustness(
    initial_state: BattleState,
    decisions: List[ActionDecision],
    objective: str = "total_war",
    trials: int = 12,
    base_seed: int = 42,
) -> dict:
    """
    Evaluate how robust a recommended plan is under random baseCT rolls (for teams without 100% fastest-CT lock).
    Returns pass_rate_pct, fail_rate_pct, dmg_p10/p50/p90, and avg_ct_drift.
    """
    if not decisions or trials <= 0:
        return {
            "trials": 0,
            "all_fastest_locked": all(u.fastest_ct_lock for u in initial_state.allies),
            "pass_rate_pct": 100.0,
            "fail_rate_pct": 0.0,
            "dmg_p10": initial_state.total_player_damage,
            "dmg_p50": initial_state.total_player_damage,
            "dmg_p90": initial_state.total_player_damage,
            "avg_ct_drift": 0.0,
        }

    all_locked = all(u.fastest_ct_lock or u.min_wt >= u.max_wt for u in initial_state.allies)
    min_w = min((u.min_wt for u in initial_state.allies), default=12)
    max_w = max((u.max_wt for u in initial_state.allies), default=16)

    dmgs: List[int] = []
    results: List[str] = []
    drifts: List[float] = []

    for t in range(trials):
        rng = random.Random(base_seed + t * 9973)
        # Generate a deterministic random baseCT stream long enough for the whole plan
        rand_stream = [rng.randint(min_w, max_w) for _ in range(max(40, len(decisions) * 6))]
        st = initial_state.clone()
        step_until_player_decision(st)
        ct_drift_sum = 0
        steps_ran = 0
        for dec in decisions:
            if st.done:
                break
            if dec.ct > 0:
                ct_drift_sum += abs(st.ct - dec.ct)
            apply_player_decision(st, dec, recorded_base_cts=rand_stream)
            step_until_player_decision(st)
            steps_ran += 1
        dmgs.append(st.total_player_damage)
        results.append(st.result)
        drifts.append(ct_drift_sum / max(1, steps_ran))

    dmgs_sorted = sorted(dmgs)

    def _q(pct: float) -> int:
        idx = min(len(dmgs_sorted) - 1, max(0, int(round((pct / 100.0) * (len(dmgs_sorted) - 1)))))
        return dmgs_sorted[idx]

    p50 = _q(50)
    dmg_floor = int(p50 * 0.85)
    passed = sum(
        1
        for d, r in zip(dmgs, results)
        if r != "LOSE" and (d >= dmg_floor or (objective == "fastest_clear" and r == "WIN"))
    )
    pass_rate = round((passed * 100.0) / float(trials), 1)
    return {
        "trials": trials,
        "all_fastest_locked": all_locked,
        "pass_rate_pct": pass_rate,
        "fail_rate_pct": round(100.0 - pass_rate, 1),
        "dmg_p10": _q(10),
        "dmg_p50": p50,
        "dmg_p90": _q(90),
        "avg_ct_drift": round(sum(drifts) / max(1, len(drifts)), 2),
    }
