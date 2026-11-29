"""
Deterministic discrete CT battle engine for Twinkle Star Knights.
Loads initial state from a TskAnalyzer .jsonl battle log (battle_start + initial tick_snapshot),
replays exact player actions with recorded sampled_base_ct, or evaluates counterfactual branches
for Beam Search optimal strategy discovery.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from mechanics import (
    EX_GAUGE_CAP,
    EXPECTED_ROLL,
    NORMAL_ATTACK_BASE_KB,
    OVER_RUSH_CAP,
    RUMBLE_WINNER_RETREAT_CT,
    STANDARD_RUSH_CAP,
    apply_forced_push_back,
    apply_pull_forward,
    attribute_compatibility,
    build_brackets,
    clamp_ct,
    compute_battle_atk,
    compute_charge_retreat_ct,
    compute_damage,
    compute_ex_gain,
    compute_knockback,
    compute_return_ct,
    compute_stun_duration_ct,
    compute_total_war_max_dmg_score,
    compute_total_war_overkill_score,
    compute_unison_ex_gain,
    compute_unison_knockback,
    rumble_party_mod,
    unison_party_mod,
)

# SkillType groups matching TSKBattleSkillData+SkillType
ATK_UP_TYPES = {300, 320, 325, 336, 337, 340, 349, 360, 362, 363, 378, 380, 381, 389, 397, 30003, 30027, 30035, 30036, 30037}
CRIT_RATE_TYPES = {301, 321, 341, 385, 399}
CRIT_DMG_TYPES = {357, 366, 373, 374, 382, 398, 30000, 30001, 30042, 30060, 2001, 2021}
CT_RED_TYPES = {302, 322, 327, 342, 388, 390, 394, 30002}
DMG_TAKEN_UP_TYPES = {404, 410, 411, 412, 415, 418, 419, 420, 421, 422, 424, 428, 441, 442}
DMG_TAKEN_DOWN_TYPES = {304, 324, 344}
NAMED_DEBUFF_DEFAULTS = {
    414: 50.0,  # Target
    416: 20.0,  # Purgatory
    423: 10.0,  # Collapse
    425: 20.0,  # Stigmata
    429: 20.0,  # ExtremelyCold
    430: 20.0,  # DemonicHindrance
    434: 20.0,  # Electrification
    435: 20.0,  # Crushing
    436: 20.0,  # Laceration
    439: 20.0,  # Refereeing
}
ATTACK_EFFECT_TYPES = {100, 101, 102, 107, 108, 109, 110, 111, 112, 115, 116, 117, 118, 119, 121}


@dataclass
class SimBuff:
    skill_type: int
    value: float
    rem_ct: int


@dataclass
class SimEffect:
    effect_type: int
    v1: int = 0
    v2: int = 0
    v3: int = 0
    time: int = 0
    target: int = 0


@dataclass
class SimSkill:
    skill_id: int
    name: str
    cost_ex: int
    cool_time: int = 0
    effects: List[SimEffect] = field(default_factory=list)


@dataclass
class SimUnit:
    slot: int
    is_player: bool
    unit_id: int
    name: str
    attr: int = 0
    role: int = 0
    base_atk: int = 3000
    crit_rate: int = 20
    min_wt: int = 12
    max_wt: int = 15
    charge_wt: int = 9
    weight: int = 30
    ex_rate: int = 0
    is_boss: bool = False
    ct_pos: int = 12
    is_charge: bool = False
    is_stun: bool = False
    stun_wt: int = 0
    stun_count: int = 0
    is_waiting_unison: bool = False
    dead: bool = False
    fastest_ct_lock: bool = False
    passive_adv_dmg_pct: float = 0.0
    passive_stun_dmg_pct: float = 0.0
    skills: List[SimSkill] = field(default_factory=list)
    buffs: List[SimBuff] = field(default_factory=list)

    def atk_pct_sum(self) -> float:
        return sum(b.value for b in self.buffs if b.skill_type in ATK_UP_TYPES)

    def crit_rate_total(self) -> float:
        return min(100.0, self.crit_rate + sum(b.value for b in self.buffs if b.skill_type in CRIT_RATE_TYPES))

    def crit_dmg_pct(self) -> float:
        return sum(b.value for b in self.buffs if b.skill_type in CRIT_DMG_TYPES)

    def ct_reduction_pct(self) -> float:
        pos = sum(b.value for b in self.buffs if b.skill_type in CT_RED_TYPES)
        neg = sum(b.value for b in self.buffs if b.skill_type == 402)
        return pos - neg

    def dmg_taken_up_pct(self) -> float:
        return sum(b.value for b in self.buffs if b.skill_type in DMG_TAKEN_UP_TYPES)

    def dmg_taken_down_pct(self) -> float:
        return sum(b.value for b in self.buffs if b.skill_type in DMG_TAKEN_DOWN_TYPES)

    def named_debuff_pct(self) -> float:
        seen = set()
        total = 0.0
        for b in self.buffs:
            if b.skill_type in NAMED_DEBUFF_DEFAULTS and b.skill_type not in seen:
                seen.add(b.skill_type)
                total += b.value if b.value > 0 else NAMED_DEBUFF_DEFAULTS[b.skill_type]
        return total

    def has_over_rush(self) -> bool:
        return any(b.skill_type == 30043 for b in self.buffs)

    def ex_rate_buff_sum(self) -> float:
        return sum(b.value for b in self.buffs if b.skill_type in (339, 370))

    def battle_atk(self) -> int:
        return compute_battle_atk(self.base_atk, self.atk_pct_sum(), self.is_charge)

    def add_buff(self, skill_type: int, value: float, duration_ct: int) -> None:
        if duration_ct <= 0:
            duration_ct = 999
        if skill_type in NAMED_DEBUFF_DEFAULTS:
            # Same named debuff refreshes duration rather than stacking
            for b in self.buffs:
                if b.skill_type == skill_type:
                    b.rem_ct = max(b.rem_ct, duration_ct)
                    b.value = max(b.value, value)
                    return
        self.buffs.append(SimBuff(skill_type=skill_type, value=value, rem_ct=duration_ct))

    def tick_buffs(self) -> None:
        kept = []
        for b in self.buffs:
            if b.rem_ct >= 999:
                kept.append(b)
            elif b.rem_ct > 1:
                b.rem_ct -= 1
                kept.append(b)
        self.buffs = kept


@dataclass
class ActionDecision:
    ct: int
    kind: str  # ATTACK | CHARGE | UNISON_WAIT
    leader_slot: int
    target_slot: int
    ex_choices: Dict[int, int] = field(default_factory=dict)  # unit slot -> 0(none) | 1(EX1) | 2(EX2)
    note: str = ""


@dataclass
class SimStepLog:
    ct: int
    decision: ActionDecision
    damage_dealt: int
    rush_after: int
    ex_after: int
    enemy_hp_after: int


@dataclass
class BattleState:
    ct: int = 0
    max_ct: int = 180
    boost_pct: float = 0.0
    player_hp: int = 50000
    player_max_hp: int = 50000
    enemy_hp: int = 1000000
    enemy_max_hp: int = 1000000
    player_ex: int = 200
    enemy_ex: int = 0
    player_rush: int = 0
    enemy_rush: int = 0
    enemy_stun_gauge: int = 8
    enemy_max_stun_gauge: int = 8
    player_stun_gauge: int = 8
    player_max_stun_gauge: int = 8
    allies: List[SimUnit] = field(default_factory=list)
    enemies: List[SimUnit] = field(default_factory=list)
    total_player_damage: int = 0
    max_turn_damage: int = 0
    max_single_hit: int = 0
    overkill_damage: int = 0
    max_rush: int = 0
    done: bool = False
    result: str = "IN_PROGRESS"
    history: List[SimStepLog] = field(default_factory=list)
    rng_cursor: int = 0

    def clone(self) -> "BattleState":
        return copy.deepcopy(self)

    def over_rush_cap(self) -> int:
        if any(u.has_over_rush() for u in self.allies):
            return OVER_RUSH_CAP
        return STANDARD_RUSH_CAP

    def alive_allies(self) -> List[SimUnit]:
        return [u for u in self.allies if not u.dead]

    def alive_enemies(self) -> List[SimUnit]:
        return [u for u in self.enemies if not u.dead]

    def arrived_allies(self) -> List[SimUnit]:
        return [u for u in self.allies if not u.dead and not u.is_stun and u.ct_pos <= 0]

    def arrived_enemies(self) -> List[SimUnit]:
        return [u for u in self.enemies if not u.dead and not u.is_stun and u.ct_pos <= 0]

    def total_war_score(self) -> float:
        peak = max(self.max_single_hit, self.max_turn_damage)
        return compute_total_war_max_dmg_score(peak) + compute_total_war_overkill_score(self.overkill_damage)


def sample_base_ct(unit: SimUnit, recorded_base_cts: Optional[List[int]], cursor: int, mode: str = "avg") -> Tuple[int, int]:
    if unit.fastest_ct_lock:
        return unit.min_wt, cursor + (1 if recorded_base_cts and cursor < len(recorded_base_cts) else 0)
    if recorded_base_cts and cursor < len(recorded_base_cts):
        val = recorded_base_cts[cursor]
        if unit.min_wt <= val <= unit.max_wt:
            return val, cursor + 1
        return max(unit.min_wt, min(unit.max_wt, val)), cursor + 1
    if mode == "min":
        return unit.min_wt, cursor
    if mode == "max":
        return unit.max_wt, cursor
    return (unit.min_wt + unit.max_wt) // 2, cursor


def advance_to_next_event(state: BattleState) -> None:
    """Advance discrete CT ticks (1 CT = 1 Tick) until at least one unit arrives at 0 CT or time runs out."""
    while not state.done:
        if state.enemy_hp <= 0:
            state.done = True
            state.result = "WIN"
            return
        if state.player_hp <= 0:
            state.done = True
            state.result = "LOSE"
            return
        if state.ct >= state.max_ct:
            state.done = True
            state.result = "TIMEOVER"
            return
        if state.arrived_allies() or state.arrived_enemies():
            return

        state.ct += 1
        for u in state.allies + state.enemies:
            if u.dead:
                continue
            if u.is_stun:
                u.stun_wt -= 1
                if u.stun_wt <= 0:
                    u.is_stun = False
                    u.stun_wt = 0
            else:
                if u.ct_pos > 0:
                    u.ct_pos -= 1
            u.tick_buffs()


def resolve_enemy_turn(state: BattleState, base_ct_mode: str = "avg") -> None:
    arrived = state.arrived_enemies()
    if not arrived:
        return
    allies = state.alive_allies()
    if not allies:
        state.done = True
        state.result = "LOSE"
        return

    target = allies[0]
    for e in arrived:
        compat = attribute_compatibility(e.attr, target.attr, False)
        brackets = build_brackets(
            skill_base_pct=100.0,
            is_critical=False,
            compatibility=compat,
            target_stunned=target.is_stun,
            rush_count=max(1, state.enemy_rush),
        )
        dmg = compute_damage(e.battle_atk(), brackets, EXPECTED_ROLL)
        state.player_hp = max(0, state.player_hp - dmg)
        state.enemy_rush += 1
        # DEF role (role == 4) protects Rush from breaking on hit (2024/06/05 rule)
        if target.role != 4:
            state.player_rush = 0
        # Cancel unison wait or charge if hit
        if target.is_waiting_unison:
            target.is_waiting_unison = False
        kb = compute_knockback(NORMAL_ATTACK_BASE_KB, compat, target.weight, 0.0, target.is_charge)
        target.is_charge = False
        target.ct_pos = clamp_ct(target.ct_pos + kb)
        # Non-DEF ally gains EX on hit (~divisor 10)
        if target.role != 4:
            state.player_ex = min(EX_GAUGE_CAP, state.player_ex + compute_ex_gain(target.ex_rate, target.ex_rate_buff_sum(), 10.0))

        base_ct, state.rng_cursor = sample_base_ct(e, None, state.rng_cursor, base_ct_mode)
        e.ct_pos = compute_return_ct(base_ct, e.ct_reduction_pct())

    if state.player_hp <= 0:
        state.done = True
        state.result = "LOSE"


def resolve_rumble(state: BattleState) -> None:
    """Resolve simultaneous arrival of player and enemy units at 0 CT."""
    p_arr = state.arrived_allies()
    e_arr = state.arrived_enemies()
    if not p_arr or not e_arr:
        return

    p_atk = sum(u.battle_atk() for u in p_arr)
    e_atk = sum(u.battle_atk() for u in e_arr)

    if p_atk >= e_atk:
        # Player wins Rumble: winners retreat 3 CT (preserving Unison!), losers take Rumble dmg + forced stun + KB
        for u in p_arr:
            u.ct_pos = RUMBLE_WINNER_RETREAT_CT
            state.player_ex = min(EX_GAUGE_CAP, state.player_ex + compute_ex_gain(u.ex_rate, u.ex_rate_buff_sum(), 5.0))
        mod = rumble_party_mod(len(p_arr))
        per_enemy_atk = (p_atk * mod) / max(1, len(e_arr))
        turn_dmg = 0
        for e in e_arr:
            state.player_rush += 1
            state.max_rush = max(state.max_rush, state.player_rush)
            b = build_brackets(
                skill_base_pct=100.0,
                is_critical=False,
                compatibility=0,
                target_stunned=e.is_stun,
                dmg_taken_up_pct=e.dmg_taken_up_pct(),
                dmg_taken_down_pct=e.dmg_taken_down_pct(),
                named_debuff_pct=e.named_debuff_pct(),
                rush_count=state.player_rush,
                rush_cap=state.over_rush_cap(),
                event_boost_pct=state.boost_pct,
                ignore_damage_cut=True,
            )
            dmg = compute_damage(per_enemy_atk, b, EXPECTED_ROLL)
            turn_dmg += dmg
            _apply_enemy_damage(state, dmg)
            # Forced stun counts toward decay
            e.is_stun = True
            e.stun_wt = compute_stun_duration_ct(e.is_boss, e.stun_count)
            e.stun_count += 1
            e.ct_pos = clamp_ct(e.ct_pos + 4)
        state.max_turn_damage = max(state.max_turn_damage, turn_dmg)
    else:
        for e in e_arr:
            e.ct_pos = RUMBLE_WINNER_RETREAT_CT
        for u in p_arr:
            u.is_stun = True
            u.stun_wt = compute_stun_duration_ct(False, u.stun_count)
            u.stun_count += 1
            u.ct_pos = clamp_ct(u.ct_pos + 4)
            u.is_charge = False
            state.player_rush = 0


def _apply_enemy_damage(state: BattleState, dmg: int) -> None:
    if dmg <= 0:
        return
    state.total_player_damage += dmg
    if dmg > state.max_single_hit:
        state.max_single_hit = dmg
    if state.enemy_hp > 0:
        if dmg > state.enemy_hp:
            ok = dmg - state.enemy_hp
            if ok > state.overkill_damage:
                state.overkill_damage = ok
            state.enemy_hp = 0
        else:
            state.enemy_hp -= dmg
    else:
        # Subsequent hits in the same finishing turn also add to overkill tracking
        state.overkill_damage += dmg


def _apply_stun_hit(state: BattleState, target: SimUnit, sub_stars: int) -> None:
    if target.is_stun or sub_stars <= 0:
        return
    state.enemy_stun_gauge -= sub_stars
    if state.enemy_stun_gauge <= 0:
        state.enemy_stun_gauge = state.enemy_max_stun_gauge
        target.is_stun = True
        target.stun_wt = compute_stun_duration_ct(target.is_boss, target.stun_count)
        target.stun_count += 1


def _execute_ex_skill(
    state: BattleState,
    actor: SimUnit,
    skill: SimSkill,
    primary_target: SimUnit,
) -> int:
    """Apply an EX skill's self-buffs first, then damage / debuffs / pull / KB per TSK timing order."""
    if state.player_ex < skill.cost_ex:
        return 0
    state.player_ex -= skill.cost_ex

    # Pass 1: self/ally buffs & debuffs & EX/pull effects apply BEFORE damage within the same skill
    # Note: live TSK BattleStart stores percentage values in 0.01% units (e.g. 30000 = 300%, 5000 = 50%).
    for ef in skill.effects:
        et = ef.effect_type
        val_pct = float(ef.v1) / 100.0
        if et in ATK_UP_TYPES or et in CRIT_RATE_TYPES or et in CRIT_DMG_TYPES or et in CT_RED_TYPES or et in (339, 370, 30043):
            targets = state.alive_allies() if ef.target in (3, 25, 31, 50, 63) else [actor]
            for ally in targets:
                ally.add_buff(et, val_pct, ef.time if ef.time > 0 else 20)
        elif et in DMG_TAKEN_UP_TYPES or et in NAMED_DEBUFF_DEFAULTS:
            targets = state.alive_enemies() if ef.target in (4, 11, 12, 13) else [primary_target]
            for en in targets:
                en.add_buff(et, val_pct, ef.time if ef.time > 0 else 20)
        elif et in (201, 705):  # NoteMove / Pull forward (plain CT integer, NOT 0.01%)
            pull = abs(ef.v1) if ef.v1 != 0 else 5
            targets = state.alive_allies() if ef.target != 0 else [u for u in state.alive_allies() if u.slot != actor.slot]
            for ally in targets:
                if ally.slot != actor.slot:
                    ally.ct_pos = apply_pull_forward(ally.ct_pos, pull, ally.is_stun)
        elif et in (713, 718):  # ExGaugeUp
            state.player_ex = min(EX_GAUGE_CAP, state.player_ex + max(0, ef.v1))

    # Pass 2: Damage segments (multi-hit increments RUSH per hit!)
    total_dmg = 0
    for ef in skill.effects:
        et = ef.effect_type
        if et in ATTACK_EFFECT_TYPES:
            hits = max(1, ef.v2) if et in (101, 109, 114, 117, 118) else 1
            per_hit_pct = (float(ef.v1) / 100.0) if ef.v1 > 0 else 200.0
            targets = state.alive_enemies() if ef.target in (4, 11, 12, 13) else [primary_target]
            for en in targets:
                compat = attribute_compatibility(actor.attr, en.attr, True)
                is_crit = actor.crit_rate_total() >= 50.0
                for _ in range(hits):
                    state.player_rush += 1
                    state.max_rush = max(state.max_rush, state.player_rush)
                    b = build_brackets(
                        skill_base_pct=per_hit_pct,
                        is_critical=is_crit,
                        crit_dmg_buff_pct=actor.crit_dmg_pct(),
                        compatibility=compat,
                        adv_dmg_buff_pct=actor.passive_adv_dmg_pct,
                        target_stunned=en.is_stun,
                        stun_dmg_buff_pct=actor.passive_stun_dmg_pct,
                        dmg_taken_up_pct=en.dmg_taken_up_pct(),
                        dmg_taken_down_pct=en.dmg_taken_down_pct(),
                        named_debuff_pct=en.named_debuff_pct(),
                        rush_count=state.player_rush,
                        rush_cap=state.over_rush_cap(),
                        event_boost_pct=state.boost_pct,
                    )
                    dmg = compute_damage(actor.battle_atk(), b, EXPECTED_ROLL)
                    total_dmg += dmg
                    _apply_enemy_damage(state, dmg)

    # Pass 3: Knockback / Forced Move / Forced Stun (apply AFTER damage per TSK rules!)
    for ef in skill.effects:
        et = ef.effect_type
        if et in (200, 204):  # KnockBack
            kb_base = ef.v1 if ef.v1 > 0 else 5
            compat = attribute_compatibility(actor.attr, primary_target.attr, True)
            kb = compute_knockback(kb_base, compat, primary_target.weight, 0.0, primary_target.is_charge)
            primary_target.ct_pos = clamp_ct(primary_target.ct_pos + kb)
        elif et == 203:  # ForceMove
            primary_target.ct_pos = apply_forced_push_back(primary_target.ct_pos, max(1, ef.v1))
        elif et == 405:  # ForceStun (applies AFTER trigger skill damage)
            if not primary_target.is_stun:
                primary_target.is_stun = True
                primary_target.stun_wt = compute_stun_duration_ct(primary_target.is_boss, primary_target.stun_count)
                primary_target.stun_count += 1

    return total_dmg


