"""
Deterministic discrete CT battle engine for Twinkle Star Knights.
Supports:
  - Server-SSOT skill interpretation via skill_interpreter.py + roster_loader.py
  - Multi-wave inheritance (ally CT/HP/EX preserved; enemy EX += sum(new wave base EX))
  - Rush break & protection rules (DEF role and full barrier absorption protect Rush; Overheal breaks Rush)
  - Mid-Unison stun break & 3-tier stun decay (mob 25->20->15, boss 20->16->12)
  - Over Rush 300 cap (8.04x)
  - Deterministic replay via recorded return_ct / sampled_base_ct
  - Fast manual BattleState.clone() (no copy.deepcopy) for sub-400ms Beam Search
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from mechanics import (
    EX_DIVISORS,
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
from roster_loader import LoadedRoster, LoadedUnit, LoadedWave, load_roster_from_events
from skill_interpreter import (
    ATK_DOWN_TYPES,
    ATK_UP_TYPES,
    ATTACK_EFFECT_TYPES,
    BARRIER_TYPES,
    CRIT_DMG_TYPES,
    CRIT_RATE_TYPES,
    CT_RED_TYPES,
    DAMAGE_CUT_TYPES,
    DMG_TAKEN_DOWN_TYPES,
    DMG_TAKEN_UP_TYPES,
    EX_GAUGE_UP_TYPES,
    EX_RATE_BUFF_TYPES,
    FORCE_MOVE_TYPES,
    HEAL_TYPES,
    KNOCKBACK_TYPES,
    MULTI_HIT_ATTACK_TYPES,
    NAMED_DEBUFF_DEFAULTS,
    OVERWRITE_FORM_TYPES,
    PULL_FORWARD_TYPES,
    STACK_LEVEL_TYPES,
    STUN_GAUGE_DOWN_TYPES,
    STUN_RECOVERY_TYPES,
    WARP_TYPES,
    WEIGHT_UP_TYPES,
    audit_skill_effects,
    compute_damage_cut_pct,
    compute_dynamic_effect_pct,
    effect_value_scaled,
    load_skill_overrides,
    resolve_ally_targets,
    resolve_enemy_targets,
    unit_matches_bitmask,
)


@dataclass(slots=True)
class SimBuff:
    skill_type: int
    value: float
    rem_ct: int


@dataclass(frozen=True)
class StaticPassiveStats:
    """Immutable pre-aggregated permanent passive buffs (rem_ct >= 999); shared by reference across clones."""
    atk_pct: float = 0.0
    crit_rate_pct: float = 0.0
    crit_dmg_pct: float = 0.0
    ct_red_pct: float = 0.0
    weight_mod_pct: float = 0.0
    dmg_taken_up_pct: float = 0.0
    dmg_taken_down_pct: float = 0.0
    ex_rate_pct: float = 0.0
    has_over_rush: bool = False
    named_debuffs: Tuple[Tuple[int, float], ...] = ()
    damage_cuts: Tuple[Tuple[int, float, int, int], ...] = ()


_EMPTY_STATIC_PASSIVES = StaticPassiveStats()

# Map pure-additive timed buff opcodes to a single canonical category key for (cat, rem_ct) aggregation
# Keep 378 (AtkUpTransform) un-folded so transform bonus & 716 dispel remain distinguishable.
_ADDITIVE_BUFF_CANON: Dict[int, int] = {}
for _et in ATK_UP_TYPES:
    if _et != 378:
        _ADDITIVE_BUFF_CANON[_et] = 300
for _et in CRIT_RATE_TYPES:
    _ADDITIVE_BUFF_CANON[_et] = 301
for _et in CRIT_DMG_TYPES:
    _ADDITIVE_BUFF_CANON[_et] = 357
for _et in CT_RED_TYPES:
    _ADDITIVE_BUFF_CANON[_et] = 302
for _et in WEIGHT_UP_TYPES:
    _ADDITIVE_BUFF_CANON[_et] = 303
for _et in DMG_TAKEN_DOWN_TYPES:
    _ADDITIVE_BUFF_CANON[_et] = 304
for _et in DMG_TAKEN_UP_TYPES:
    _ADDITIVE_BUFF_CANON[_et] = 404
for _et in EX_RATE_BUFF_TYPES:
    _ADDITIVE_BUFF_CANON[_et] = 339


def build_static_passives(
    raw_buffs: List[Tuple[int, float, int]],
    damage_cuts: Optional[List[Tuple[int, float, int, int]]] = None,
) -> Tuple[StaticPassiveStats, List[SimBuff]]:
    """Split initial buffs into immutable StaticPassiveStats (rem_ct >= 999) and compact timed SimBuff list."""
    atk = 0.0
    crit_r = 0.0
    crit_d = 0.0
    ct_red = 0.0
    weight = 0.0
    dt_up = 0.0
    dt_dn = 0.0
    ex_r = 0.0
    over_rush = False
    named: Dict[int, float] = {}
    cuts_list: List[Tuple[int, float, int, int]] = list(damage_cuts) if damage_cuts else []
    timed: List[SimBuff] = []
    timed_agg: Dict[Tuple[int, int], SimBuff] = {}

    for bt, bv, brem in raw_buffs:
        if brem <= 0 or brem >= 999:
            if bt in ATK_UP_TYPES:
                atk += bv
            elif bt in ATK_DOWN_TYPES:
                atk -= bv
            elif bt in CRIT_RATE_TYPES:
                crit_r += bv
            elif bt in CRIT_DMG_TYPES:
                crit_d += bv
            elif bt in CT_RED_TYPES:
                ct_red += bv
            elif bt == 402:
                ct_red -= bv
            elif bt in WEIGHT_UP_TYPES:
                weight += bv
            elif bt in DMG_TAKEN_UP_TYPES:
                dt_up += bv
            elif bt in DMG_TAKEN_DOWN_TYPES:
                dt_dn += bv
            elif bt in EX_RATE_BUFF_TYPES:
                ex_r += bv
            elif bt == 30043:
                over_rush = True
            elif bt in NAMED_DEBUFF_DEFAULTS:
                eff = bv if bv > 0 else NAMED_DEBUFF_DEFAULTS[bt]
                if bt not in named or eff > named[bt]:
                    named[bt] = eff
            elif bt in DAMAGE_CUT_TYPES and bv > 0:
                if not any(c[0] == bt for c in cuts_list):
                    cuts_list.append((bt, bv, 0, 0))
        else:
            canon = _ADDITIVE_BUFF_CANON.get(bt)
            if canon is not None:
                key = (canon, brem)
                existing = timed_agg.get(key)
                if existing is not None:
                    existing.value += bv
                else:
                    sb = SimBuff(canon, bv, brem)
                    timed_agg[key] = sb
                    timed.append(sb)
            else:
                timed.append(SimBuff(bt, bv, brem))

    if (
        atk == 0.0 and crit_r == 0.0 and crit_d == 0.0 and ct_red == 0.0
        and weight == 0.0 and dt_up == 0.0 and dt_dn == 0.0 and ex_r == 0.0
        and not over_rush and not named and not cuts_list
    ):
        return _EMPTY_STATIC_PASSIVES, timed

    return (
        StaticPassiveStats(
            atk_pct=atk,
            crit_rate_pct=crit_r,
            crit_dmg_pct=crit_d,
            ct_red_pct=ct_red,
            weight_mod_pct=weight,
            dmg_taken_up_pct=dt_up,
            dmg_taken_down_pct=dt_dn,
            ex_rate_pct=ex_r,
            has_over_rush=over_rush,
            named_debuffs=tuple(sorted(named.items())),
            damage_cuts=tuple(cuts_list),
        ),
        timed,
    )


@dataclass
class SimEffect:
    effect_type: int
    v1: int = 0
    v2: int = 0
    v3: int = 0
    time: int = 0
    target: int = 0
    target_val: int = 0
    target_val2: int = 0
    apply_type: int = 0
    apply_v1: int = 0
    apply_v2: int = 0
    apply_v3: int = 0


@dataclass
class SimSkill:
    skill_id: int
    name: str
    cost_ex: int
    cool_time: int = 0
    lv: int = 1
    skill_data_type: int = 0
    effects: List[SimEffect] = field(default_factory=list)


@dataclass(slots=True)
class SimUnit:
    slot: int
    is_player: bool
    unit_id: int
    name: str
    attr: int = 0
    camp: int = 0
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
    skill_power_mult: float = 1.0
    is_awakening: bool = False
    spec_gauge_now: int = 0
    spec_gauge_max: int = 0
    spec_max_uses: int = 0  # 0 = unlimited; >0 when 718 AddSubExGauge caps total EX2+ uses (1 + v1)
    spec_uses_done: int = 0
    spec_ex_only: bool = False  # True when personal spec_gauge charges on own EX cast rather than Normal
    ex_cast_count: int = 0
    stack_level: int = 0
    stack_max: int = 10
    sub_races: List[int] = field(default_factory=list)
    skills: List[SimSkill] = field(default_factory=list)
    specific_skills: List[SimSkill] = field(default_factory=list)
    awakening_triggers: List[SimSkill] = field(default_factory=list)
    awakening_exit_cleanups: List[SimSkill] = field(default_factory=list)
    buffs: List[SimBuff] = field(default_factory=list)
    static_passives: StaticPassiveStats = _EMPTY_STATIC_PASSIVES
    _stats_dirty: bool = True
    _c_atk: float = 0.0
    _c_crit_rate: float = 0.0
    _c_crit_dmg: float = 0.0
    _c_ct_red: float = 0.0
    _c_weight: float = 0.0
    _c_dt_up: float = 0.0
    _c_dt_dn: float = 0.0
    _c_named: float = 0.0
    _c_ex_rate: float = 0.0
    _c_over_rush: bool = False
    _c_god_attr: bool = False
    _c_has_transform: bool = False

    def active_ex_skills(self) -> List[SimSkill]:
        """Return currently active EX1/EX2 list (automatically switching to specific_skills when awakening)."""
        if self.is_awakening and self.specific_skills:
            if len(self.specific_skills) >= 2:
                return self.specific_skills[:2]
            # Single specific skill usually replaces EX2 while keeping base EX1
            if len(self.skills) >= 1:
                return [self.skills[0], self.specific_skills[0]]
            return self.specific_skills
        return self.skills[:2]

    def clone(self) -> "SimUnit":
        # Skills, sub_races, & static_passives are immutable during simulation; share reference for zero-copy clone.
        return SimUnit(
            slot=self.slot,
            is_player=self.is_player,
            unit_id=self.unit_id,
            name=self.name,
            attr=self.attr,
            camp=self.camp,
            role=self.role,
            base_atk=self.base_atk,
            crit_rate=self.crit_rate,
            min_wt=self.min_wt,
            max_wt=self.max_wt,
            charge_wt=self.charge_wt,
            weight=self.weight,
            ex_rate=self.ex_rate,
            is_boss=self.is_boss,
            ct_pos=self.ct_pos,
            is_charge=self.is_charge,
            is_stun=self.is_stun,
            stun_wt=self.stun_wt,
            stun_count=self.stun_count,
            is_waiting_unison=self.is_waiting_unison,
            dead=self.dead,
            fastest_ct_lock=self.fastest_ct_lock,
            passive_adv_dmg_pct=self.passive_adv_dmg_pct,
            passive_stun_dmg_pct=self.passive_stun_dmg_pct,
            skill_power_mult=self.skill_power_mult,
            is_awakening=self.is_awakening,
            spec_gauge_now=self.spec_gauge_now,
            spec_gauge_max=self.spec_gauge_max,
            spec_max_uses=self.spec_max_uses,
            spec_uses_done=self.spec_uses_done,
            spec_ex_only=self.spec_ex_only,
            ex_cast_count=self.ex_cast_count,
            stack_level=self.stack_level,
            stack_max=self.stack_max,
            sub_races=self.sub_races,
            skills=self.skills,
            specific_skills=self.specific_skills,
            awakening_triggers=self.awakening_triggers,
            awakening_exit_cleanups=self.awakening_exit_cleanups,
            buffs=[SimBuff(b.skill_type, b.value, b.rem_ct) for b in self.buffs] if self.buffs else [],
            static_passives=self.static_passives,
            _stats_dirty=self._stats_dirty,
            _c_atk=self._c_atk,
            _c_crit_rate=self._c_crit_rate,
            _c_crit_dmg=self._c_crit_dmg,
            _c_ct_red=self._c_ct_red,
            _c_weight=self._c_weight,
            _c_dt_up=self._c_dt_up,
            _c_dt_dn=self._c_dt_dn,
            _c_named=self._c_named,
            _c_ex_rate=self._c_ex_rate,
            _c_over_rush=self._c_over_rush,
            _c_god_attr=self._c_god_attr,
            _c_has_transform=self._c_has_transform,
        )

    def _recompute_stat_cache(self) -> None:
        sp = self.static_passives
        atk = sp.atk_pct
        crit_r = sp.crit_rate_pct
        crit_d = sp.crit_dmg_pct
        ct_red = sp.ct_red_pct
        weight = sp.weight_mod_pct
        dt_up = sp.dmg_taken_up_pct
        dt_dn = sp.dmg_taken_down_pct
        ex_r = sp.ex_rate_pct
        over_rush = sp.has_over_rush
        god_attr = False
        has_transform = False
        named_seen = None
        named_total = 0.0
        if sp.named_debuffs:
            named_seen = set()
            for nt, nv in sp.named_debuffs:
                named_seen.add(nt)
                named_total += nv

        for b in self.buffs:
            st = b.skill_type
            if st == 300:
                atk += b.value
            elif st == 302:
                ct_red += b.value
            elif st == 357:
                crit_d += b.value
            elif st == 404:
                dt_up += b.value
            elif st == 301:
                crit_r += b.value
            elif st == 303:
                weight += b.value
            elif st == 304:
                dt_dn += b.value
            elif st == 339:
                ex_r += b.value
            elif st == 402:
                ct_red -= b.value
            elif st == 400:
                atk -= b.value
            elif st == 30043:
                over_rush = True
            elif st == 30006:
                god_attr = True
            elif st == 378:
                atk += b.value
                has_transform = True
            elif st in ATK_UP_TYPES:
                atk += b.value
            elif st in CRIT_RATE_TYPES:
                crit_r += b.value
            elif st in CRIT_DMG_TYPES:
                crit_d += b.value
            elif st in CT_RED_TYPES:
                ct_red += b.value
            elif st in WEIGHT_UP_TYPES:
                weight += b.value
            elif st in DMG_TAKEN_UP_TYPES:
                dt_up += b.value
            elif st in DMG_TAKEN_DOWN_TYPES:
                dt_dn += b.value
            elif st in EX_RATE_BUFF_TYPES:
                ex_r += b.value
            elif st in NAMED_DEBUFF_DEFAULTS:
                if named_seen is None:
                    named_seen = set()
                if st not in named_seen:
                    named_seen.add(st)
                    named_total += b.value if b.value > 0 else NAMED_DEBUFF_DEFAULTS[st]

        self._c_atk = atk
        base_crit_pct = (self.crit_rate / 100.0) if self.crit_rate > 100 else float(self.crit_rate)
        raw_crit = base_crit_pct + crit_r
        self._c_crit_rate = 100.0 if raw_crit >= 100.0 else (0.0 if raw_crit <= 0.0 else raw_crit)
        self._c_crit_dmg = crit_d
        self._c_ct_red = ct_red
        self._c_weight = weight
        self._c_dt_up = dt_up
        self._c_dt_dn = dt_dn
        self._c_named = named_total
        self._c_ex_rate = ex_r
        self._c_over_rush = over_rush
        self._c_god_attr = god_attr
        self._c_has_transform = has_transform
        self._stats_dirty = False

    def atk_pct_sum(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_atk

    def crit_rate_total(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_crit_rate

    def crit_dmg_pct(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_crit_dmg

    def ct_reduction_pct(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_ct_red

    def weight_mod_pct(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_weight

    def dmg_taken_up_pct(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_dt_up

    def dmg_taken_down_pct(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_dt_dn

    def named_debuff_pct(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_named

    def has_over_rush(self) -> bool:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_over_rush

    def has_god_attr(self) -> bool:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_god_attr

    def has_transform(self) -> bool:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_has_transform

    def consume_return_ct_fix(self) -> Optional[int]:
        """Consume an active 376 (MoveBackTargetFix) buff if present, returning the fixed return CT."""
        for i, b in enumerate(self.buffs):
            if b.skill_type == 376:
                val = max(1, int(round(b.value)))
                self.buffs.pop(i)
                self._stats_dirty = True
                return val
        return None

    def ex_rate_buff_sum(self) -> float:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return self._c_ex_rate

    def damage_cut_pct(
        self,
        attacker_attr: int = 0,
        attacker_camp: int = 0,
        rush_before: int = 0,
        is_unison: bool = False,
        is_critical: bool = False,
    ) -> float:
        cuts = self.static_passives.damage_cuts
        if not cuts:
            return 0.0
        return compute_damage_cut_pct(
            cuts,
            attacker_attr=attacker_attr,
            attacker_camp=attacker_camp,
            rush_before=rush_before,
            is_unison=is_unison,
            is_critical=is_critical,
            target_stunned=self.is_stun,
        )

    def battle_atk(self) -> int:
        if self._stats_dirty:
            self._recompute_stat_cache()
        return compute_battle_atk(self.base_atk, self._c_atk, self.is_charge)

    def add_buff(self, skill_type: int, value: float, duration_ct: int) -> None:
        if duration_ct <= 0:
            duration_ct = 999
        self._stats_dirty = True
        if skill_type in NAMED_DEBUFF_DEFAULTS:
            for b in self.buffs:
                if b.skill_type == skill_type:
                    if duration_ct > b.rem_ct:
                        b.rem_ct = duration_ct
                    if value > b.value:
                        b.value = value
                    return
            self.buffs.append(SimBuff(skill_type, value, duration_ct))
            return

        # Aggregate pure-additive timed buffs by (canonical_category, rem_ct) to prevent 100+ buff explosion
        canon = _ADDITIVE_BUFF_CANON.get(skill_type)
        if canon is not None:
            for b in self.buffs:
                if b.skill_type == canon and b.rem_ct == duration_ct:
                    b.value += value
                    return
            self.buffs.append(SimBuff(canon, value, duration_ct))
            return

        self.buffs.append(SimBuff(skill_type, value, duration_ct))

    def tick_buffs(self) -> List[SimBuff]:
        """Advance buff durations by 1 CT and return any buffs that just expired."""
        buffs = self.buffs
        if not buffs:
            return []
        has_expiring = False
        for b in buffs:
            rc = b.rem_ct
            if rc < 999:
                if rc > 1:
                    b.rem_ct = rc - 1
                else:
                    has_expiring = True
        if not has_expiring:
            return []
        expired: List[SimBuff] = []
        kept: List[SimBuff] = []
        for b in buffs:
            if b.rem_ct <= 1 and b.rem_ct < 999:
                expired.append(b)
            else:
                kept.append(b)
        self.buffs = kept
        self._stats_dirty = True
        return expired


@dataclass(slots=True)
class SimSister:
    slot: int
    unit_id: int
    name: str
    gauge_now: int = 0
    gauge_max: int = 200
    uses: int = 0
    skills: List[SimSkill] = field(default_factory=list)

    def clone(self) -> "SimSister":
        return SimSister(
            slot=self.slot,
            unit_id=self.unit_id,
            name=self.name,
            gauge_now=self.gauge_now,
            gauge_max=self.gauge_max,
            uses=self.uses,
            skills=self.skills,
        )


@dataclass
class WaveSpec:
    wave: int
    is_boss: bool
    enemy_hp: int
    enemy_max_hp: int
    enemy_stun_gauge: int
    enemy_base_ex: int
    enemies: List[SimUnit]


@dataclass
class ActionDecision:
    ct: int
    kind: str  # ATTACK | CHARGE | UNISON_WAIT
    leader_slot: int
    target_slot: int
    ex_choices: Dict[int, int] = field(default_factory=dict)  # unit slot -> 0(none) | 1(EX1) | 2(EX2)
    note: str = ""
    # Optional replay-only telemetry (empty during Beam Search)
    ex_skill_ids: Dict[int, int] = field(default_factory=dict)
    ex_skill_names: Dict[int, str] = field(default_factory=dict)
    ex_costs: Dict[int, int] = field(default_factory=dict)
    recorded_return_cts: Dict[int, int] = field(default_factory=dict)
    logged_actors: List[int] = field(default_factory=list)
    sister_triggers: List[int] = field(default_factory=list)
    hold_sisters: bool = False


@dataclass(slots=True)
class SimSegmentDetail:
    hit_kind: str
    attacker_slot: int
    attacker_name: str
    target_slot: int
    damage: int
    rush: int
    target_stunned: bool
    brackets: Dict[str, float]


@dataclass
class SimStepLog:
    ct: int
    decision: ActionDecision
    damage_dealt: int
    rush_after: int
    ex_after: int
    enemy_hp_after: int
    wave: int = 1
    ex_before: int = 0
    ex_overflow: int = 0
    actor_slots: List[int] = field(default_factory=list)
    return_cts: Dict[int, int] = field(default_factory=dict)
    active_buffs_summary: Dict[int, List[Tuple[int, float, int]]] = field(default_factory=dict)
    segments: List[SimSegmentDetail] = field(default_factory=list)
    # Detailed telemetry populated when record_details=True (WP-5 dual CT tables)
    rush_before: int = 0
    sister_names: List[str] = field(default_factory=list)
    unit_states_before: Dict[int, dict] = field(default_factory=dict)
    unit_states_after: Dict[int, dict] = field(default_factory=dict)
    ex_skills_used: Dict[int, dict] = field(default_factory=dict)
    return_ct_info: Dict[int, dict] = field(default_factory=dict)
    stun_broken: bool = False
    target_stunned: bool = False
    pulled_to_1ct: bool = False
    ex2plus_entered_slots: List[int] = field(default_factory=list)


@dataclass(slots=True)
class BattleState:
    ct: int = 0
    max_ct: int = 180
    wave: int = 1
    boost_pct: float = 0.0
    player_hp: int = 50000
    player_max_hp: int = 50000
    player_barrier_hp: int = 0
    player_overheal: int = 0
    enemy_hp: int = 1000000
    enemy_max_hp: int = 1000000
    infinite_hp: bool = False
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
    sisters: List[SimSister] = field(default_factory=list)
    pending_waves: List[WaveSpec] = field(default_factory=list)
    total_player_damage: int = 0
    max_turn_damage: int = 0
    max_single_hit: int = 0
    overkill_damage: int = 0
    max_rush: int = 0
    total_ex_overflow: int = 0
    done: bool = False
    result: str = "IN_PROGRESS"
    history: List[SimStepLog] = field(default_factory=list)
    recent_expirations: List[Tuple[int, int, int, float]] = field(default_factory=list)  # (ct, slot, skill_type, value)
    rng_cursor: int = 0
    return_ct_cursor: int = 0
    enemy_rng_cursor: int = 0
    _over_rush_cap: Optional[int] = None

    def clone(self) -> "BattleState":
        return BattleState(
            ct=self.ct,
            max_ct=self.max_ct,
            wave=self.wave,
            boost_pct=self.boost_pct,
            player_hp=self.player_hp,
            player_max_hp=self.player_max_hp,
            player_barrier_hp=self.player_barrier_hp,
            player_overheal=self.player_overheal,
            enemy_hp=self.enemy_hp,
            enemy_max_hp=self.enemy_max_hp,
            infinite_hp=self.infinite_hp,
            player_ex=self.player_ex,
            enemy_ex=self.enemy_ex,
            player_rush=self.player_rush,
            enemy_rush=self.enemy_rush,
            enemy_stun_gauge=self.enemy_stun_gauge,
            enemy_max_stun_gauge=self.enemy_max_stun_gauge,
            player_stun_gauge=self.player_stun_gauge,
            player_max_stun_gauge=self.player_max_stun_gauge,
            allies=[u.clone() for u in self.allies],
            enemies=[u.clone() for u in self.enemies],
            sisters=[s.clone() for s in self.sisters],
            pending_waves=self.pending_waves,  # immutable wave templates; sliced on transition
            total_player_damage=self.total_player_damage,
            max_turn_damage=self.max_turn_damage,
            max_single_hit=self.max_single_hit,
            overkill_damage=self.overkill_damage,
            max_rush=self.max_rush,
            total_ex_overflow=self.total_ex_overflow,
            done=self.done,
            result=self.result,
            history=list(self.history),
            recent_expirations=list(self.recent_expirations[-16:]),
            rng_cursor=self.rng_cursor,
            return_ct_cursor=self.return_ct_cursor,
            enemy_rng_cursor=self.enemy_rng_cursor,
            _over_rush_cap=self._over_rush_cap,
        )

    def refresh_over_rush_cap(self) -> int:
        cap = OVER_RUSH_CAP if any(u.has_over_rush() for u in self.allies) else STANDARD_RUSH_CAP
        self._over_rush_cap = cap
        return cap

    def over_rush_cap(self) -> int:
        if self._over_rush_cap is None:
            return self.refresh_over_rush_cap()
        return self._over_rush_cap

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


def _add_player_ex(state: BattleState, gain: int) -> int:
    """Add EX to player gauge capped at EX_GAUGE_CAP, returning overflow amount."""
    if gain <= 0:
        return 0
    raw = state.player_ex + gain
    overflow = max(0, raw - EX_GAUGE_CAP)
    state.player_ex = min(EX_GAUGE_CAP, raw)
    state.total_ex_overflow += overflow
    return overflow


def _try_advance_wave(state: BattleState) -> bool:
    """
    Multi-wave transition rule:
      - Preserves exact ally ct_pos, player_hp, player_ex, player_rush, ally buffs.
      - Accumulates enemy_ex = prev_enemy_ex + sum(new_wave_base_ex).
      - Spawns next wave's enemies & resets enemy stun gauge.
    Returns True if a new wave was loaded, False if this was the final wave (WIN).
    """
    if not state.pending_waves:
        state.done = True
        state.result = "WIN"
        return False

    nxt = state.pending_waves[0]
    state.pending_waves = state.pending_waves[1:]
    state.wave = nxt.wave
    state.enemy_hp = nxt.enemy_hp
    state.enemy_max_hp = nxt.enemy_max_hp
    state.enemy_stun_gauge = nxt.enemy_stun_gauge
    state.enemy_max_stun_gauge = nxt.enemy_stun_gauge
    state.enemy_ex = min(EX_GAUGE_CAP, state.enemy_ex + nxt.enemy_base_ex)
    state.enemies = [e.clone() for e in nxt.enemies]
    return True


def sample_base_ct(
    unit: SimUnit,
    recorded_base_cts: Optional[List[int]],
    cursor: int,
    mode: str = "avg",
) -> Tuple[int, int]:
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
    """Advance discrete CT ticks (1 CT = 1 Tick) until at least one unit arrives at 0 CT or battle ends."""
    while not state.done:
        if not state.infinite_hp and state.enemy_hp <= 0:
            if not _try_advance_wave(state):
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
            expired = u.tick_buffs()
            if u.is_player and expired:
                over_rush_expired = False
                for b in expired:
                    state.recent_expirations.append((state.ct, u.slot, b.skill_type, b.value))
                    if b.skill_type == 30043:
                        over_rush_expired = True
                if len(state.recent_expirations) > 32:
                    state.recent_expirations = state.recent_expirations[-32:]
                if over_rush_expired:
                    state.refresh_over_rush_cap()


def resolve_enemy_turn(
    state: BattleState,
    base_ct_mode: str = "avg",
    recorded_enemy_return_cts: Optional[List[int]] = None,
) -> None:
    arrived = state.arrived_enemies()
    if not arrived:
        return
    allies = state.alive_allies()
    if not allies:
        state.done = True
        state.result = "LOSE"
        return

    # Front-most / leftmost alive ally as primary target
    target = allies[0]
    for e in arrived:
        compat = attribute_compatibility(e.attr, target.attr, False)
        brackets = build_brackets(
            skill_base_pct=100.0,
            is_critical=False,
            compatibility=compat,
            target_stunned=target.is_stun,
            dmg_taken_down_pct=target.dmg_taken_down_pct(),
            rush_count=max(1, state.enemy_rush),
        )
        dmg = compute_damage(e.battle_atk(), brackets, EXPECTED_ROLL)
        state.enemy_rush += 1

        # Barrier absorbs damage before Overheal & HP; full barrier absorption protects Rush!
        fully_absorbed_by_barrier = False
        rem_dmg = dmg
        if state.player_barrier_hp > 0:
            if state.player_barrier_hp >= rem_dmg:
                state.player_barrier_hp -= rem_dmg
                rem_dmg = 0
                fully_absorbed_by_barrier = True
            else:
                rem_dmg -= state.player_barrier_hp
                state.player_barrier_hp = 0

        # Overheal absorbs remaining damage before base HP, BUT Overheal damage STILL breaks Rush!
        if rem_dmg > 0 and state.player_overheal > 0:
            if state.player_overheal >= rem_dmg:
                state.player_overheal -= rem_dmg
                rem_dmg = 0
            else:
                rem_dmg -= state.player_overheal
                state.player_overheal = 0

        if rem_dmg > 0:
            state.player_hp = max(0, state.player_hp - rem_dmg)

        # Rush preservation rule: DEF role (role == 4) OR full barrier absorption preserves Rush
        if not fully_absorbed_by_barrier and target.role != 4:
            state.player_rush = 0

        if target.is_waiting_unison:
            target.is_waiting_unison = False
        kb = compute_knockback(NORMAL_ATTACK_BASE_KB, compat, target.weight, target.weight_mod_pct(), target.is_charge)
        target.is_charge = False
        target.ct_pos = clamp_ct(target.ct_pos + kb)

        # Non-DEF ally gains EX on hit (~divisor 10)
        if target.role != 4:
            _add_player_ex(state, compute_ex_gain(target.ex_rate, target.ex_rate_buff_sum(), EX_DIVISORS.get("non_def_hit", 10.0)))

        if recorded_enemy_return_cts and state.enemy_rng_cursor < len(recorded_enemy_return_cts):
            e.ct_pos = clamp_ct(recorded_enemy_return_cts[state.enemy_rng_cursor])
            state.enemy_rng_cursor += 1
        else:
            base_ct, state.enemy_rng_cursor = sample_base_ct(e, None, state.enemy_rng_cursor, base_ct_mode)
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
        for u in p_arr:
            u.ct_pos = RUMBLE_WINNER_RETREAT_CT
            _add_player_ex(state, compute_ex_gain(u.ex_rate, u.ex_rate_buff_sum(), EX_DIVISORS.get("rumble_win", 5.0)))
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
            if u.role != 4:
                state.player_rush = 0


def _apply_enemy_damage(state: BattleState, dmg: int) -> None:
    if dmg <= 0:
        return
    state.total_player_damage += dmg
    if dmg > state.max_single_hit:
        state.max_single_hit = dmg
    if state.infinite_hp:
        if state.total_player_damage > state.enemy_max_hp:
            state.overkill_damage = state.total_player_damage - state.enemy_max_hp
        state.enemy_hp = max(1, state.enemy_hp - dmg)
        return
    if state.enemy_hp > 0:
        if dmg > state.enemy_hp:
            ok = dmg - state.enemy_hp
            if ok > state.overkill_damage:
                state.overkill_damage = ok
            state.enemy_hp = 0
        else:
            state.enemy_hp -= dmg
    else:
        state.overkill_damage += dmg


def _apply_stun_hit(state: BattleState, target: SimUnit, sub_stars: int) -> bool:
    """Subtract stun stars. Returns True if this hit triggered Stun Break."""
    if target.is_stun or sub_stars <= 0:
        return False
    state.enemy_stun_gauge -= sub_stars
    if state.enemy_stun_gauge <= 0:
        state.enemy_stun_gauge = state.enemy_max_stun_gauge
        target.is_stun = True
        target.stun_wt = compute_stun_duration_ct(target.is_boss, target.stun_count)
        target.stun_count += 1
        return True
    return False


def _brackets_dict(b) -> Dict[str, float]:
    return {
        "A": round(b.A, 4),
        "B": round(b.B, 4),
        "C": round(b.C, 4),
        "D": round(b.D, 4),
        "E": round(b.E, 4),
        "F": round(b.F, 4),
        "G": round(b.G, 4),
        "H": round(b.H, 4),
        "I": round(b.I, 4),
    }


def _apply_cond_met(ef: SimEffect, alive_allies: List[SimUnit]) -> bool:
    at = ef.apply_type
    if at == 0:
        return True
    if at == 37 and ef.apply_v1 > 0 and ef.apply_v2 > 0:
        bit = 1 << (ef.apply_v1 - 1)
        cnt = 0
        for a in alive_allies:
            if unit_matches_bitmask(2, bit, a.attr, a.camp, a.sub_races):
                cnt += 1
        return cnt >= ef.apply_v2
    if at == 53 and ef.apply_v2 > 0 and ef.apply_v3 > 0:
        cnt = 0
        for a in alive_allies:
            if unit_matches_bitmask(2, ef.apply_v2, a.attr, a.camp, a.sub_races):
                cnt += 1
        return cnt >= ef.apply_v3
    return True


def _execute_ex_skill(
    state: BattleState,
    actor: SimUnit,
    skill: SimSkill,
    primary_target: SimUnit,
    unison_allies: List[SimUnit],
    seg_out: Optional[List[SimSegmentDetail]],
    is_sister_or_trigger: bool = False,
) -> Tuple[int, int]:
    """
    Execute an EX skill following exact TSK timing order:
      Pass 1: pre-damage buffs, debuffs, barrier/heal, EX gain, pull forward, stun gauge down
      Pass 2: multi-hit damage segments (each hit increments RUSH and checks mid-hit stun)
      Pass 3: post-damage knockback, warp, forced move, forced stun
    Returns (total_damage, ex_overflow).
    """
    if state.player_ex < skill.cost_ex:
        return 0, 0
    state.player_ex -= skill.cost_ex
    ex_overflow = 0

    alive_allies = state.alive_allies()
    alive_enemies = state.alive_enemies()
    eff_pow = 1.0 if is_sister_or_trigger else actor.skill_power_mult

    # Fast-path: only allocate resolved_effects when skill actually contains a 707 IndividualOverWrite
    raw_efs = skill.effects
    has_707 = False
    for _ef in raw_efs:
        if _ef.effect_type == 707:
            has_707 = True
            break
    if not has_707:
        resolved_effects = raw_efs
    else:
        resolved_effects = []
        n_efs = len(raw_efs)
        idx_ef = 0
        while idx_ef < n_efs:
            ef = raw_efs[idx_ef]
            if ef.effect_type in (703, 707):
                resolved_effects.append(ef)
                idx_ef += 1
                continue
            if (
                idx_ef + 1 < n_efs
                and raw_efs[idx_ef + 1].effect_type == 707
                and raw_efs[idx_ef + 1].v1 > ef.v1
                and (raw_efs[idx_ef + 1].target == ef.target or raw_efs[idx_ef + 1].target == 0)
            ):
                ov_ef = raw_efs[idx_ef + 1]
                cond_met = (
                    ov_ef.apply_type == 39
                    or actor.stack_level > 0
                    or actor.is_awakening
                    or len(alive_allies) >= 5
                )
                if cond_met:
                    ef = SimEffect(
                        effect_type=ef.effect_type,
                        v1=ov_ef.v1,
                        v2=ov_ef.v2 if ov_ef.v2 > 0 else ef.v2,
                        v3=ov_ef.v3 if ov_ef.v3 > 0 else ef.v3,
                        time=ov_ef.time if ov_ef.time > 0 else ef.time,
                        target=ef.target,
                        target_val=ef.target_val,
                        target_val2=ef.target_val2,
                        apply_type=ef.apply_type,
                    )
                resolved_effects.append(ef)
                idx_ef += 2
                continue
            resolved_effects.append(ef)
            idx_ef += 1

    # Pass 1: Pre-damage buffs / debuffs / EX / pull / generic stack & form opcodes
    for ef in resolved_effects:
        if not _apply_cond_met(ef, alive_allies):
            continue
        et = ef.effect_type
        val_scaled = compute_dynamic_effect_pct(
            et,
            ef.v1,
            ef.v2,
            ef.v3,
            alive_allies,
            caster_stack_level=actor.stack_level,
            caster_skill_power_mult=eff_pow,
            caster_role=actor.role,
        )
        dur = ef.time if ef.time > 0 else 20

        if et in OVERWRITE_FORM_TYPES:
            # Generic OverWrite / ModeChange form toggle (717/720 standalone; 703/707 only for gauge-less units)
            if et not in (703, 707):
                targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
                for ally in targets:
                    if ally.specific_skills and ally.spec_gauge_max <= 0:
                        ally.is_awakening = True
        elif et in STACK_LEVEL_TYPES:
            # Generic stack counter (ExplosionLv 746/747, RevelationLv 751/752, etc.)
            if et == 746:
                actor.stack_max = max(actor.stack_max, ef.v2 if ef.v2 > 0 else 10)
                if ef.v1 != 0:
                    actor.stack_level = max(0, min(actor.stack_max, actor.stack_level + ef.v1))
                elif actor.stack_level == 0:
                    actor.stack_level = 1
            elif et == 747:
                step = (ef.v1 * 5) if (is_sister_or_trigger and ef.v1 == 1) else (ef.v1 if ef.v1 != 0 else 1)
                actor.stack_level = max(0, min(actor.stack_max, actor.stack_level + step))
            else:
                delta_lv = ef.v1 if ef.v1 != 0 else 1
                if et == 751 and ef.v3 > 0:
                    actor.stack_max = max(actor.stack_max, ef.v3)
                    delta_lv = ef.v2 if ef.v2 > 0 else 1
                actor.stack_level = max(0, min(actor.stack_max, actor.stack_level + delta_lv))
        elif et == 750:  # MoveShbNote: advances ExplosionLv when Explosion note is active
            if actor.stack_level > 0:
                actor.stack_level = min(actor.stack_max, actor.stack_level + 1)
        elif et == 749:  # SetShbNote: initializes Explosion note
            if actor.stack_level < 5:
                actor.stack_level = min(actor.stack_max, actor.stack_level + 5)
        elif et == 376:  # MoveBackTargetFix (fixes target's next return_ct to v1)
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            fix_ct = ef.v1 if ef.v1 > 0 else 1
            for ally in targets:
                ally.add_buff(376, float(fix_ct), max(1, dur))
        elif et == 30006:  # GodAttr (always Elemental Advantage C=1.5+adv%)
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            for ally in targets:
                ally.add_buff(30006, 1.0, dur)
        elif et == 2012:  # Sister Unison EX gain multiplier (+v1/100 %, e.g. 5000 -> +50% Unison EX)
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            for ally in targets:
                ally.add_buff(2012, val_scaled, max(1, dur))
        elif et == 716:  # TargetExSkkillRelease (remove buff skill_type == v1)
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            for ally in targets:
                if ef.v1 > 0:
                    before_n = len(ally.buffs)
                    ally.buffs = [b for b in ally.buffs if b.skill_type != ef.v1]
                    if len(ally.buffs) != before_n:
                        ally._stats_dirty = True
        elif (
            et in ATK_UP_TYPES
            or et in CRIT_RATE_TYPES
            or et in CRIT_DMG_TYPES
            or et in CT_RED_TYPES
            or et in WEIGHT_UP_TYPES
            or et in DMG_TAKEN_DOWN_TYPES
            or et in EX_RATE_BUFF_TYPES
            or et == 30043
        ):
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            for ally in targets:
                ally.add_buff(et, val_scaled, dur)
            if et == 30043 and targets:
                state._over_rush_cap = OVER_RUSH_CAP
        elif et == 335:  # Self/Ally Charge
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            for ally in targets:
                ally.is_charge = True
        elif et in BARRIER_TYPES:
            if ef.v1 > 0:
                state.player_barrier_hp = max(state.player_barrier_hp, int(state.player_max_hp * (ef.v1 / 10000.0)))
        elif et in HEAL_TYPES:
            heal_amt = int(state.player_max_hp * (ef.v1 / 10000.0)) if ef.v1 > 0 else 0
            if heal_amt > 0:
                new_hp = state.player_hp + heal_amt
                if new_hp > state.player_max_hp:
                    state.player_overheal += new_hp - state.player_max_hp
                    state.player_hp = state.player_max_hp
                else:
                    state.player_hp = new_hp
        elif et in STUN_RECOVERY_TYPES:
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            for ally in targets:
                ally.is_stun = False
                ally.stun_wt = 0
        elif et in DMG_TAKEN_UP_TYPES or et in NAMED_DEBUFF_DEFAULTS:
            targets = resolve_enemy_targets(ef.target, primary_target, alive_enemies)
            for en in targets:
                en.add_buff(et, val_scaled, dur)
        elif et in PULL_FORWARD_TYPES:
            pull = abs(ef.v1) if ef.v1 != 0 else 5
            if et == 706:  # NoteOperateCharaCount scales with party size
                pull = abs(ef.v1) * max(1, len(alive_allies)) if ef.v1 != 0 else 5
            targets = resolve_ally_targets(ef.target, actor, alive_allies, unison_allies, ef.target_val, ef.target_val2)
            # Post-return awakening triggers (e.g. 10010054 tgt=61) also pull the actor itself when ct_pos > 0
            if is_sister_or_trigger and ef.target == 61 and actor.ct_pos > 0 and actor not in targets:
                targets = [actor] + list(targets)
            for ally in targets:
                if ally.slot != actor.slot or (is_sister_or_trigger and ally.ct_pos > 0):
                    ally.ct_pos = apply_pull_forward(ally.ct_pos, pull, ally.is_stun)
        elif et in EX_GAUGE_UP_TYPES:
            if et == 718 and 0 < ef.v1 <= 10:  # AddSubExGauge (spec gauge recharge cap handled at unit init)
                pass
            else:
                ex_overflow += _add_player_ex(state, max(0, ef.v1))
        elif et in STUN_GAUGE_DOWN_TYPES:
            sub = max(1, ef.v1) if ef.v1 > 0 else 1
            for en in resolve_enemy_targets(ef.target, primary_target, alive_enemies):
                _apply_stun_hit(state, en, sub)

    # Pass 2: Damage segments (multi-hit increments RUSH per hit!)
    total_dmg = 0
    for ef in resolved_effects:
        et = ef.effect_type
        if et in ATTACK_EFFECT_TYPES:
            hits = max(1, ef.v2) if et in MULTI_HIT_ATTACK_TYPES else 1
            targets = resolve_enemy_targets(ef.target, primary_target, alive_enemies)
            actor_god = actor.has_god_attr()
            transform_mult = 1.21 if actor.has_transform() else 1.0
            for en in targets:
                compat = 1 if actor_god else attribute_compatibility(actor.attr, en.attr, True)
                crit_p = actor.crit_rate_total() / 100.0
                is_crit = crit_p >= 0.5
                for _ in range(hits):
                    rush_before = state.player_rush
                    state.player_rush += 1
                    state.max_rush = max(state.max_rush, state.player_rush)
                    if et == 112:  # AttackRushRate: base v1 + v2 * min(100, rush)
                        raw_pct = (float(ef.v1) + float(ef.v2) * min(100, rush_before)) / 100.0
                    elif et == 119:  # AttackSkillCount: base v1 + v2 * min(2, ex_cast_count)
                        raw_pct = (float(ef.v1) + float(ef.v2) * min(2, actor.ex_cast_count)) / 100.0
                    else:
                        raw_pct = (float(ef.v1) / 100.0) if ef.v1 > 0 else 200.0
                    # Apply universal 801 skill-power multiplier (skip pre-scaled v3>=3 multi-hit variants)
                    pow_mult = 1.0 if (et == 101 and ef.v3 >= 3) else eff_pow
                    per_hit_pct = raw_pct * pow_mult * transform_mult
                    use_exp_crit = actor.crit_rate > 100
                    b = build_brackets(
                        skill_base_pct=per_hit_pct,
                        is_critical=(crit_p > 0.0) if use_exp_crit else is_crit,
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
                        damage_cut_pct=en.damage_cut_pct(actor.attr, actor.camp, rush_before, False, is_crit),
                    )
                    if use_exp_crit and 0.0 < crit_p < 1.0:
                        b.B = crit_p * b.B + (1.0 - crit_p) * 1.0
                    dmg = compute_damage(actor.battle_atk(), b, EXPECTED_ROLL)
                    total_dmg += dmg
                    _apply_enemy_damage(state, dmg)
                    if seg_out is not None:
                        seg_out.append(
                            SimSegmentDetail(
                                hit_kind="Skill",
                                attacker_slot=actor.slot,
                                attacker_name=actor.name,
                                target_slot=en.slot,
                                damage=dmg,
                                rush=state.player_rush,
                                target_stunned=en.is_stun,
                                brackets=_brackets_dict(b),
                            )
                        )
                    if et == 107:  # StunAttack reduces stun stars per hit
                        _apply_stun_hit(state, en, max(1, ef.v2))

    # Pass 3: Knockback / Warp / Forced Move / Forced Stun (apply AFTER damage per TSK rules!)
    for ef in resolved_effects:
        et = ef.effect_type
        if et in KNOCKBACK_TYPES:
            kb_base = ef.v1 if ef.v1 > 0 else 5
            for en in resolve_enemy_targets(ef.target, primary_target, alive_enemies):
                compat = attribute_compatibility(actor.attr, en.attr, True)
                kb = compute_knockback(kb_base, compat, en.weight, en.weight_mod_pct(), en.is_charge)
                en.ct_pos = clamp_ct(en.ct_pos + kb)
        elif et in FORCE_MOVE_TYPES:
            for en in resolve_enemy_targets(ef.target, primary_target, alive_enemies):
                en.ct_pos = apply_forced_push_back(en.ct_pos, max(1, ef.v1))
        elif et in WARP_TYPES:
            if et == 205 and alive_enemies:  # WarpToRearmostEnemy
                rear = max(e.ct_pos for e in alive_enemies)
                for en in resolve_enemy_targets(ef.target, primary_target, alive_enemies):
                    en.ct_pos = clamp_ct(rear)
            elif ef.v1 > 0:
                for en in resolve_enemy_targets(ef.target, primary_target, alive_enemies):
                    en.ct_pos = clamp_ct(ef.v1)
        elif et == 405:  # ForceStun (applies AFTER trigger skill damage; refreshes stun_wt if already stunned)
            for en in resolve_enemy_targets(ef.target, primary_target, alive_enemies):
                if not en.is_stun:
                    en.is_stun = True
                    en.stun_wt = compute_stun_duration_ct(en.is_boss, en.stun_count)
                    en.stun_count += 1
                else:
                    en.stun_wt = max(en.stun_wt, compute_stun_duration_ct(en.is_boss, max(0, en.stun_count - 1)))

    if not is_sister_or_trigger:
        actor.ex_cast_count += 1

    return total_dmg, ex_overflow


def _snapshot_unit_states(allies: List[SimUnit]) -> Dict[int, dict]:
    snap: Dict[int, dict] = {}
    for u in allies:
        snap[u.slot] = {
            "slot": u.slot,
            "name": u.name,
            "ct_pos": int(u.ct_pos),
            "dead": bool(u.dead),
            "is_stun": bool(u.is_stun),
            "stun_wt": int(u.stun_wt),
            "is_charge": bool(u.is_charge),
            "is_waiting_unison": bool(u.is_waiting_unison),
            "is_awakening": bool(u.is_awakening),
            "spec_g": int(u.spec_gauge_now),
            "spec_max": int(u.spec_gauge_max),
            "fastest_ct_lock": bool(u.fastest_ct_lock),
            "min_wt": int(u.min_wt),
            "max_wt": int(u.max_wt),
            "ct_red_pct": round(float(u.ct_reduction_pct()), 2),
        }
    return snap


def apply_player_decision(
    state: BattleState,
    decision: ActionDecision,
    recorded_base_cts: Optional[List[int]] = None,
    base_ct_mode: str = "avg",
    recorded_return_cts: Optional[List[int]] = None,
    record_details: bool = True,
) -> BattleState:
    """Execute one player decision at the current 0 CT arrival on a cloned or live BattleState."""
    arrived = state.arrived_allies()
    if not arrived:
        return state

    enemies = state.alive_enemies()
    if not enemies:
        if not _try_advance_wave(state):
            return state
        enemies = state.alive_enemies()

    target = next((e for e in enemies if e.slot == decision.target_slot), enemies[0])
    ex_before = state.player_ex
    step_rush_before = state.player_rush
    step_ex_overflow = 0
    turn_dmg = 0
    segs: Optional[List[SimSegmentDetail]] = [] if record_details else None
    unit_states_before = _snapshot_unit_states(state.allies) if record_details else {}
    enemy_stun_before = {e.slot: e.is_stun for e in enemies} if record_details else {}
    target_stunned_before = bool(target.is_stun)
    sister_names_fired: List[str] = []
    ex_skills_used: Dict[int, dict] = {}
    return_ct_info: Dict[int, dict] = {}
    buffs_snapshot = (
        {
            u.slot: [(b.skill_type, b.value, b.rem_ct) for b in u.buffs]
            for u in arrived
        }
        if record_details
        else {}
    )

    if decision.kind == "UNISON_WAIT":
        wait_start_ct = state.ct
        waiting_slots = {u.slot for u in arrived}
        for u in arrived:
            u.is_waiting_unison = True
        # Hold waiting allies at 0 CT until the next non-waiting ally arrives, an enemy arrives, or max_ct
        while state.ct < state.max_ct:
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
                expired = u.tick_buffs()
                if u.is_player and expired:
                    over_rush_expired = False
                    for b in expired:
                        state.recent_expirations.append((state.ct, u.slot, b.skill_type, b.value))
                        if b.skill_type == 30043:
                            over_rush_expired = True
                    if over_rush_expired:
                        state.refresh_over_rush_cap()
            new_ally = any(
                not u.dead and not u.is_stun and u.ct_pos <= 0 and u.slot not in waiting_slots
                for u in state.allies
            )
            if new_ally or state.arrived_enemies():
                break
        for u in arrived:
            u.is_waiting_unison = False
        state.history.append(
            SimStepLog(
                ct=wait_start_ct,
                decision=decision,
                damage_dealt=0,
                rush_after=state.player_rush,
                ex_after=state.player_ex,
                enemy_hp_after=state.enemy_hp,
                wave=state.wave,
                ex_before=ex_before,
                ex_overflow=0,
                actor_slots=[u.slot for u in arrived],
                active_buffs_summary=buffs_snapshot,
                rush_before=step_rush_before,
                unit_states_before=unit_states_before,
                unit_states_after=_snapshot_unit_states(state.allies) if record_details else {},
                target_stunned=target_stunned_before,
            )
        )
        return state

    if decision.kind == "CHARGE":
        charge_cts = [u.charge_wt for u in arrived]
        retreat = compute_charge_retreat_ct(charge_cts, 0.0)
        ret_map: Dict[int, int] = {}
        for u in arrived:
            u.is_charge = True
            u.ct_pos = retreat
            ret_map[u.slot] = retreat
            if record_details:
                return_ct_info[u.slot] = {"ct": retreat, "min_ct": retreat, "max_ct": retreat, "locked": True}
            step_ex_overflow += _add_player_ex(
                state,
                compute_ex_gain(u.ex_rate, u.ex_rate_buff_sum(), EX_DIVISORS.get("charge", 1.5)),
            )
        state.history.append(
            SimStepLog(
                ct=state.ct,
                decision=decision,
                damage_dealt=0,
                rush_after=state.player_rush,
                ex_after=state.player_ex,
                enemy_hp_after=state.enemy_hp,
                wave=state.wave,
                ex_before=ex_before,
                ex_overflow=step_ex_overflow,
                actor_slots=[u.slot for u in arrived],
                return_cts=ret_map,
                active_buffs_summary=buffs_snapshot,
                rush_before=step_rush_before,
                unit_states_before=unit_states_before,
                unit_states_after=_snapshot_unit_states(state.allies) if record_details else {},
                return_ct_info=return_ct_info,
                target_stunned=target_stunned_before,
            )
        )
        return state

    # ATTACK (+ optional EX1 / EX2 per actor in Unison order: leader first, then left-to-right)
    ordered = sorted(arrived, key=lambda u: (0 if u.slot == decision.leader_slot else 1, u.slot))
    leader = ordered[0]
    is_unison = len(ordered) >= 2
    ex_casts_in_turn = 0
    ex1_casts_in_turn = 0
    ex2_casts_in_turn = 0
    ex_cast_slots = set()
    just_reset_spec = set()

    # Pre-turn Sister activations (recorded replay OR explicit Beam Search sister_triggers)
    sis_fired_in_turn = 0
    if decision.sister_triggers and state.sisters:
        if decision.logged_actors:
            # Recorded replay: advance sister gauges proportionally before matching logged triggers
            for sis in state.sisters:
                sis.gauge_now += 35 * len(ordered)
        used_this_turn = set()
        for s_slot in decision.sister_triggers:
            sis = None
            if decision.logged_actors:
                if (
                    0 <= s_slot < len(state.sisters)
                    and s_slot not in used_this_turn
                    and state.sisters[s_slot].gauge_now >= 40
                ):
                    sis = state.sisters[s_slot]
                else:
                    avail = [s for s in state.sisters if s.slot not in used_this_turn] or state.sisters
                    sis = max(avail, key=lambda s: (s.gauge_now, -s.uses, -s.slot))
            else:
                # Forward sim / Beam Search: only fire if explicitly requested sister is actually ready
                if (
                    0 <= s_slot < len(state.sisters)
                    and s_slot not in used_this_turn
                    and state.sisters[s_slot].gauge_max > 0
                    and state.sisters[s_slot].gauge_now >= state.sisters[s_slot].gauge_max
                ):
                    sis = state.sisters[s_slot]
            if sis is not None and sis.skills:
                used_this_turn.add(sis.slot)
                sis.gauge_now = max(0, sis.gauge_now - max(1, sis.gauge_max))
                sis.uses += 1
                sis_fired_in_turn += 1
                if record_details:
                    sister_names_fired.append(sis.name or f"Sister{sis.slot + 1}")
                sis_sk = SimSkill(
                    skill_id=sis.skills[0].skill_id,
                    name=sis.skills[0].name,
                    cost_ex=0,
                    effects=sis.skills[0].effects,
                )
                s_dmg, s_ovf = _execute_ex_skill(state, leader, sis_sk, target, ordered, segs, is_sister_or_trigger=True)
                turn_dmg += s_dmg
                step_ex_overflow += s_ovf
    elif state.sisters and decision.logged_actors:
        for sis in state.sisters:
            sis.gauge_now += 35 * len(ordered)
    elif state.sisters and ordered and not decision.hold_sisters:
        # Beam Search / forward sim: fire any already-ready Sister BEFORE EX skills (matches real game timing!)
        for sis in state.sisters:
            if sis.gauge_max > 0 and sis.gauge_now >= sis.gauge_max and sis.skills:
                sis.gauge_now -= sis.gauge_max
                sis.uses += 1
                sis_fired_in_turn += 1
                if record_details:
                    sister_names_fired.append(sis.name or f"Sister{sis.slot + 1}")
                sis_sk = SimSkill(
                    skill_id=sis.skills[0].skill_id,
                    name=sis.skills[0].name,
                    cost_ex=0,
                    effects=sis.skills[0].effects,
                )
                s_dmg, s_ovf = _execute_ex_skill(state, leader, sis_sk, target, ordered, segs, is_sister_or_trigger=True)
                turn_dmg += s_dmg
                step_ex_overflow += s_ovf

    for actor_idx, actor in enumerate(ordered):
        # 1. Normal attack first
        compat = 1 if actor.has_god_attr() else attribute_compatibility(actor.attr, target.attr, True)
        rush_before = state.player_rush
        state.player_rush += 1
        state.max_rush = max(state.max_rush, state.player_rush)
        crit_p = actor.crit_rate_total() / 100.0
        is_crit = crit_p >= 0.5
        use_exp_crit = actor.crit_rate > 100
        b = build_brackets(
            skill_base_pct=100.0,
            is_critical=(crit_p > 0.0) if use_exp_crit else is_crit,
            crit_dmg_buff_pct=actor.crit_dmg_pct(),
            compatibility=compat,
            adv_dmg_buff_pct=actor.passive_adv_dmg_pct,
            target_stunned=target.is_stun,
            stun_dmg_buff_pct=actor.passive_stun_dmg_pct,
            dmg_taken_up_pct=target.dmg_taken_up_pct(),
            dmg_taken_down_pct=target.dmg_taken_down_pct(),
            named_debuff_pct=target.named_debuff_pct(),
            rush_count=state.player_rush,
            rush_cap=state.over_rush_cap(),
            event_boost_pct=state.boost_pct,
            damage_cut_pct=target.damage_cut_pct(actor.attr, actor.camp, rush_before, False, is_crit),
        )
        if use_exp_crit and 0.0 < crit_p < 1.0:
            b.B = crit_p * b.B + (1.0 - crit_p) * 1.0
        norm_dmg = compute_damage(actor.battle_atk(), b, EXPECTED_ROLL)
        turn_dmg += norm_dmg
        _apply_enemy_damage(state, norm_dmg)
        if segs is not None:
            segs.append(
                SimSegmentDetail(
                    hit_kind="Normal",
                    attacker_slot=actor.slot,
                    attacker_name=actor.name,
                    target_slot=target.slot,
                    damage=norm_dmg,
                    rush=state.player_rush,
                    target_stunned=target.is_stun,
                    brackets=_brackets_dict(b),
                )
            )

        # Mid-Unison stun break: normal attack reduces stun (-1*, DEF -2*) so subsequent actors/EX/Unison hit stunned!
        _apply_stun_hit(state, target, 2 if actor.role == 4 else 1)

        kb = compute_knockback(NORMAL_ATTACK_BASE_KB, compat, target.weight, target.weight_mod_pct(), target.is_charge)
        target.ct_pos = clamp_ct(target.ct_pos + kb)

        divisor = EX_DIVISORS.get("charged_attack", 3.0) if actor.is_charge else EX_DIVISORS.get("normal", 3.75)
        step_ex_overflow += _add_player_ex(state, compute_ex_gain(actor.ex_rate, actor.ex_rate_buff_sum(), divisor))

        # 2. Optional EX1 / EX2 (uses exact recorded skill when replaying, else active_ex_skills())
        ex_choice = decision.ex_choices.get(actor.slot, 0)
        act_skills = actor.active_ex_skills()
        if ex_choice > 0 and (act_skills or actor.specific_skills):
            chosen_skill = None
            rec_sid = decision.ex_skill_ids.get(actor.slot, 0)
            rec_sname = decision.ex_skill_names.get(actor.slot, "")
            rec_cost = decision.ex_costs.get(actor.slot)
            all_cand = list(actor.skills) + list(actor.specific_skills)
            if rec_sid > 0:
                chosen_skill = next((s for s in all_cand if s.skill_id == rec_sid), None)
            if chosen_skill is None and rec_sname:
                chosen_skill = next((s for s in all_cand if s.name and (s.name == rec_sname or rec_sname.endswith(s.name))), None)
            if chosen_skill is None:
                if ex_choice == 2 and len(act_skills) >= 2:
                    chosen_skill = act_skills[1]
                elif len(act_skills) >= 1:
                    chosen_skill = act_skills[0]
            if chosen_skill is not None:
                is_spec_cast = bool(chosen_skill in actor.specific_skills and chosen_skill not in actor.skills)
                # If a specific/awakening EX is fired in replay before gauge crossed spec_max, fire entry triggers first
                if is_spec_cast and not actor.is_awakening and actor.awakening_triggers:
                    for trig in actor.awakening_triggers:
                        trig_sk = SimSkill(skill_id=trig.skill_id, name=trig.name, cost_ex=0, effects=trig.effects)
                        t_dmg, t_ovf = _execute_ex_skill(state, actor, trig_sk, target, ordered, segs, is_sister_or_trigger=True)
                        turn_dmg += t_dmg
                        step_ex_overflow += t_ovf
                eff_cost = int(rec_cost) if rec_cost is not None and rec_cost >= 0 else chosen_skill.cost_ex
                # Real game Unison EX budget allows casting against total Unison Normal EX gain,
                # clamping intermediate player_ex at 0 (e.g. live CT 11: 164 - 170 -> 0, refilled by trailing actors).
                rem_uni_norm_ex = 0
                if is_unison and state.player_ex < eff_cost and actor_idx + 1 < len(ordered):
                    for trail_u in ordered[actor_idx + 1:]:
                        t_div = EX_DIVISORS.get("charged_attack", 3.0) if trail_u.is_charge else EX_DIVISORS.get("normal", 3.75)
                        rem_uni_norm_ex += compute_ex_gain(trail_u.ex_rate, trail_u.ex_rate_buff_sum(), t_div)
                if state.player_ex + rem_uni_norm_ex >= eff_cost:
                    pay_cost = min(eff_cost, state.player_ex)
                    if pay_cost != chosen_skill.cost_ex:
                        chosen_skill = SimSkill(
                            skill_id=chosen_skill.skill_id,
                            name=chosen_skill.name,
                            cost_ex=pay_cost,
                            cool_time=chosen_skill.cool_time,
                            lv=chosen_skill.lv,
                            skill_data_type=chosen_skill.skill_data_type,
                            effects=chosen_skill.effects,
                        )
                    ex_dmg, ovf = _execute_ex_skill(state, actor, chosen_skill, target, ordered, segs)
                    turn_dmg += ex_dmg
                    step_ex_overflow += ovf
                    ex_casts_in_turn += 1
                    ex_cast_slots.add(actor.slot)
                    if ex_choice == 2:
                        ex2_casts_in_turn += 1
                    else:
                        ex1_casts_in_turn += 1
                    if record_details:
                        ex_skills_used[actor.slot] = {
                            "ex_index": int(ex_choice),
                            "skill_id": int(chosen_skill.skill_id),
                            "skill_name": str(chosen_skill.name or ""),
                            "is_awakening_skill": bool(is_spec_cast),
                        }
                    # After firing a Specific/OverWrite skill, exit awakening form, run 716 exit cleanups, and reset spec gauge
                    if is_spec_cast:
                        actor.is_awakening = False
                        actor.spec_gauge_now = 0
                        actor.spec_uses_done += 1
                        if actor.spec_max_uses > 0 and actor.spec_uses_done >= actor.spec_max_uses:
                            actor.spec_gauge_max = 0
                        for cln in actor.awakening_exit_cleanups:
                            for cef in cln.effects:
                                if cef.effect_type == 716 and cef.v1 > 0:
                                    before_n = len(actor.buffs)
                                    actor.buffs = [b for b in actor.buffs if b.skill_type != cef.v1]
                                    if len(actor.buffs) != before_n:
                                        actor._stats_dirty = True
                        just_reset_spec.add(actor.slot)

        actor.is_charge = False

    # 2b. Generic Sister gauge accumulation & active skill trigger (only when not replaying logged_actors)
    if state.sisters and ordered and not decision.logged_actors:
        gauge_gain = 35 * len(ordered)
        for sis in state.sisters:
            sis.gauge_now += gauge_gain
            if (
                not decision.hold_sisters
                and not decision.sister_triggers
                and sis.gauge_max > 0
                and sis.gauge_now >= sis.gauge_max
                and sis.skills
            ):
                sis.gauge_now -= sis.gauge_max
                sis.uses += 1
                sis_fired_in_turn += 1
                if record_details:
                    sister_names_fired.append(sis.name or f"Sister{sis.slot + 1}")
                sis_sk = SimSkill(
                    skill_id=sis.skills[0].skill_id,
                    name=sis.skills[0].name,
                    cost_ex=0,
                    effects=sis.skills[0].effects,
                )
                s_dmg, s_ovf = _execute_ex_skill(state, leader, sis_sk, target, ordered, segs, is_sister_or_trigger=True)
                turn_dmg += s_dmg
                step_ex_overflow += s_ovf

    # 3. Unison Attack if 2+ allies acted together
    if is_unison:
        uni_count = len(ordered)
        uni_ex_bonus_pct = 0.0
        for u in ordered:
            for b in u.buffs:
                if b.skill_type == 2012 and b.value > uni_ex_bonus_pct:
                    uni_ex_bonus_pct = b.value
        base_uni_ex = compute_unison_ex_gain(uni_count)
        total_uni_ex = int(round(base_uni_ex * (1.0 + uni_ex_bonus_pct / 100.0)))
        step_ex_overflow += _add_player_ex(state, total_uni_ex)
        alive_e = state.alive_enemies()
        party_atk = sum(u.battle_atk() for u in ordered)
        per_e_atk = (party_atk * unison_party_mod(uni_count)) / max(1, len(alive_e))
        leader_god = leader.has_god_attr()
        for en in alive_e:
            compat = 1 if leader_god else attribute_compatibility(leader.attr, en.attr, True)
            rush_before = state.player_rush
            state.player_rush += 1
            state.max_rush = max(state.max_rush, state.player_rush)
            # Unison Attack CANNOT crit
            b = build_brackets(
                skill_base_pct=100.0,
                is_critical=False,
                compatibility=compat,
                adv_dmg_buff_pct=leader.passive_adv_dmg_pct,
                target_stunned=en.is_stun,
                stun_dmg_buff_pct=leader.passive_stun_dmg_pct,
                dmg_taken_up_pct=en.dmg_taken_up_pct(),
                dmg_taken_down_pct=en.dmg_taken_down_pct(),
                named_debuff_pct=en.named_debuff_pct(),
                rush_count=state.player_rush,
                rush_cap=state.over_rush_cap(),
                event_boost_pct=state.boost_pct,
                damage_cut_pct=en.damage_cut_pct(leader.attr, leader.camp, rush_before, True, False),
            )
            uni_dmg = compute_damage(per_e_atk, b, EXPECTED_ROLL)
            turn_dmg += uni_dmg
            _apply_enemy_damage(state, uni_dmg)
            if segs is not None:
                segs.append(
                    SimSegmentDetail(
                        hit_kind="Unison",
                        attacker_slot=leader.slot,
                        attacker_name=leader.name,
                        target_slot=en.slot,
                        damage=uni_dmg,
                        rush=state.player_rush,
                        target_stunned=en.is_stun,
                        brackets=_brackets_dict(b),
                    )
                )
            _apply_stun_hit(state, en, uni_count - 1)
            ukb = compute_unison_knockback(uni_count, compat, en.weight, en.weight_mod_pct(), len(alive_e))
            en.ct_pos = clamp_ct(en.ct_pos + ukb)

    # 4. Return CT for all acted allies (per-actor recorded return_ct takes precedence when replaying;
    # 376 MoveBackTargetFix overrides computed return_ct during Beam Search / forward simulation)
    ret_map = {}
    for actor_idx, actor in enumerate(ordered):
        fix_ct = actor.consume_return_ct_fix()
        ct_red_now = actor.ct_reduction_pct()
        if actor.slot in decision.recorded_return_cts:
            actor.ct_pos = clamp_ct(decision.recorded_return_cts[actor.slot])
            if recorded_return_cts and state.return_ct_cursor < len(recorded_return_cts):
                state.return_ct_cursor += 1
            if recorded_base_cts and state.rng_cursor < len(recorded_base_cts):
                state.rng_cursor += 1
        elif recorded_return_cts and state.return_ct_cursor < len(recorded_return_cts):
            actor.ct_pos = clamp_ct(recorded_return_cts[state.return_ct_cursor])
            state.return_ct_cursor += 1
            if recorded_base_cts and state.rng_cursor < len(recorded_base_cts):
                state.rng_cursor += 1
        elif fix_ct is not None:
            actor.ct_pos = clamp_ct(fix_ct)
        else:
            base_ct, state.rng_cursor = sample_base_ct(actor, recorded_base_cts, state.rng_cursor, base_ct_mode)
            actor.ct_pos = compute_return_ct(base_ct, ct_red_now)
        ret_map[actor.slot] = actor.ct_pos
        if record_details:
            if fix_ct is not None:
                min_ret = actor.ct_pos
                max_ret = actor.ct_pos
                locked = True
            else:
                min_ret = compute_return_ct(actor.min_wt, ct_red_now)
                max_ret = compute_return_ct(actor.max_wt, ct_red_now)
                locked = bool(actor.fastest_ct_lock or (min_ret == max_ret))
            return_ct_info[actor.slot] = {
                "ct": int(actor.ct_pos),
                "min_ct": int(min_ret),
                "max_ct": int(max_ret),
                "locked": locked,
            }

    # 5. Generic spec_gauge accumulation & post-return awakening entry triggers (sk_type == 8, lv == 1)
    acted_slots = {u.slot for u in ordered}
    ex2plus_entered_slots: List[int] = []
    party_ex_gauge_gain = ex1_casts_in_turn + 2 * ex2_casts_in_turn
    for u in state.allies:
        if u.dead or u.spec_gauge_max <= 0 or u.is_awakening or u.slot in just_reset_spec:
            continue
        if u.spec_gauge_max <= 5:
            gain = 1 if (u.slot in ex_cast_slots if u.spec_ex_only else u.slot in acted_slots) else 0
        else:
            # Party-wide EX gauge (e.g. spec_max=10 or 15): +1 per EX1 cast, +2 per EX2 cast in this turn
            gain = party_ex_gauge_gain
        if gain > 0:
            u.spec_gauge_now = min(u.spec_gauge_max, u.spec_gauge_now + gain)
        if u.spec_gauge_now >= u.spec_gauge_max:
            u.is_awakening = True
            ex2plus_entered_slots.append(u.slot)
            for trig in u.awakening_triggers:
                trig_sk = SimSkill(skill_id=trig.skill_id, name=trig.name, cost_ex=0, effects=trig.effects)
                t_dmg, t_ovf = _execute_ex_skill(state, u, trig_sk, target, ordered, segs, is_sister_or_trigger=True)
                turn_dmg += t_dmg
                step_ex_overflow += t_ovf

    if turn_dmg > state.max_turn_damage:
        state.max_turn_damage = turn_dmg

    stun_broken = False
    pulled_to_1ct = False
    unit_states_after: Dict[int, dict] = {}
    if record_details:
        stun_broken = any(e.is_stun and not enemy_stun_before.get(e.slot, False) for e in state.enemies)
        for u in state.allies:
            if u.dead or u.is_stun:
                continue
            prev_pos = unit_states_before.get(u.slot, {}).get("ct_pos", 99)
            if u.slot not in acted_slots and prev_pos > 1 and u.ct_pos <= 1:
                pulled_to_1ct = True
                break
            if u.slot in acted_slots and u.ct_pos <= 1:
                pulled_to_1ct = True
                break
        unit_states_after = _snapshot_unit_states(state.allies)

    if not state.infinite_hp and state.enemy_hp <= 0:
        _try_advance_wave(state)

    state.history.append(
        SimStepLog(
            ct=state.ct,
            decision=decision,
            damage_dealt=turn_dmg,
            rush_after=state.player_rush,
            ex_after=state.player_ex,
            enemy_hp_after=state.enemy_hp,
            wave=state.wave,
            ex_before=ex_before,
            ex_overflow=step_ex_overflow,
            actor_slots=[u.slot for u in ordered],
            return_cts=ret_map,
            active_buffs_summary=buffs_snapshot,
            segments=segs if segs is not None else [],
            rush_before=step_rush_before,
            sister_names=sister_names_fired,
            unit_states_before=unit_states_before,
            unit_states_after=unit_states_after,
            ex_skills_used=ex_skills_used,
            return_ct_info=return_ct_info,
            stun_broken=stun_broken,
            target_stunned=bool(target_stunned_before or target.is_stun),
            pulled_to_1ct=pulled_to_1ct,
            ex2plus_entered_slots=ex2plus_entered_slots,
        )
    )
    return state


def step_until_player_decision(
    state: BattleState,
    base_ct_mode: str = "avg",
    recorded_enemy_return_cts: Optional[List[int]] = None,
) -> None:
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
            resolve_enemy_turn(state, base_ct_mode=base_ct_mode, recorded_enemy_return_cts=recorded_enemy_return_cts)
        elif p_arr:
            return


def _to_sim_skill(sk, overrides: Dict[int, dict]) -> SimSkill:
    ov = overrides.get(sk.skill_id)
    if ov:
        effs: List[SimEffect] = []
        for pe in ov.get("pre_effects", []):
            effs.append(
                SimEffect(
                    effect_type=int(pe.get("skill_type", 300)),
                    v1=int(round(float(pe.get("value", 0)) * 100)),
                    time=int(pe.get("duration_ct", 20)),
                    target=1 if pe.get("target_scope") == "self" else 3,
                )
            )
        if ov.get("skill_rate_pct", 0) > 0:
            hits = int(ov.get("hits", 1))
            effs.append(
                SimEffect(
                    effect_type=101 if hits > 1 else 100,
                    v1=int(round(float(ov["skill_rate_pct"]) * 100)),
                    v2=hits,
                    target=4 if ov.get("target_scope") == "aoe_all" else 2,
                )
            )
        for po in ov.get("post_effects", []):
            if po.get("kind") == "knockback":
                effs.append(SimEffect(effect_type=200, v1=int(po.get("value", 5)), target=2))
        return SimSkill(
            skill_id=sk.skill_id,
            name=ov.get("name", sk.name),
            cost_ex=int(ov.get("ex_cost", sk.cost_ex)),
            cool_time=sk.cool_time,
            effects=effs,
        )
    return SimSkill(
        skill_id=sk.skill_id,
        name=sk.name,
        cost_ex=sk.cost_ex,
        cool_time=sk.cool_time,
        lv=getattr(sk, "lv", 1),
        skill_data_type=getattr(sk, "skill_data_type", 0),
        effects=[
            SimEffect(
                effect_type=ef.effect_type,
                v1=ef.v1,
                v2=ef.v2,
                v3=ef.v3,
                time=ef.time,
                target=ef.target,
                target_val=ef.target_val,
                target_val2=ef.target_val2,
                apply_type=getattr(ef, "apply_type", 0),
                apply_v1=getattr(ef, "apply_v1", 0),
                apply_v2=getattr(ef, "apply_v2", 0),
                apply_v3=getattr(ef, "apply_v3", 0),
            )
            for ef in sk.effects
        ],
    )


def _to_sim_unit(lu: LoadedUnit, overrides: Dict[int, dict]) -> SimUnit:
    # Generically split base EX1/EX2 (sk_type==1 or fallback), Specific/OverWrite EX (sk_type==8, lv>1),
    # and auto-triggered Awakening entry sub-skills (sk_type==8, lv==1) — 100% team-agnostic!
    base_skills: List[SimSkill] = []
    spec_skills: List[SimSkill] = []
    awak_triggers: List[SimSkill] = []
    awak_cleanups: List[SimSkill] = []
    for idx, sk in enumerate(lu.active_skills):
        ss = _to_sim_skill(sk, overrides)
        sk_t = getattr(sk, "skill_data_type", 0)
        spec_id = getattr(sk, "special_skill_id", 0)
        sk_lv = getattr(sk, "lv", 1)
        if sk_t == 8:
            if sk_lv <= 1:
                # 716-only sub-skills (TargetExSkkillRelease) are awakening-exit cleanups, not entry triggers
                if ss.effects and all(ef.effect_type == 716 for ef in ss.effects):
                    awak_cleanups.append(ss)
                    continue
                awak_triggers.append(ss)
            else:
                spec_skills.append(ss)
        elif sk_t == 1:
            base_skills.append(ss)
        elif idx < 2 and spec_id <= 0:
            base_skills.append(ss)
        else:
            spec_skills.append(ss)

    static_p, timed_b = build_static_passives(
        getattr(lu, "initial_buffs", []),
        getattr(lu, "damage_cuts", None),
    )
    sg_now = int(getattr(lu, "spec_gauge_now", 0) or 0)
    sg_max = int(getattr(lu, "spec_gauge_max", 0) or 0)
    # Generic 718 (AddSubExGauge) sub-skill sets finite EX2+ uses = 1 + v1 per battle
    spec_max_uses = 0
    for trig in awak_triggers:
        for ef in trig.effects:
            if ef.effect_type == 718 and 0 < ef.v1 <= 10:
                spec_max_uses = 1 + int(ef.v1)
    # Personal spec_gauge units with ShbNote (749/750) or SUP role charge only on own EX cast
    has_shb_note = any(
        ef.effect_type in (749, 750)
        for sk in (base_skills + spec_skills + awak_triggers)
        for ef in sk.effects
    )
    spec_ex_only = bool(sg_max > 0 and sg_max <= 5 and (has_shb_note or lu.role == 4))
    return SimUnit(
        slot=lu.slot,
        is_player=lu.is_player,
        unit_id=lu.unit_id,
        name=lu.name,
        attr=lu.attr,
        camp=lu.camp,
        role=lu.role,
        base_atk=lu.attack,
        crit_rate=lu.critical,
        min_wt=lu.min_wt,
        max_wt=lu.max_wt,
        charge_wt=lu.charge_wt,
        weight=lu.weight,
        ex_rate=lu.ex_rate,
        is_boss=lu.is_boss,
        ct_pos=lu.init_ct_pos,
        fastest_ct_lock=lu.fastest_ct_lock,
        passive_adv_dmg_pct=lu.passive_adv_dmg_pct,
        passive_stun_dmg_pct=lu.passive_stun_dmg_pct,
        skill_power_mult=float(getattr(lu, "skill_power_mult", 1.0) or 1.0),
        is_awakening=(sg_max > 0 and sg_now >= sg_max),
        spec_gauge_now=sg_now,
        spec_gauge_max=sg_max,
        spec_max_uses=spec_max_uses,
        spec_ex_only=spec_ex_only,
        stack_level=int(getattr(lu, "explosion_lv", 0) or 0),
        sub_races=list(getattr(lu, "sub_races", [])),
        skills=base_skills,
        specific_skills=spec_skills,
        awakening_triggers=awak_triggers,
        awakening_exit_cleanups=awak_cleanups,
        buffs=timed_b,
        static_passives=static_p,
    )


def build_state_from_roster(roster: LoadedRoster, overrides: Optional[Dict[int, dict]] = None) -> BattleState:
    ovs = overrides if overrides is not None else load_skill_overrides()
    allies = [_to_sim_unit(u, ovs) for u in roster.allies]
    sisters = [
        SimSister(
            slot=s.slot,
            unit_id=s.unit_id,
            name=s.name,
            gauge_now=s.init_gauge,
            gauge_max=200 if s.slot == 0 else 250,
            skills=[_to_sim_skill(sk, ovs) for sk in s.active_skills],
        )
        for s in roster.sisters
    ]

    wave_specs: List[WaveSpec] = []
    for lw in roster.waves:
        wave_specs.append(
            WaveSpec(
                wave=lw.wave,
                is_boss=lw.is_boss,
                enemy_hp=lw.enemy_team_hp,
                enemy_max_hp=lw.enemy_team_max_hp,
                enemy_stun_gauge=lw.enemy_stun_gauge,
                enemy_base_ex=lw.enemy_base_ex,
                enemies=[_to_sim_unit(e, ovs) for e in lw.enemies],
            )
        )

    w0 = wave_specs[0] if wave_specs else WaveSpec(1, False, 1000000, 1000000, 8, 0, [])
    return BattleState(
        ct=0,
        max_ct=roster.time_limit_ct,
        wave=w0.wave,
        boost_pct=roster.boost_pct,
        player_hp=roster.player_team_max_hp,
        player_max_hp=roster.player_team_max_hp,
        enemy_hp=w0.enemy_hp,
        enemy_max_hp=w0.enemy_max_hp,
        infinite_hp=getattr(roster, "infinite_hp", False),
        player_ex=roster.player_init_ex,
        enemy_ex=w0.enemy_base_ex,
        enemy_stun_gauge=w0.enemy_stun_gauge,
        enemy_max_stun_gauge=w0.enemy_stun_gauge,
        allies=allies,
        enemies=[e.clone() for e in w0.enemies],
        sisters=sisters,
        pending_waves=wave_specs[1:],
    )


def extract_recorded_ct_streams(events: List[dict]) -> Tuple[List[int], List[int], List[int]]:
    """
    Extract deterministic CT streams from action_commit events:
      - player_base_cts   : sampled_base_ct values
      - player_return_cts : authoritative post-reduction return_ct values
      - enemy_return_cts  : enemy DeployNote return_ct values (v0.1.5+)
    """
    by_seq: Dict[int, dict] = {}
    for ev in events:
        if ev.get("type") == "action_commit":
            by_seq[int(ev.get("seq", 0))] = ev

    p_base: List[int] = []
    p_ret: List[int] = []
    e_ret: List[int] = []
    for seq in sorted(by_seq.keys()):
        ev = by_seq[seq]
        cmd = str(ev.get("command", ""))
        is_player = ev.get("is_player", True) and cmd != "EnemyDeploy"
        if is_player:
            for v in ev.get("sampled_base_ct", []) or []:
                if isinstance(v, int) and v > 0:
                    p_base.append(v)
            for v in ev.get("return_ct", []) or []:
                if isinstance(v, int) and v > 0:
                    p_ret.append(v)
        else:
            for v in ev.get("return_ct", []) or []:
                if isinstance(v, int) and v > 0:
                    e_ret.append(v)
    return p_base, p_ret, e_ret


def build_initial_state_from_jsonl(events: List[dict]) -> Tuple[BattleState, List[int]]:
    """Build deterministic initial BattleState and recorded sampled_base_ct sequence from JSONL events."""
    roster = load_roster_from_events(events)
    state = build_state_from_roster(roster)
    p_base, _p_ret, _e_ret = extract_recorded_ct_streams(events)
    return state, p_base
