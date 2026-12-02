"""
180-CT Beam Search optimal strategy solver for Twinkle Star Knights.
Supports:
  - Three optimization objectives: total_war | max_damage | fastest_clear
  - Full Unison leader candidate enumeration (all arrived allies)
  - 1CT loop continuity heuristic & EX overflow penalty
  - Optional time_budget_ms and horizon_ct for sub-400ms live advisor (WP-3)
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

from engine import (
    ActionDecision,
    BattleState,
    apply_player_decision,
    step_until_player_decision,
)
from mechanics import EX_DIVISORS, EX_GAUGE_CAP, compute_ex_gain
from skill_interpreter import NAMED_DEBUFF_DEFAULTS


@dataclass
class BeamSearchResult:
    objective: str
    beam_width: int
    explored_nodes: int
    elapsed_ms: float
    best_state: BattleState
    top_candidates: List[BattleState]
    tt_pruned: int = 0
    truncated_at_ct: Optional[int] = None
    mode: str = "greedy"
    pin_until_ct: int = 0
    safe_rerank_status: str = ""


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
    if state.infinite_hp:
        # On infinite-HP CT-limited damage races (e.g. 30CT Boss):
        # - Terminal states (done / TIMEOVER at max_ct) are ranked strictly by exact total damage + peak turn.
        # - In-flight states normalize remaining turns by current CT/step tempo so 1CT loops aren't evicted by slow 5CT loops!
        if state.done:
            return (
                lose_penalty
                + float(state.total_player_damage)
                + float(state.max_turn_damage) * 0.25
                + tw_score
            )
        alive_e = state.alive_enemies()
        max_e_mult = max((1.0 + e.dmg_taken_up_pct() / 100.0) * (1.0 + e.named_debuff_pct() / 100.0) for e in alive_e) if alive_e else 1.0
        team_atk_sum = sum(u.battle_atk() for u in alive_allies)
        avg_crit_mult = (
            sum(1.5 + u.crit_dmg_pct() / 100.0 for u in alive_allies) / max(1, len(alive_allies))
            if alive_allies
            else 1.5
        )
        steps_taken = max(1, len(state.history))
        avg_ct_per_step = max(1.0, float(max(1, state.ct)) / float(steps_taken))
        rem_turns_est = float(rem_ct) / avg_ct_per_step
        # Exponential snowball factor: more remaining turns at 1CT/step compounds ATK x E x B dramatically
        snowball = (1.0 + 0.08 * min(25.0, rem_turns_est)) ** 2
        proj_future_dmg = team_atk_sum * max_e_mult * avg_crit_mult * rem_turns_est * snowball * 18.0
        return (
            lose_penalty
            + float(state.total_player_damage)
            + proj_future_dmg
            + float(state.max_turn_damage) * 0.5
            + tw_score
            + state.player_rush * 5000.0
            + loop_bonus * 25.0
            - ex_overflow_penalty
        )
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

    primary_target = min(
        enemies,
        key=lambda e: (0 if e.is_stun else 1, 0 if e.named_debuff_pct() > 0 else 1, 0 if e.is_boss else 1, e.slot),
    )
    leader = arrived[0]

    def _target_for_ex_choices(ex_choices: Dict[int, int], act_lookup: Dict[int, list]) -> int:
        if len(enemies) <= 1:
            return primary_target.slot
        # If any chosen skill applies a single-target named debuff (e.g. 414 Target, 20CT),
        # pick the enemy with the shortest remaining duration (0 = unmarked) to spread/renew full AOE F-bracket!
        mark_types = set()
        for sl, ex_i in ex_choices.items():
            if ex_i not in (1, 2):
                continue
            sks = act_lookup.get(sl) or []
            if len(sks) >= ex_i:
                for ef in sks[ex_i - 1].effects:
                    if ef.effect_type in NAMED_DEBUFF_DEFAULTS and ef.target == 2:
                        mark_types.add(ef.effect_type)
        if not mark_types:
            return primary_target.slot
        rem_battle = max(0, state.max_ct - state.ct)
        def _mark_rem(en) -> int:
            best_r = 0
            for b in en.buffs:
                if b.skill_type in mark_types and b.rem_ct > best_r:
                    best_r = int(b.rem_ct)
            return best_r
        cand_en = min(enemies, key=lambda e: (_mark_rem(e), 0 if e.is_stun else 1, e.slot))
        if _mark_rem(cand_en) < rem_battle:
            return cand_en.slot
        return primary_target.slot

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

    # 2. Attack + EX options (use active_ex_skills() so awakened sk_type==8 skills are considered,
    # and include each actor's predicted Normal-attack EX gain before checking EX affordability!)
    def _normal_ex_gain(u) -> int:
        div = EX_DIVISORS.get("charged_attack", 3.0) if u.is_charge else EX_DIVISORS.get("normal", 3.75)
        return compute_ex_gain(u.ex_rate, u.ex_rate_buff_sum(), div)

    if len(arrived) == 1:
        u = arrived[0]
        act_sk = u.active_ex_skills()
        avail_ex = min(EX_GAUGE_CAP, state.player_ex + _normal_ex_gain(u))
        if len(act_sk) >= 1 and avail_ex >= act_sk[0].cost_ex:
            candidates.append(
                ActionDecision(
                    ct=state.ct,
                    kind="ATTACK",
                    leader_slot=u.slot,
                    target_slot=primary_target.slot,
                    ex_choices={u.slot: 1},
                    note=f"EX1({act_sk[0].name or 'EX1'})",
                )
            )
        if len(act_sk) >= 2 and avail_ex >= act_sk[1].cost_ex:
            candidates.append(
                ActionDecision(
                    ct=state.ct,
                    kind="ATTACK",
                    leader_slot=u.slot,
                    target_slot=_target_for_ex_choices({u.slot: 2}, {u.slot: act_sk}),
                    ex_choices={u.slot: 2},
                    note=f"EX2({act_sk[1].name or 'EX2'})",
                )
            )
    else:
        # Unison: explore ALL arrived allies as leader + key EX combinations within EX budget
        # (including per-actor Normal-attack EX gain accumulated in execution order!)
        ex_combos: List[Tuple[str, Dict[int, int]]] = []
        act_map = {u.slot: u.active_ex_skills() for u in arrived}
        gain_map = {u.slot: _normal_ex_gain(u) for u in arrived}

        # Combo A: maximize EX2 from left to right (simulating Normal EX gain before each EX)
        rem_ex = state.player_ex
        combo_ex2: Dict[int, int] = {}
        for u in arrived:
            rem_ex = min(EX_GAUGE_CAP, rem_ex + gain_map[u.slot])
            sk = act_map[u.slot]
            if len(sk) >= 2 and rem_ex >= sk[1].cost_ex:
                combo_ex2[u.slot] = 2
                rem_ex -= sk[1].cost_ex
            elif len(sk) >= 1 and rem_ex >= sk[0].cost_ex:
                combo_ex2[u.slot] = 1
                rem_ex -= sk[0].cost_ex
            else:
                combo_ex2[u.slot] = 0
        if any(v > 0 for v in combo_ex2.values()):
            ex_combos.append(("Unison-MaxEX2", combo_ex2))

        # Combo B: all EX1 (cheaper buffs / pull forward for 1CT loop)
        rem_ex = state.player_ex
        combo_ex1: Dict[int, int] = {}
        for u in arrived:
            rem_ex = min(EX_GAUGE_CAP, rem_ex + gain_map[u.slot])
            sk = act_map[u.slot]
            if len(sk) >= 1 and rem_ex >= sk[0].cost_ex:
                combo_ex1[u.slot] = 1
                rem_ex -= sk[0].cost_ex
            else:
                combo_ex1[u.slot] = 0
        if any(v > 0 for v in combo_ex1.values()) and combo_ex1 != combo_ex2:
            ex_combos.append(("Unison-EX1", combo_ex1))

        # Combo C: highest-ATK / awakened carry uses EX2, others buff/pull with EX1 if affordable
        carry = max(arrived, key=lambda u: (1 if u.is_awakening else 0, u.battle_atk()))
        total_ex_budget = min(EX_GAUGE_CAP, state.player_ex + sum(gain_map.values()))
        rem_ex = total_ex_budget
        combo_burst: Dict[int, int] = {u.slot: 0 for u in arrived}
        c_sk = act_map[carry.slot]
        if len(c_sk) >= 2 and rem_ex >= c_sk[1].cost_ex:
            combo_burst[carry.slot] = 2
            rem_ex -= c_sk[1].cost_ex
        for u in arrived:
            if u.slot == carry.slot:
                continue
            sk = act_map[u.slot]
            if len(sk) >= 1 and rem_ex >= sk[0].cost_ex:
                combo_burst[u.slot] = 1
                rem_ex -= sk[0].cost_ex
        if any(v > 0 for v in combo_burst.values()) and combo_burst not in (combo_ex1, combo_ex2):
            ex_combos.append(("Unison-BuffThenBurst", combo_burst))

        # Combo D: awakened/carry EX2 priority (awakened & highest-ATK units get EX2 first, rest EX2/EX1)
        prio_order = sorted(arrived, key=lambda u: (1 if u.is_awakening else 0, u.battle_atk()), reverse=True)
        rem_ex = total_ex_budget
        combo_prio: Dict[int, int] = {u.slot: 0 for u in arrived}
        for u in prio_order:
            sk = act_map[u.slot]
            if len(sk) >= 2 and rem_ex >= sk[1].cost_ex:
                combo_prio[u.slot] = 2
                rem_ex -= sk[1].cost_ex
            elif len(sk) >= 1 and rem_ex >= sk[0].cost_ex:
                combo_prio[u.slot] = 1
                rem_ex -= sk[0].cost_ex
        if any(v > 0 for v in combo_prio.values()) and combo_prio not in (combo_ex1, combo_ex2, combo_burst):
            ex_combos.append(("Unison-AwakPriority", combo_prio))

        # Extra multi-EX combos for infinite-HP damage races (keeps finite-HP stages fast and lean)
        if state.infinite_hp:
            # Combo E: Buff/Support/Pull EX2 priority (ensures 0-damage team buffers/debuffers like SUP EX2
            # are always considered alongside carry EX2s, plus EX1 pullers for 1CT loops!)
            def _support_utility(u) -> float:
                sks = act_map[u.slot]
                if len(sks) < 2:
                    return 0.0
                sc = 0.0
                for ef in sks[1].effects:
                    et = ef.effect_type
                    if et in (300, 380, 30009, 30007, 357, 404, 414, 426, 447):
                        sc += 3.0
                    elif et in (302, 705, 706):
                        sc += 2.0
                if u.role == 4:
                    sc += 2.0
                if u.is_awakening:
                    sc += 4.0
                return sc

            sup_order = sorted(arrived, key=lambda u: (_support_utility(u), u.battle_atk()), reverse=True)
            rem_ex = total_ex_budget
            combo_sup: Dict[int, int] = {u.slot: 0 for u in arrived}
            for u in sup_order:
                sk = act_map[u.slot]
                if len(sk) >= 2 and rem_ex >= sk[1].cost_ex:
                    combo_sup[u.slot] = 2
                    rem_ex -= sk[1].cost_ex
                elif len(sk) >= 1 and rem_ex >= sk[0].cost_ex:
                    combo_sup[u.slot] = 1
                    rem_ex -= sk[0].cost_ex
            if any(v > 0 for v in combo_sup.values()) and combo_sup not in (combo_ex1, combo_ex2, combo_burst, combo_prio):
                ex_combos.append(("Unison-SupportPriority", combo_sup))

            # Combo F: EX1 on leftmost (pull/cheap) + EX2 on remaining units (key 2-unit & 3-unit 1CT loop pattern!)
            if len(arrived) >= 2:
                rem_ex = state.player_ex
                combo_e1e2: Dict[int, int] = {}
                for idx_u, u in enumerate(arrived):
                    rem_ex = min(EX_GAUGE_CAP, rem_ex + gain_map[u.slot])
                    sk = act_map[u.slot]
                    if idx_u == 0 and len(sk) >= 1 and rem_ex >= sk[0].cost_ex:
                        combo_e1e2[u.slot] = 1
                        rem_ex -= sk[0].cost_ex
                    elif len(sk) >= 2 and rem_ex >= sk[1].cost_ex:
                        combo_e1e2[u.slot] = 2
                        rem_ex -= sk[1].cost_ex
                    elif len(sk) >= 1 and rem_ex >= sk[0].cost_ex:
                        combo_e1e2[u.slot] = 1
                        rem_ex -= sk[0].cost_ex
                    else:
                        combo_e1e2[u.slot] = 0
                if any(v > 0 for v in combo_e1e2.values()) and combo_e1e2 not in (
                    combo_ex1, combo_ex2, combo_burst, combo_prio, combo_sup
                ):
                    ex_combos.append(("Unison-PullThenEX2", combo_e1e2))

            # Combo G: Targeted 2xEX2 (top 2 awakened/support/carry EX2s only, conserving remaining EX for next turn)
            if len(arrived) >= 3:
                top2_order = sorted(
                    arrived,
                    key=lambda u: (1 if u.is_awakening else 0, _support_utility(u), u.battle_atk()),
                    reverse=True,
                )
                rem_ex = total_ex_budget
                combo_top2: Dict[int, int] = {u.slot: 0 for u in arrived}
                picked = 0
                for u in top2_order:
                    sk = act_map[u.slot]
                    if picked < 2 and len(sk) >= 2 and rem_ex >= sk[1].cost_ex:
                        combo_top2[u.slot] = 2
                        rem_ex -= sk[1].cost_ex
                        picked += 1
                if picked > 0 and combo_top2 not in (combo_ex1, combo_ex2, combo_burst, combo_prio, combo_sup):
                    ex_combos.append(("Unison-Top2EX2", combo_top2))

        # For 2-unit Unison enumerate both leaders; for 3-5 unit Unison keep top-2 tactical leaders
        # (first unit + highest-ATK/awakened carry) so redundant leader permutations don't flood the beam.
        if len(arrived) <= 2:
            leaders = list(arrived)
        else:
            leaders = [arrived[0]]
            if carry.slot != arrived[0].slot:
                leaders.append(carry)
        for ldr in leaders:
            for tag, combo in ex_combos:
                candidates.append(
                    ActionDecision(
                        ct=state.ct,
                        kind="ATTACK",
                        leader_slot=ldr.slot,
                        target_slot=_target_for_ex_choices(combo, act_map),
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

    # 5. Explicit Sister timing choice when any Sister gauge is ready:
    # Default ATTACK candidates auto-fire ready Sisters pre-turn; also allow holding ready Sister(s)
    # on up to 2 top ATTACK candidates so Beam Search can save Sister EX/buffs for a bigger burst beat.
    ready_sisters = [
        s.slot
        for s in getattr(state, "sisters", [])
        if s.gauge_max > 0 and s.gauge_now >= s.gauge_max and s.skills
    ]
    if ready_sisters:
        hold_extras: List[ActionDecision] = []
        for c in candidates:
            if c.kind == "ATTACK":
                c.sister_triggers = list(ready_sisters)
                if len(hold_extras) < 2 and any(v > 0 for v in c.ex_choices.values()):
                    hold_extras.append(
                        ActionDecision(
                            ct=c.ct,
                            kind=c.kind,
                            leader_slot=c.leader_slot,
                            target_slot=c.target_slot,
                            ex_choices=dict(c.ex_choices),
                            note=f"{c.note}[HoldSister]",
                            sister_triggers=[],
                            hold_sisters=True,
                        )
                    )
        candidates.extend(hold_extras)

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


def replay_decisions_detailed(
    initial_state: BattleState,
    decisions: List[ActionDecision],
    recorded_base_cts: Optional[List[int]] = None,
    base_ct_mode: str = "avg",
    recorded_return_cts: Optional[List[int]] = None,
    recorded_enemy_return_cts: Optional[List[int]] = None,
    horizon_ct: Optional[int] = None,
    pinned_prefix_count: int = 0,
) -> BattleState:
    """Replay a decision sequence once with record_details=True so every SimStepLog carries full WP-5 telemetry."""
    st = initial_state.clone()
    if horizon_ct is not None and horizon_ct > 0:
        st.max_ct = min(st.max_ct, st.ct + horizon_ct)
    step_until_player_decision(
        st,
        base_ct_mode=base_ct_mode,
        recorded_enemy_return_cts=recorded_enemy_return_cts if pinned_prefix_count > 0 else None,
    )
    for idx, dec in enumerate(decisions):
        if st.done:
            break
        use_rec_ret = recorded_return_cts if idx < pinned_prefix_count else None
        use_enemy_ret = recorded_enemy_return_cts if idx < pinned_prefix_count else None
        apply_player_decision(
            st,
            dec,
            recorded_base_cts=recorded_base_cts,
            base_ct_mode=base_ct_mode,
            recorded_return_cts=use_rec_ret,
            record_details=True,
        )
        step_until_player_decision(
            st,
            base_ct_mode=base_ct_mode,
            recorded_enemy_return_cts=use_enemy_ret,
        )
    return st


def run_beam_search(
    initial_state: BattleState,
    recorded_base_cts: Optional[List[int]] = None,
    objective: str = "total_war",
    beam_width: int = 24,
    max_decisions: int = 45,
    base_ct_mode: str = "avg",
    time_budget_ms: Optional[float] = None,
    horizon_ct: Optional[int] = None,
    seed_decisions: Optional[List[ActionDecision]] = None,
    pin_until_ct: int = 0,
    recorded_return_cts: Optional[List[int]] = None,
    recorded_enemy_return_cts: Optional[List[int]] = None,
    mode: str = "greedy",
) -> BeamSearchResult:
    t0 = time.perf_counter()
    hard_deadline = (t0 + time_budget_ms / 1000.0) if time_budget_ms is not None and time_budget_ms > 0 else None
    if hard_deadline is not None and mode == "safe" and time_budget_ms is not None and time_budget_ms >= 80.0:
        # Reserve 20% of time_budget_ms so --mode safe can still execute a reduced-trial robustness re-rank
        deadline = t0 + (time_budget_ms * 0.8) / 1000.0
    else:
        deadline = hard_deadline

    root = initial_state.clone()
    if horizon_ct is not None and horizon_ct > 0:
        root.max_ct = min(root.max_ct, root.ct + horizon_ct)

    # Optional What-If prefix lock (--pin-until-ct N): strictly lock actual decisions up to CT N
    pinned_count = 0
    if pin_until_ct > 0 and seed_decisions:
        step_until_player_decision(
            root,
            base_ct_mode=base_ct_mode,
            recorded_enemy_return_cts=recorded_enemy_return_cts,
        )
        for dec in seed_decisions:
            if root.done:
                break
            dec_ct = dec.ct if dec.ct > 0 else root.ct
            if dec_ct > pin_until_ct or root.ct > pin_until_ct:
                break
            apply_player_decision(
                root,
                dec,
                recorded_base_cts=recorded_base_cts,
                base_ct_mode=base_ct_mode,
                recorded_return_cts=recorded_return_cts,
                record_details=False,
            )
            step_until_player_decision(
                root,
                base_ct_mode=base_ct_mode,
                recorded_enemy_return_cts=recorded_enemy_return_cts,
            )
            pinned_count += 1
        rem_seed = list(seed_decisions[pinned_count:])
    else:
        step_until_player_decision(root, base_ct_mode=base_ct_mode)
        rem_seed = list(seed_decisions) if seed_decisions else []

    beam: List[BattleState] = [root]
    finished: List[BattleState] = []
    if root.done:
        finished.append(root)
    # Optional seed trajectory (e.g. actual post-battle decisions): kept in the frontier so Beam Search
    # can branch off ANY turn of the player's actual run to find strictly superior improvements.
    seed_cursor_state: Optional[BattleState] = root.clone() if (rem_seed and not root.done) else None
    # Track highest-scoring state per distinct first-step tactical fingerprint so Rank 2+ advice
    # always has genuine tactical alternatives even when Rank 1's subtree dominates later depths.
    best_by_first_fp: Dict[tuple, Tuple[float, BattleState]] = {}
    explored = 1
    tt_pruned = 0
    # Cross-depth transposition table: sig -> best heuristic score seen so far (best-score wins!)
    global_tt: Dict[tuple, float] = {}
    first_win_depth: Optional[int] = None
    win_count = 0

    def _first_fp(st: BattleState) -> Optional[tuple]:
        if len(st.history) <= pinned_count:
            return None
        d0 = st.history[pinned_count].decision
        return (
            d0.kind,
            tuple(sorted((int(k), int(v)) for k, v in (d0.ex_choices or {}).items() if int(v) > 0)),
            int(d0.target_slot),
        )

    rem_max_decisions = max(0, max_decisions - pinned_count)
    for _depth in range(rem_max_decisions):
        if root.done:
            break
        if deadline is not None and time.perf_counter() >= deadline:
            break
        # On finite-HP stages, once multiple clean WIN trajectories exist, stop expanding
        # indefinite Overkill-stalling branches past first_win_depth + 4.
        if (
            not root.infinite_hp
            and first_win_depth is not None
            and win_count >= 4
            and _depth >= first_win_depth + 4
        ):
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
                apply_player_decision(
                    child,
                    dec,
                    recorded_base_cts=recorded_base_cts,
                    base_ct_mode=base_ct_mode,
                    record_details=False,
                )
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
                    if child.result == "WIN":
                        win_count += 1
                        if first_win_depth is None:
                            first_win_depth = _depth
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

        if not layer_best and seed_cursor_state is None:
            break
        # Advance optional seed trajectory by 1 step and inject into frontier so Beam Search can branch off it
        if seed_cursor_state is not None and rem_seed and _depth < len(rem_seed):
            if not seed_cursor_state.done:
                apply_player_decision(
                    seed_cursor_state,
                    rem_seed[_depth],
                    recorded_base_cts=recorded_base_cts,
                    base_ct_mode=base_ct_mode,
                    record_details=False,
                )
                step_until_player_decision(seed_cursor_state, base_ct_mode=base_ct_mode)
                explored += 1
                s_copy = seed_cursor_state.clone()
                if s_copy.done:
                    finished.append(s_copy)
                    seed_cursor_state = None
                else:
                    s_sig = _state_signature(s_copy)
                    s_sc = evaluate_state(s_copy, objective)
                    if s_sig not in layer_best or s_sc > layer_best[s_sig][0]:
                        layer_best[s_sig] = (s_sc, s_copy)
            else:
                seed_cursor_state = None
        if not layer_best:
            break
        ranked = sorted(layer_best.values(), key=lambda pair: pair[0], reverse=True)
        if root.infinite_hp and len(ranked) > beam_width:
            # CT + Unison-size + opening-root stratified beam retention:
            # Protects delayed-payoff openings (e.g. UNISON_WAIT -> 2U/3U alternating 1CT loop)
            # from being evicted by greedy Turn-1 attacks during the early snowball phase!
            selected: List[BattleState] = []
            selected_ids = set()
            if _depth < 28:
                by_root: Dict[Optional[tuple], List[BattleState]] = {}
                for _sc, st_c in ranked:
                    by_root.setdefault(_first_fp(st_c), []).append(st_c)
                # Prioritize distinct opening kinds (ATTACK / UNISON_WAIT / CHARGE) round-robin so
                # delayed-payoff openings like UNISON_WAIT are never starved alphabetically!
                by_kind: Dict[str, List[BattleState]] = {}
                for rkey, rlist in by_root.items():
                    kind_k = rkey[0] if rkey else ""
                    by_kind.setdefault(kind_k, []).extend(rlist[:2])
                kind_cap = max(2, beam_width // max(2, len(by_kind)))
                for kind_k in ("UNISON_WAIT", "ATTACK", "CHARGE"):
                    if kind_k in by_kind:
                        for st_c in by_kind[kind_k][:kind_cap]:
                            if len(selected) >= (beam_width * 2) // 3:
                                break
                            if id(st_c) not in selected_ids:
                                selected.append(st_c)
                                selected_ids.add(id(st_c))
            by_bucket: Dict[Tuple[int, int], List[BattleState]] = {}
            for _sc, st_c in ranked:
                bkey = (st_c.ct, len(st_c.arrived_allies()))
                by_bucket.setdefault(bkey, []).append(st_c)
            low_quota = max(4, (beam_width * 3) // 4)
            for bkey in sorted(by_bucket.keys()):
                for st_c in by_bucket[bkey][:2]:
                    if len(selected) >= low_quota:
                        break
                    if id(st_c) not in selected_ids:
                        selected.append(st_c)
                        selected_ids.add(id(st_c))
                if len(selected) >= low_quota:
                    break
            # Fill remaining slots by highest overall heuristic score
            for _sc, st_c in ranked:
                if len(selected) >= beam_width:
                    break
                if id(st_c) not in selected_ids:
                    selected.append(st_c)
                    selected_ids.add(id(st_c))
            beam = selected
        else:
            beam = [st for _sc, st in ranked[:beam_width]]

    all_candidates = finished + beam
    all_candidates.sort(key=lambda s: evaluate_state(s, objective), reverse=True)
    best = all_candidates[0] if all_candidates else root

    # Safe mode (--mode safe): re-rank top candidates by P10 floor & pass_rate under random baseCT rolls.
    # When time_budget_ms is set, adaptively shrink pool/trials within remaining budget, or log an explicit warning if exhausted.
    safe_rerank_status = ""
    if mode == "safe":
        if len(all_candidates) <= 1:
            safe_rerank_status = "single_candidate"
        else:
            rem_ms = ((hard_deadline - time.perf_counter()) * 1000.0) if hard_deadline is not None else None
            if rem_ms is not None and rem_ms < 15.0:
                safe_rerank_status = "skipped_budget"
                logger.warning(
                    "mode='safe' robustness re-rank skipped: time_budget_ms=%.1fms exhausted (remaining=%.1fms).",
                    float(time_budget_ms or 0.0),
                    rem_ms,
                )
            else:
                if rem_ms is None:
                    pool_limit, safe_trials = 6, 12
                elif rem_ms < 80.0:
                    pool_limit, safe_trials = 3, 4
                else:
                    pool_limit, safe_trials = 4, 6

                safe_pool: List[BattleState] = []
                seen_plans = set()
                for cand in all_candidates:
                    plan_key = tuple(
                        (h.ct, h.decision.kind, h.decision.leader_slot, tuple(sorted(h.decision.ex_choices.items())))
                        for h in cand.history
                    )
                    if plan_key in seen_plans:
                        continue
                    seen_plans.add(plan_key)
                    safe_pool.append(cand)
                    if len(safe_pool) >= pool_limit:
                        break

                if len(safe_pool) <= 1:
                    safe_rerank_status = "single_candidate"
                else:
                    best_safe_key = None
                    best_safe_st = best
                    evaluated_cnt = 0
                    for cand in safe_pool:
                        if hard_deadline is not None and evaluated_cnt >= 2 and time.perf_counter() >= hard_deadline:
                            break
                        rob = evaluate_plan_robustness(
                            initial_state,
                            [h.decision for h in cand.history],
                            objective=objective,
                            trials=safe_trials,
                        )
                        evaluated_cnt += 1
                        key = (
                            1 if rob["pass_rate_pct"] >= 70.0 else 0,
                            rob["pass_rate_pct"],
                            rob["dmg_p10"],
                            evaluate_state(cand, objective),
                        )
                        if best_safe_key is None or key > best_safe_key:
                            best_safe_key = key
                            best_safe_st = cand
                    best = best_safe_st
                    safe_rerank_status = "applied" if rem_ms is None else "applied_reduced"

    truncated_at_ct: Optional[int] = None
    if best is not None and not best.done and len(best.history) >= max_decisions:
        truncated_at_ct = int(best.ct)

    # For offline post-battle analysis (no live time_budget_ms), replay winning trajectory once with record_details=True
    if time_budget_ms is None and best is not None and best.history:
        best = replay_decisions_detailed(
            initial_state,
            [h.decision for h in best.history],
            recorded_base_cts=recorded_base_cts,
            base_ct_mode=base_ct_mode,
            recorded_return_cts=recorded_return_cts,
            recorded_enemy_return_cts=recorded_enemy_return_cts,
            horizon_ct=horizon_ct,
            pinned_prefix_count=pinned_count,
        )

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
        truncated_at_ct=truncated_at_ct,
        mode=mode,
        pin_until_ct=pin_until_ct,
        safe_rerank_status=safe_rerank_status,
    )


def evaluate_plan_robustness(
    initial_state: BattleState,
    decisions: List[ActionDecision],
    objective: str = "total_war",
    trials: int = 20,
    base_seed: int = 42,
) -> dict:
    """
    Evaluate how robust a recommended plan is under random baseCT rolls (for teams without 100% fastest-CT lock).
    Returns pass_rate_pct, fail_rate_pct, passed_trials, dmg_p10/p50/p90, avg_ct_drift,
    highest_risk_ct, and highest_risk_pct.
    """
    if not decisions or trials <= 0:
        return {
            "trials": 0,
            "passed_trials": 0,
            "all_fastest_locked": all(u.fastest_ct_lock for u in initial_state.allies),
            "pass_rate_pct": 100.0,
            "fail_rate_pct": 0.0,
            "dmg_p10": initial_state.total_player_damage,
            "dmg_p50": initial_state.total_player_damage,
            "dmg_p90": initial_state.total_player_damage,
            "avg_ct_drift": 0.0,
            "highest_risk_ct": None,
            "highest_risk_pct": 0.0,
        }

    all_locked = all(u.fastest_ct_lock or u.min_wt >= u.max_wt for u in initial_state.allies)
    min_w = min((u.min_wt for u in initial_state.allies), default=12)
    max_w = max((u.max_wt for u in initial_state.allies), default=16)

    # Strip recorded_return_cts ONLY for non-deterministic slots (> 5CT floor & not fastest_ct_lock)
    # so random baseCT rolls test genuine RNG variance without breaking deterministic 5CT floor / 1CT 376 returns.
    locked_slots = {u.slot for u in initial_state.allies if u.fastest_ct_lock or u.min_wt >= u.max_wt}
    unpinned_decisions = [
        ActionDecision(
            ct=d.ct,
            kind=d.kind,
            leader_slot=d.leader_slot,
            target_slot=d.target_slot,
            ex_choices=dict(d.ex_choices),
            note=d.note,
            ex_skill_ids=dict(d.ex_skill_ids),
            ex_skill_names=dict(d.ex_skill_names),
            ex_costs=dict(d.ex_costs),
            recorded_return_cts={
                sl: rc for sl, rc in (d.recorded_return_cts or {}).items()
                if rc <= 5 or sl in locked_slots
            },
            logged_actors=list(d.logged_actors),
            sister_triggers=list(d.sister_triggers),
            hold_sisters=d.hold_sisters,
        )
        for d in decisions
    ]

    dmgs: List[int] = []
    results: List[str] = []
    drifts: List[float] = []
    ct_drift_hits: Dict[int, int] = {}

    for t in range(trials):
        rng = random.Random(base_seed + t * 9973)
        # Generate a deterministic random baseCT stream long enough for the whole plan
        rand_stream = [rng.randint(min_w, max_w) for _ in range(max(40, len(unpinned_decisions) * 6))]
        st = initial_state.clone()
        step_until_player_decision(st)
        ct_drift_sum = 0
        steps_ran = 0
        first_drift_recorded = False
        for dec in unpinned_decisions:
            if st.done:
                break
            if dec.ct > 0 and st.ct != dec.ct:
                ct_drift_sum += abs(st.ct - dec.ct)
                if not first_drift_recorded:
                    ct_drift_hits[dec.ct] = ct_drift_hits.get(dec.ct, 0) + 1
                    first_drift_recorded = True
            apply_player_decision(st, dec, recorded_base_cts=rand_stream, record_details=False)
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
    highest_risk_ct: Optional[int] = None
    highest_risk_pct = 0.0
    if ct_drift_hits:
        highest_risk_ct, max_hits = max(ct_drift_hits.items(), key=lambda kv: (kv[1], -kv[0]))
        highest_risk_pct = round((max_hits * 100.0) / float(trials), 1)

    return {
        "trials": trials,
        "passed_trials": passed,
        "all_fastest_locked": all_locked,
        "pass_rate_pct": pass_rate,
        "fail_rate_pct": round(100.0 - pass_rate, 1),
        "dmg_p10": _q(10),
        "dmg_p50": p50,
        "dmg_p90": _q(90),
        "avg_ct_drift": round(sum(drifts) / max(1, len(drifts)), 2),
        "highest_risk_ct": highest_risk_ct,
        "highest_risk_pct": highest_risk_pct,
    }