def apply_player_decision(
    state: BattleState,
    decision: ActionDecision,
    recorded_base_cts: Optional[List[int]] = None,
    base_ct_mode: str = "avg",
) -> BattleState:
    """Execute one player decision at the current 0 CT arrival on a cloned or live BattleState."""
    arrived = state.arrived_allies()
    if not arrived:
        return state

    enemies = state.alive_enemies()
    if not enemies:
        state.done = True
        state.result = "WIN"
        return state

    target = next((e for e in enemies if e.slot == decision.target_slot), enemies[0])
    turn_dmg = 0

    if decision.kind == "UNISON_WAIT":
        # Hold arrived allies at 0 CT to wait for the next ally; advance 1 CT directly
        for u in arrived:
            u.is_waiting_unison = True
        state.ct += 1
        for u in state.allies + state.enemies:
            if u.dead or u.is_waiting_unison:
                continue
            if u.is_stun:
                u.stun_wt -= 1
                if u.stun_wt <= 0:
                    u.is_stun = False
                    u.stun_wt = 0
            elif u.ct_pos > 0:
                u.ct_pos -= 1
            u.tick_buffs()
        for u in arrived:
            u.is_waiting_unison = False
        state.history.append(SimStepLog(state.ct, decision, 0, state.player_rush, state.player_ex, state.enemy_hp))
        return state

    if decision.kind == "CHARGE":
        charge_cts = [u.charge_wt for u in arrived]
        retreat = compute_charge_retreat_ct(charge_cts, 0.0)
        for u in arrived:
            u.is_charge = True
            u.ct_pos = retreat
            # Charge EX gain = ceil((100 + ex_up) / 1.5)
            state.player_ex = min(EX_GAUGE_CAP, state.player_ex + compute_ex_gain(u.ex_rate, u.ex_rate_buff_sum(), 1.5))
        state.history.append(SimStepLog(state.ct, decision, 0, state.player_rush, state.player_ex, state.enemy_hp))
        return state

    # ATTACK (+ optional EX1 / EX2 per actor in Unison order: leader first, then left-to-right)
    ordered = sorted(arrived, key=lambda u: (0 if u.slot == decision.leader_slot else 1, u.slot))
    leader = ordered[0]
    is_unison = len(ordered) >= 2

    for actor in ordered:
        # 1. Normal attack first
        compat = attribute_compatibility(actor.attr, target.attr, True)
        state.player_rush += 1
        state.max_rush = max(state.max_rush, state.player_rush)
        is_crit = actor.crit_rate_total() >= 50.0
        b = build_brackets(
            skill_base_pct=100.0,
            is_critical=is_crit,
            crit_dmg_buff_pct=actor.crit_dmg_pct(),
            compatibility=compat,
            target_stunned=target.is_stun,
            dmg_taken_up_pct=target.dmg_taken_up_pct(),
            dmg_taken_down_pct=target.dmg_taken_down_pct(),
            named_debuff_pct=target.named_debuff_pct(),
            rush_count=state.player_rush,
            rush_cap=state.over_rush_cap(),
            event_boost_pct=state.boost_pct,
        )
        norm_dmg = compute_damage(actor.battle_atk(), b, EXPECTED_ROLL)
        turn_dmg += norm_dmg
        _apply_enemy_damage(state, norm_dmg)

        # Stun reduction (-1*, DEF normal attack -2*)
        _apply_stun_hit(state, target, 2 if actor.role == 4 else 1)

        # Normal attack knockback
        kb = compute_knockback(NORMAL_ATTACK_BASE_KB, compat, target.weight, 0.0, target.is_charge)
        target.ct_pos = clamp_ct(target.ct_pos + kb)

        # Normal / Charged attack EX gain
        divisor = 3.0 if actor.is_charge else 3.75
        state.player_ex = min(EX_GAUGE_CAP, state.player_ex + compute_ex_gain(actor.ex_rate, actor.ex_rate_buff_sum(), divisor))

        # 2. Optional EX1 / EX2 (auto-downgrades EX2 -> EX1 if insufficient EX)
        ex_choice = decision.ex_choices.get(actor.slot, 0)
        if ex_choice > 0 and actor.skills:
            chosen_skill = None
            if ex_choice == 2 and len(actor.skills) >= 2 and state.player_ex >= actor.skills[1].cost_ex:
                chosen_skill = actor.skills[1]
            elif len(actor.skills) >= 1 and state.player_ex >= actor.skills[0].cost_ex:
                chosen_skill = actor.skills[0]
            if chosen_skill is not None:
                turn_dmg += _execute_ex_skill(state, actor, chosen_skill, target)

        actor.is_charge = False

    # 3. Unison Attack if 2+ allies acted together
    if is_unison:
        uni_count = len(ordered)
        state.player_ex = min(EX_GAUGE_CAP, state.player_ex + compute_unison_ex_gain(uni_count))
        alive_e = state.alive_enemies()
        party_atk = sum(u.battle_atk() for u in ordered)
        per_e_atk = (party_atk * unison_party_mod(uni_count)) / max(1, len(alive_e))
        for en in alive_e:
            compat = attribute_compatibility(leader.attr, en.attr, True)
            state.player_rush += 1
            state.max_rush = max(state.max_rush, state.player_rush)
            # Unison Attack CANNOT crit
            b = build_brackets(
                skill_base_pct=100.0,
                is_critical=False,
                compatibility=compat,
                target_stunned=en.is_stun,
                dmg_taken_up_pct=en.dmg_taken_up_pct(),
                dmg_taken_down_pct=en.dmg_taken_down_pct(),
                named_debuff_pct=en.named_debuff_pct(),
                rush_count=state.player_rush,
                rush_cap=state.over_rush_cap(),
                event_boost_pct=state.boost_pct,
            )
            uni_dmg = compute_damage(per_e_atk, b, EXPECTED_ROLL)
            turn_dmg += uni_dmg
            _apply_enemy_damage(state, uni_dmg)
            _apply_stun_hit(state, en, uni_count - 1)
            ukb = compute_unison_knockback(uni_count, compat, en.weight, 0.0, len(alive_e))
            en.ct_pos = clamp_ct(en.ct_pos + ukb)

    # 4. Return CT for all acted allies
    for actor in ordered:
        base_ct, state.rng_cursor = sample_base_ct(actor, recorded_base_cts, state.rng_cursor, base_ct_mode)
        actor.ct_pos = compute_return_ct(base_ct, actor.ct_reduction_pct())

    if turn_dmg > state.max_turn_damage:
        state.max_turn_damage = turn_dmg

    if state.enemy_hp <= 0:
        state.done = True
        state.result = "WIN"

    state.history.append(SimStepLog(state.ct, decision, turn_dmg, state.player_rush, state.player_ex, state.enemy_hp))
    return state


