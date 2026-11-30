"""
Exact Python mirror of TskAnalyzer C# Policy/CtTimelinePolicy.cs and Policy/DamageFormulaPolicy.cs.
Loads shared battle constants from schemas/mechanics_constants.json so C# BehaviorTests
and Python sim-solver share a single source of truth.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Dict, List


def _load_constants() -> dict:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "..", "..", "schemas", "mechanics_constants.json"),
        os.path.join(here, "schemas", "mechanics_constants.json"),
    ]
    for path in candidates:
        norm = os.path.normpath(path)
        if os.path.exists(norm):
            with open(norm, "r", encoding="utf-8") as fh:
                return json.load(fh)
    raise FileNotFoundError(
        "schemas/mechanics_constants.json not found relative to sim-solver/mechanics.py"
    )


CONSTANTS = _load_constants()

VISIBLE_TRACK_MAX_CT: int = int(CONSTANTS["ct"]["visible_track_max"])
HARD_TRACK_MAX_CT: int = int(CONSTANTS["ct"]["hard_track_max"])
RETURN_CT_FLOOR: int = int(CONSTANTS["ct"]["return_ct_floor"])
PULL_FORWARD_MIN_CT: int = int(CONSTANTS["ct"]["pull_forward_min"])
UNISON_CHARGE_MIN_CT: int = int(CONSTANTS["ct"]["unison_charge_min"])
RUMBLE_WINNER_RETREAT_CT: int = int(CONSTANTS["ct"]["rumble_winner_retreat"])
CHARGE_BASE_CT: Dict[str, int] = {k: int(v) for k, v in CONSTANTS["ct"]["charge_base_ct"].items()}

DEF_ROLE_WEIGHT: int = int(CONSTANTS["knockback"]["def_role_weight"])
DEFAULT_ALLY_WEIGHT: int = int(CONSTANTS["knockback"]["default_ally_weight"])
NORMAL_ATTACK_BASE_KB: int = int(CONSTANTS["knockback"]["normal_attack_base_kb"])
KB_ENEMY_COUNT_MOD: Dict[int, float] = {int(k): float(v) for k, v in CONSTANTS["knockback"]["enemy_count_mod"].items()}

STANDARD_RUSH_CAP: int = int(CONSTANTS["rush"]["standard_cap"])
OVER_RUSH_CAP: int = int(CONSTANTS["rush"]["over_rush_cap"])
OVER_RUSH_EXTRA_PCT: float = float(CONSTANTS["rush"]["over_rush_extra_pct"])

EX_GAUGE_CAP: int = int(CONSTANTS["ex"]["gauge_cap"])
EX_RATE_BUFF_CAP: int = int(CONSTANTS["ex"]["rate_buff_cap"])
EX_UNISON_PER_UNIT: int = int(CONSTANTS["ex"]["unison_per_unit"])
EX_DIVISORS: Dict[str, float] = {k: float(v) for k, v in CONSTANTS["ex"]["divisors"].items()}

EXPECTED_ROLL: float = float(CONSTANTS["damage"]["expected_random_roll"])
UNISON_PARTY_MOD: Dict[int, float] = {int(k): float(v) for k, v in CONSTANTS["damage"]["unison_party_mod"].items()}
RUMBLE_PARTY_MOD: Dict[int, float] = {int(k): float(v) for k, v in CONSTANTS["damage"]["rumble_party_mod"].items()}
TOTAL_WAR_MAX_DMG_COEFF: float = float(CONSTANTS["damage"]["total_war_max_dmg_coeff"])
TOTAL_WAR_OVERKILL_COEFF: float = float(CONSTANTS["damage"]["total_war_overkill_coeff"])

STUN_DECAY_MOB: List[int] = [int(x) for x in CONSTANTS["stun_decay"]["mob"]]
STUN_DECAY_BOSS: List[int] = [int(x) for x in CONSTANTS["stun_decay"]["boss"]]
NAMED_DEBUFFS_PCT: Dict[str, float] = {k: float(v) for k, v in CONSTANTS["named_debuffs_pct"].items()}


def clamp_ct(ct: int) -> int:
    if ct < 0:
        return 0
    if ct > HARD_TRACK_MAX_CT:
        return HARD_TRACK_MAX_CT
    return ct


def compute_return_ct(base_ct: int, ct_reduction_pct_sum: float) -> int:
    factor = max(0.0, (100.0 - ct_reduction_pct_sum) / 100.0)
    raw = math.floor(base_ct * factor + 1e-9)
    return clamp_ct(max(RETURN_CT_FLOOR, raw))


def apply_pull_forward(current_ct: int, pull_amount: int, is_stunned: bool) -> int:
    if is_stunned or pull_amount <= 0:
        return clamp_ct(current_ct)
    if current_ct <= 0:
        return 0
    return clamp_ct(max(PULL_FORWARD_MIN_CT, current_ct - pull_amount))


def apply_forced_push_back(current_ct: int, push_amount: int) -> int:
    if push_amount <= 0:
        return clamp_ct(current_ct)
    return clamp_ct(current_ct + push_amount)


def default_charge_ct_for_role(role_code: str) -> int:
    return CHARGE_BASE_CT.get((role_code or "").upper(), CHARGE_BASE_CT.get("ATK", 9))


def compute_charge_retreat_ct(charge_cts: List[int], charge_ct_red_pct: float = 0.0) -> int:
    if not charge_cts:
        return 0
    base_val = sum(charge_cts) // len(charge_cts)
    factor = max(0.0, (100.0 - charge_ct_red_pct) / 100.0)
    reduced = math.floor(base_val * factor + 1e-9)
    floor_ct = UNISON_CHARGE_MIN_CT if len(charge_cts) >= 2 else 0
    return clamp_ct(max(floor_ct, reduced))


def compute_knockback(
    base_kb: int,
    compatibility: int,
    target_base_weight: int,
    weight_mod_pct: float = 0.0,
    target_is_charging: bool = False,
) -> int:
    elem_mod = 2 if compatibility == 1 else (-2 if compatibility == 2 else 0)
    eff_weight = max(0.001, target_base_weight * (1.0 + weight_mod_pct / 100.0))
    raw = max(0, math.floor(((base_kb + elem_mod) * 30.0) / eff_weight + 1e-9))
    return raw * 2 if target_is_charging else raw


def compute_unison_knockback(
    unison_count: int,
    compatibility: int,
    target_base_weight: int,
    weight_mod_pct: float,
    alive_enemies: int,
) -> int:
    single = compute_knockback(unison_count, compatibility, target_base_weight, weight_mod_pct, False)
    key = 5 if alive_enemies >= 5 else (1 if alive_enemies <= 1 else alive_enemies)
    mod = KB_ENEMY_COUNT_MOD.get(key, 1.0)
    return math.ceil(single * mod - 1e-9)


def compute_stun_duration_ct(is_boss: bool, stun_occurrence_index: int) -> int:
    table = STUN_DECAY_BOSS if is_boss else STUN_DECAY_MOB
    idx = max(0, min(len(table) - 1, stun_occurrence_index))
    return table[idx]


def compute_battle_atk(stage_base_atk: float, atk_pct_sum: float, is_charging: bool, flat_atk: int = 0) -> int:
    total_pct = atk_pct_sum + (50.0 if is_charging else 0.0)
    ceiled = math.ceil(stage_base_atk * (1.0 + total_pct / 100.0) - 1e-9)
    return max(1, ceiled + flat_atk)


def _build_rush_mult_table() -> tuple:
    table = [1.0] * (OVER_RUSH_CAP + 1)
    pct = 0.0
    for r in range(2, STANDARD_RUSH_CAP + 1):
        pct += (r // 10) + 1
        table[r] = 1.0 + pct / 100.0
    max_over = OVER_RUSH_CAP - STANDARD_RUSH_CAP
    for r in range(STANDARD_RUSH_CAP + 1, OVER_RUSH_CAP + 1):
        over_steps = r - STANDARD_RUSH_CAP
        table[r] = 1.0 + (pct + OVER_RUSH_EXTRA_PCT * (over_steps / max_over)) / 100.0
    return tuple(table)


_RUSH_MULT_TABLE = _build_rush_mult_table()


def compute_rush_multiplier(rush_count: int, rush_cap: int = STANDARD_RUSH_CAP, extra_rush_pct: float = 0.0) -> float:
    if rush_count <= 1:
        return 1.0
    cap = STANDARD_RUSH_CAP if rush_cap <= STANDARD_RUSH_CAP else (OVER_RUSH_CAP if rush_cap >= OVER_RUSH_CAP else rush_cap)
    r = rush_count if rush_count <= cap else cap
    base = _RUSH_MULT_TABLE[r]
    if extra_rush_pct == 0.0:
        return base
    return base + extra_rush_pct / 100.0


@dataclass(slots=True)
class DamageBrackets:
    A: float = 1.0
    B: float = 1.0
    C: float = 1.0
    D: float = 1.0
    E: float = 1.0
    F: float = 1.0
    G: float = 1.0
    H: float = 1.0
    I: float = 1.0

    def product(self) -> float:
        return self.A * self.B * self.C * self.D * self.E * self.F * self.G * self.H * self.I


def build_brackets(
    skill_base_pct: float = 100.0,
    acc_ex_bonus_pct: float = 0.0,
    is_critical: bool = False,
    crit_dmg_buff_pct: float = 0.0,
    compatibility: int = 0,
    adv_dmg_buff_pct: float = 0.0,
    target_stunned: bool = False,
    stun_dmg_buff_pct: float = 0.0,
    dmg_taken_up_pct: float = 0.0,
    dmg_taken_down_pct: float = 0.0,
    named_debuff_pct: float = 0.0,
    rush_count: int = 1,
    rush_cap: int = STANDARD_RUSH_CAP,
    extra_rush_pct: float = 0.0,
    event_boost_pct: float = 0.0,
    damage_cut_pct: float = 0.0,
    ignore_damage_cut: bool = False,
) -> DamageBrackets:
    a = (skill_base_pct + acc_ex_bonus_pct) / 100.0
    b = (1.5 + crit_dmg_buff_pct / 100.0) if is_critical else 1.0
    if compatibility == 1:
        c = 1.5 + adv_dmg_buff_pct / 100.0
    elif compatibility == 2:
        c = 0.5
    else:
        c = 1.0
    d = (2.0 + stun_dmg_buff_pct / 100.0) if target_stunned else 1.0
    e = max(0.0, 1.0 + (dmg_taken_up_pct - dmg_taken_down_pct) / 100.0)
    f = 1.0 + named_debuff_pct / 100.0
    g = compute_rush_multiplier(rush_count, rush_cap, extra_rush_pct)
    h = 1.0 + event_boost_pct / 100.0
    i_cut = 1.0 if ignore_damage_cut else max(0.0, 1.0 - damage_cut_pct / 100.0)
    return DamageBrackets(a, b, c, d, e, f, g, h, i_cut)


def compute_damage(battle_atk: float, brackets: DamageBrackets, roll: float = EXPECTED_ROLL) -> int:
    if brackets.I <= 1e-9:
        return 1
    val = math.floor(battle_atk * brackets.product() * roll + 1e-9)
    return max(1, val)


def unison_party_mod(count: int) -> float:
    if count >= 5:
        return UNISON_PARTY_MOD.get(5, 1.5)
    return UNISON_PARTY_MOD.get(count, 1.0)


def rumble_party_mod(count: int) -> float:
    if count >= 4:
        return RUMBLE_PARTY_MOD.get(4, 2.6)
    return RUMBLE_PARTY_MOD.get(count, 2.0)


def compute_ex_gain(base_and_equip_ex_up: float, skill_ex_up_buff: float, base_divisor: float) -> int:
    if base_divisor <= 0.0:
        return 0
    capped = min(EX_RATE_BUFF_CAP, max(0.0, skill_ex_up_buff))
    return math.ceil((100.0 + max(0.0, base_and_equip_ex_up) + capped) / base_divisor - 1e-9)


def compute_unison_ex_gain(participant_count: int, extra: int = 0) -> int:
    return (participant_count * EX_UNISON_PER_UNIT + extra) if participant_count >= 2 else 0


def compute_total_war_max_dmg_score(max_damage: int) -> float:
    if max_damage <= 1:
        return 0.0
    l4 = math.log(max_damage) / math.log(4.0)
    return TOTAL_WAR_MAX_DMG_COEFF * l4 * l4


def compute_total_war_overkill_score(overkill: int) -> float:
    if overkill <= 1:
        return 0.0
    l4 = math.log(overkill) / math.log(4.0)
    return TOTAL_WAR_OVERKILL_COEFF * l4 * l4


def attribute_compatibility(atk_attr: int, def_attr: int, attacker_is_player: bool) -> int:
    """
    Standard 5-attribute triangle + Light/Dark mutual attacker advantage:
      1=Fire, 2=Water, 3=Thunder/Wood, 4=Light, 5=Dark (fallback neutral if unknown).
    """
    if atk_attr <= 0 or def_attr <= 0:
        return 0
    # Fire(1) > Thunder(3) > Water(2) > Fire(1)
    tri_adv = {(1, 3), (3, 2), (2, 1)}
    if (atk_attr, def_attr) in tri_adv:
        return 1
    if (def_attr, atk_attr) in tri_adv:
        return 2
    # Light(4) <-> Dark(5): attacker always gets advantage (1.5x)
    if (atk_attr, def_attr) in {(4, 5), (5, 4)}:
        return 1
    return 0
