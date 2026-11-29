"""
180-CT Beam Search optimal strategy solver for Twinkle Star Knights.
Supports three optimization objectives:
  - total_war    : Total War score (2000*log4(MaxDmg)^2 + 1000*log4(Overkill)^2) + clear bonus
  - max_damage   : Maximum total & peak single-turn damage
  - fastest_clear: Fastest kill (maximum remaining CT)
"""

from __future__ import annotations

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
    best_state: BattleState
    top_candidates: List[BattleState]


def evaluate_state(state: BattleState, objective: str) -> float:
    """Heuristic + terminal evaluation score for Beam Search pruning."""
    rem_ct = max(0, state.max_ct - state.ct)
    win_bonus = 5_000_000.0 if state.result == "WIN" else 0.0
    lose_penalty = -10_000_000.0 if state.result == "LOSE" else 0.0
    hp_progress = 1.0 - (state.enemy_hp / max(1, state.enemy_max_hp))

    if objective == "fastest_clear":
        return (
            win_bonus
            + lose_penalty
            + (rem_ct * 20_000.0 if state.result == "WIN" else hp_progress * 1_000_000.0)
            + state.player_rush * 250.0
            + state.player_ex * 15.0
        )

    if objective == "max_damage":
        return (
            lose_penalty
            + state.total_player_damage
            + state.max_turn_damage * 1.5
            + state.player_rush * 500.0
            + state.player_ex * 40.0
        )

    # Default: total_war (総力戦)
    tw_score = state.total_war_score()
    # Mid-fight potential: reward high ATK buffs, enemy debuffs, RUSH, EX bank, and stun alignment
    atk_buff_potential = sum(u.atk_pct_sum() for u in state.alive_allies())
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
        + rem_ct * 50.0
    )


def generate_candidate_decisions(state: BattleState) -> List[ActionDecision]:
    """Generate smart, domain-pruned candidate actions at a player decision point."""
    arrived = state.arrived_allies()
    enemies = state.alive_enemies()
    if not arrived or not enemies:
        return []

    # Target selection: prefer stunned enemy or boss/lowest HP enemy
    primary_target = min(enemies, key=lambda e: (0 if e.is_stun else 1, 0 if e.is_boss else 1, e.slot))
    leader = arrived[0]

    candidates: List[ActionDecision] = []

    # 1. Pure Attack (Normal only, conserve EX)
    candidates.append(
        ActionDecision(
            ct=state.ct,
            kind="ATTACK",
            leader_slot=leader.slot,
            target_slot=primary_target.slot,
            ex_choices={u.slot: 0 for u in arrived},
            note="Normal(save EX)",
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
        # Unison: explore leader choice (best damage/support) + key EX combinations within EX budget
        # Build greedy EX combo options: (a) all EX1 affordable, (b) all EX2 affordable,
        # (c) support buffs first -> carry EX2 burst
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

        # Combo B: all EX1 (cheaper buffs / pull)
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

        # Combo C: highest-ATK unit uses EX2, others buff with EX1 if affordable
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

        # Try leader = first arrived or highest-ATK carry (leader acts FIRST in Unison!)
        leader_options = [arrived[0]]
        if carry.slot != arrived[0].slot:
            leader_options.append(carry)

        for ldr in leader_options:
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
    """Coarse deduplication key to keep beam diverse without wasting slots on identical states."""
    return (
        s.ct,
        s.enemy_hp // 1000,
        s.player_ex // 10,
        s.player_rush // 5,
        tuple((u.ct_pos, u.is_charge, u.is_stun) for u in s.allies),
    )


def run_beam_search(
    initial_state: BattleState,
    recorded_base_cts: Optional[List[int]] = None,
    objective: str = "total_war",
    beam_width: int = 24,
    max_decisions: int = 45,
    base_ct_mode: str = "avg",
) -> BeamSearchResult:
    root = initial_state.clone()
    step_until_player_decision(root, base_ct_mode=base_ct_mode)

    beam: List[BattleState] = [root]
    finished: List[BattleState] = []
    explored = 1

    for _depth in range(max_decisions):
        next_pool: List[BattleState] = []
        seen = set()

        for st in beam:
            if st.done:
                finished.append(st)
                continue
            decisions = generate_candidate_decisions(st)
            if not decisions:
                st.done = True
                finished.append(st)
                continue

            for dec in decisions:
                child = st.clone()
                apply_player_decision(child, dec, recorded_base_cts=recorded_base_cts, base_ct_mode=base_ct_mode)
                step_until_player_decision(child, base_ct_mode=base_ct_mode)
                explored += 1
                if child.done:
                    finished.append(child)
                else:
                    sig = _state_signature(child)
                    if sig not in seen:
                        seen.add(sig)
                        next_pool.append(child)

        if not next_pool:
            break
        next_pool.sort(key=lambda s: evaluate_state(s, objective), reverse=True)
        beam = next_pool[:beam_width]

    all_candidates = finished + beam
    all_candidates.sort(key=lambda s: evaluate_state(s, objective), reverse=True)
    best = all_candidates[0] if all_candidates else root
    return BeamSearchResult(
        objective=objective,
        beam_width=beam_width,
        explored_nodes=explored,
        best_state=best,
        top_candidates=all_candidates[:5],
    )