def step_until_player_decision(state: BattleState, base_ct_mode: str = "avg") -> None:
    """Advance ticks, automatically resolving enemy turns and Rumbles, until player input is needed or battle ends."""
    guard = 0
    while not state.done and guard < 400:
        guard += 1
        advance_to_next_event(state)
        if state.done:
            return
        p_arr = state.arrived_allies()
        e_arr = state.arrived_enemies()
        if p_arr and e_arr:
            resolve_rumble(state)
        elif e_arr:
            resolve_enemy_turn(state, base_ct_mode=base_ct_mode)
        elif p_arr:
            return


def build_initial_state_from_jsonl(events: List[dict]) -> Tuple[BattleState, List[int]]:
    """Build deterministic initial BattleState and recorded sampled_base_ct sequence from JSONL events."""
    # Use the latest battle_start event (e.g. updated with Rocket Start / TimeLimitCt)
    starts = [e for e in events if e.get("type") == "battle_start"]
    if not starts:
        raise ValueError("JSONL missing battle_start event")
    start = starts[-1]

    # Prefer the first tick_snapshot after QTE/Move where enemy HP is actually populated (> 0)
    tick_events = [e for e in events if e.get("type") == "tick_snapshot"]
    first_tick = next(
        (e for e in tick_events if e.get("phase") == "AfterQTE" and int(e.get("enemy_team", {}).get("hp", 0) or 0) > 0),
        None,
    )
    if first_tick is None:
        first_tick = next(
            (e for e in tick_events if int(e.get("enemy_team", {}).get("hp", 0) or 0) > 0),
            tick_events[0] if tick_events else None,
        )

    limit_ct = int(start.get("time_limit_ct", 180) or 180)
    # Infer CT limit from stage_name like "上級：30CT" if battle_start predated WaveInitialize
    stage_nm = str(start.get("stage_name", ""))
    if limit_ct == 180 and "CT" in stage_nm:
        import re
        m_ct = re.search(r"(\d+)\s*CT", stage_nm)
        if m_ct:
            limit_ct = int(m_ct.group(1))

    state = BattleState(
        ct=0,
        max_ct=limit_ct,
        boost_pct=float(start.get("boost_setting", 0) or 0),
        player_hp=int(start.get("player_team_max_hp", 50000) or 50000),
        player_max_hp=int(start.get("player_team_max_hp", 50000) or 50000),
        enemy_hp=int(start.get("enemy_team_max_hp", 1000000) or 1000000),
        enemy_max_hp=int(start.get("enemy_team_max_hp", 1000000) or 1000000),
        player_ex=int(start.get("player_init_ex", 100) or 100),
    )

    rocket_adv = int(start.get("rocket_start_advance", 3) or 3)

    def _parse_unit(raw: dict, is_player: bool) -> SimUnit:
        active_skills: List[SimSkill] = []
        fastest_lock = False
        adv_dmg_pct = 0.0
        stun_dmg_pct = 0.0
        for sk in raw.get("skills", []):
            cost_ex = int(sk.get("cost_ex", 100))
            effs = [
                SimEffect(
                    effect_type=int(ef.get("type", 0)),
                    v1=int(ef.get("v1", 0)),
                    v2=int(ef.get("v2", 0)),
                    v3=int(ef.get("v3", 0)),
                    time=int(ef.get("time", 0)),
                    target=int(ef.get("target", 0)),
                )
                for ef in sk.get("effects", [])
            ]
            # Real TSK battle_start marks passives & enchants with cost_ex == -1
            if cost_ex < 0:
                for ef in effs:
                    if ef.effect_type == 3005 and ef.v1 >= 100:  # EnchantCtLottery (行動CT最速値抽選)
                        fastest_lock = True
                    elif ef.effect_type in (2000, 3003):  # AdvantagDamageUpType (0.01% units)
                        adv_dmg_pct += ef.v1 / 100.0
                    elif ef.effect_type in (3004, 30013):  # StunDamageUp (0.01% units)
                        stun_dmg_pct += ef.v1 / 100.0
                continue
            active_skills.append(
                SimSkill(
                    skill_id=int(sk.get("id", 0)),
                    name=str(sk.get("name", "")),
                    cost_ex=cost_ex,
                    cool_time=int(sk.get("cd", 0)),
                    effects=effs,
                )
            )
        min_wt = int(raw.get("min_wt", 12) or 12)
        max_wt = int(raw.get("max_wt", max(min_wt, 15)) or max(min_wt, 15))
        init_min = int(raw.get("init_min_wt", min_wt) or min_wt)
        init_pos = clamp_ct(max(1, init_min - (rocket_adv if is_player else 0)))
        return SimUnit(
            slot=int(raw.get("slot", 0)),
            is_player=is_player,
            unit_id=int(raw.get("unit_id", 0)),
            name=str(raw.get("name", f"Unit#{raw.get('slot', 0)}")),
            attr=int(raw.get("attr", 0)),
            role=int(raw.get("role", 0)),
            base_atk=int(raw.get("atk", 3000) or 3000),
            crit_rate=int(raw.get("crit", 20) or 20),
            min_wt=min_wt,
            max_wt=max_wt,
            charge_wt=int(raw.get("charge_wt", 9) or 9),
            weight=int(raw.get("weight", 30) or 30),
            ex_rate=int(raw.get("ex_rate", 0) or 0),
            ct_pos=init_pos,
            fastest_ct_lock=fastest_lock,
            passive_adv_dmg_pct=adv_dmg_pct,
            passive_stun_dmg_pct=stun_dmg_pct,
            skills=active_skills[:2],  # Base EX1 + EX2
        )

    state.allies = [_parse_unit(u, True) for u in start.get("allies", [])]
    state.enemies = [_parse_unit(u, False) for u in start.get("enemies", [])]

    # Overlay exact initial positions / team HP / EX / Stun from first tick_snapshot when available
    if first_tick is not None:
        pt = first_tick.get("player_team", {})
        et = first_tick.get("enemy_team", {})
        if pt.get("max_hp", 0) > 0:
            state.player_max_hp = int(pt["max_hp"])
            state.player_hp = int(pt.get("hp", state.player_max_hp))
        if pt.get("ex", None) is not None:
            state.player_ex = int(pt["ex"])
        if et.get("max_hp", 0) > 0:
            state.enemy_max_hp = int(et["max_hp"])
            state.enemy_hp = int(et.get("hp", state.enemy_max_hp))
        if et.get("max_stun", 0) > 0:
            state.enemy_max_stun_gauge = int(et["max_stun"])
            state.enemy_stun_gauge = int(et.get("stun", state.enemy_max_stun_gauge))

        tick_units = first_tick.get("units", [])
        for tu in tick_units:
            pool = state.allies if tu.get("is_player") else state.enemies
            match = next((x for x in pool if x.slot == tu.get("slot")), None)
            if match is not None:
                match.ct_pos = clamp_ct(int(tu.get("ct_pos", match.ct_pos)))
                if tu.get("base_atk", 0) > 0:
                    match.base_atk = int(tu["base_atk"])
                match.is_boss = bool(tu.get("boss", False))

    recorded_base_cts: List[int] = []
    for e in events:
        if e.get("type") == "action_commit":
            for v in e.get("sampled_base_ct", []):
                if isinstance(v, int) and v > 0:
                    recorded_base_cts.append(v)

    return state, recorded_base_cts
