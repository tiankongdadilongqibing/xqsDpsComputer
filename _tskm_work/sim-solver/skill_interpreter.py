"""
Server-SSOT SkillType & TargetType interpreter for Twinkle Star Knights.
Uses live battle_start skill_effects as primary truth, optionally layered with
_tskm_work/sim-solver/skills/overrides.json. Any unrecognized SkillType is explicitly
recorded into unmodeled_effects[] rather than silently ignored.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

# Verified against live Assembly-CSharp.dll TSKBattleSkillData+SkillType
ATK_UP_TYPES: Set[int] = {
    300, 320, 325, 336, 337, 340, 349, 360, 362, 363,
    378, 380, 381, 389, 397, 30003, 30009, 30027, 30035, 30036, 30037,
}
ATK_DOWN_TYPES: Set[int] = {400}
CRIT_RATE_TYPES: Set[int] = {301, 321, 341, 385, 399, 30052}
CRIT_DMG_TYPES: Set[int] = {357, 366, 373, 374, 382, 398, 30000, 30001, 30007, 30010, 30042, 30060, 2001, 2021, 3006}
CT_RED_TYPES: Set[int] = {302, 322, 327, 342, 388, 390, 394, 30002}
WEIGHT_UP_TYPES: Set[int] = {303, 323, 328}
DMG_TAKEN_DOWN_TYPES: Set[int] = {304, 324, 329, 344}
BARRIER_TYPES: Set[int] = {308, 318, 346, 395}
DAMAGE_CUT_TYPES: Set[int] = {909, 913, 915, 919, 922, 923, 925, 926, 927, 928, 929, 933, 935, 940}
DMG_TAKEN_UP_TYPES: Set[int] = {404, 410, 411, 412, 415, 418, 419, 420, 421, 422, 424, 426, 428, 441, 442, 447}
NAMED_DEBUFF_DEFAULTS: Dict[int, float] = {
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
ATTACK_EFFECT_TYPES: Set[int] = {100, 101, 102, 107, 108, 109, 110, 111, 112, 115, 116, 117, 118, 119, 121}
MULTI_HIT_ATTACK_TYPES: Set[int] = {101, 109, 114, 117, 118}
PULL_FORWARD_TYPES: Set[int] = {201, 705, 706}
KNOCKBACK_TYPES: Set[int] = {200, 204}
WARP_TYPES: Set[int] = {202, 205}
FORCE_MOVE_TYPES: Set[int] = {203}
EX_RATE_BUFF_TYPES: Set[int] = {339, 370}
EX_COST_DOWN_TYPES: Set[int] = {330, 338, 748}
EX_GAUGE_UP_TYPES: Set[int] = {713, 718}
HEAL_TYPES: Set[int] = {600, 601, 602, 605, 606, 607, 608}
STUN_RECOVERY_TYPES: Set[int] = {603}
STUN_GAUGE_DOWN_TYPES: Set[int] = {732}
OVERWRITE_FORM_TYPES: Set[int] = {703, 707, 717, 720}
STACK_LEVEL_TYPES: Set[int] = {746, 747, 751, 752}
SUB_RACE_TYPE: int = 377
META_PASSTHROUGH_TYPES: Set[int] = {
    376, 377, 403, 417, 701, 702, 715, 716, 745, 749, 750,
    900, 918, 932, 2012, 3005, 5000, 30006, 30008, 30011, 30051,
}

ALL_KNOWN_EFFECT_TYPES: Set[int] = (
    ATK_UP_TYPES
    | ATK_DOWN_TYPES
    | CRIT_RATE_TYPES
    | CRIT_DMG_TYPES
    | CT_RED_TYPES
    | WEIGHT_UP_TYPES
    | DMG_TAKEN_DOWN_TYPES
    | BARRIER_TYPES
    | DAMAGE_CUT_TYPES
    | DMG_TAKEN_UP_TYPES
    | set(NAMED_DEBUFF_DEFAULTS.keys())
    | ATTACK_EFFECT_TYPES
    | PULL_FORWARD_TYPES
    | KNOCKBACK_TYPES
    | WARP_TYPES
    | FORCE_MOVE_TYPES
    | EX_RATE_BUFF_TYPES
    | EX_COST_DOWN_TYPES
    | EX_GAUGE_UP_TYPES
    | HEAL_TYPES
    | STUN_RECOVERY_TYPES
    | STUN_GAUGE_DOWN_TYPES
    | OVERWRITE_FORM_TYPES
    | STACK_LEVEL_TYPES
    | META_PASSTHROUGH_TYPES
    | {335, 402, 405, 30043, 30052, 30054}
)

# Plain integer SkillTypes (NOT 0.01% scaled!)
PLAIN_INT_VALUE_TYPES: Set[int] = {200, 201, 202, 203, 204, 205, 338, 339, 370, 705, 706, 713, 718, 732}

# Verified against live Assembly-CSharp.dll TSKBattleSkillData+Target
TARGET_NAMES: Dict[int, str] = {
    1: "self",
    2: "enemy_single",
    3: "ally_all",
    4: "enemy_all",
    5: "attacker",
    6: "defender",
    11: "ally_atk_under",
    12: "ally_spd_over",
    13: "ally_spd_under",
    23: "ally_front",
    25: "ally_last",
    26: "ally_stunned",
    31: "ally_left2",
    34: "ally_right1",
    36: "ally_right3",
    47: "ally_attr",
    48: "ally_camp",
    50: "ally_attr_or_camp",
    51: "ally_attr_and_atk_kind",
    56: "ally_adjacent",
    61: "ally_behind",
    63: "ally_unison",
    100: "enemy_single",
}


@dataclass
class UnmodeledEffect:
    unit_name: str
    skill_id: int
    skill_name: str
    effect_type: int
    v1: int
    target: int


def load_skill_overrides(path: Optional[str] = None) -> Dict[int, dict]:
    """Load optional overrides.json keyed by skill_id."""
    if path is None:
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "skills", "overrides.json")
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    result: Dict[int, dict] = {}
    for item in doc.get("overrides", []):
        sid = int(item.get("skill_id", 0) or 0)
        if sid > 0:
            result[sid] = item
    return result


def validate_overrides_file(overrides_path: str, schema_path: Optional[str] = None) -> Tuple[bool, List[str]]:
    """Lightweight structural validator against schemas/skill_overrides.schema.json (no external jsonschema dep)."""
    errors: List[str] = []
    if not os.path.exists(overrides_path):
        return False, [f"missing overrides file: {overrides_path}"]
    with open(overrides_path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        return False, ["root must be object"]
    if "schema_version" not in doc or not isinstance(doc["schema_version"], str):
        errors.append("missing string schema_version")
    ovs = doc.get("overrides")
    if not isinstance(ovs, list):
        errors.append("overrides must be array")
        return False, errors

    valid_scopes = {"single", "aoe_all", "aoe_adjacent", "self", "ally_all", "ally_front", "ally_last", "ally_unison"}
    for idx, ov in enumerate(ovs):
        if not isinstance(ov, dict) or not isinstance(ov.get("skill_id"), int):
            errors.append(f"overrides[{idx}] missing integer skill_id")
            continue
        if "target_scope" in ov and ov["target_scope"] not in valid_scopes:
            errors.append(f"overrides[{idx}] invalid target_scope={ov['target_scope']}")
        if "hits" in ov and (not isinstance(ov["hits"], int) or ov["hits"] < 1):
            errors.append(f"overrides[{idx}] hits must be int >= 1")
        if "ex_cost" in ov and (not isinstance(ov["ex_cost"], int) or ov["ex_cost"] < 0):
            errors.append(f"overrides[{idx}] ex_cost must be int >= 0")

    if schema_path and os.path.exists(schema_path):
        with open(schema_path, "r", encoding="utf-8") as fh:
            json.load(fh)  # Ensure schema file itself is valid JSON

    return len(errors) == 0, errors


def effect_value_scaled(effect_type: int, v1: int) -> float:
    """Convert raw BattleStartSkillEffectEntity.effect_value_1 using verified live scale."""
    if effect_type in PLAIN_INT_VALUE_TYPES:
        return float(v1)
    return float(v1) / 100.0


def unit_matches_bitmask(mode: int, bitmask: int, attr: int, camp: int, sub_races: Optional[List[int]] = None) -> bool:
    """Generic bitmask check matching C# BuffCatalogPolicy.UnitMatchesBitmask."""
    if bitmask <= 0:
        return True
    if mode == 1:
        return attr > 0 and ((1 << (attr - 1)) & bitmask) != 0
    if camp > 0 and ((1 << (camp - 1)) & bitmask) != 0:
        return True
    for sr in sub_races or []:
        if sr > 0 and ((1 << (sr - 1)) & bitmask) != 0:
            return True
    return False


def compute_dynamic_effect_pct(
    effect_type: int,
    v1: int,
    v2: int,
    v3: int,
    alive_allies: list,
    caster_stack_level: int = 0,
    caster_skill_power_mult: float = 1.0,
    caster_role: int = 0,
) -> float:
    """Generic dynamic scaling for bitmask-count, stack-level, and 801 skill-power buff/debuff opcodes (0.01% units -> %)."""
    if effect_type == 380:  # Stage/stepped ATK+ (v1 base, v2 step, v3 cap; scales with 801 skill power)
        raw = v3 if v3 > v1 else v1
        if caster_skill_power_mult > 1.0:
            # Verified on live 0015 (SUP 801=150): 1800/200/30000 -> 2700/.../44700 (~1.49x = 1.5x - 300)
            buff_mult = caster_skill_power_mult if caster_role == 4 else (1.0 + 0.5 * (caster_skill_power_mult - 1.0))
            raw = int(round(raw * buff_mult))
        return float(raw) / 100.0
    if effect_type == 300 and caster_skill_power_mult > 1.0:
        # Verified on live 0015: SUP (role=4, 801=150) 10000 -> 15000 (1.50x); ATK (role=1, 801=150) 30000 -> 37500 (1.25x)
        buff_mult = caster_skill_power_mult if caster_role == 4 else (1.0 + 0.5 * (caster_skill_power_mult - 1.0))
        return float(v1) * buff_mult / 100.0
    if effect_type == 447:  # DmgUpExplosionLv / generic stack-scaled vulnerability
        raw = v1 + v2 * max(0, caster_stack_level)
        if v3 > 0 and raw > v3:
            raw = v3
        return float(raw) / 100.0
    if effect_type in (426, 30007, 30052, 30009):
        mode = 2 if effect_type == 30009 else v2
        bitmask = v2 if effect_type == 30009 else v3
        cnt = sum(
            1 for a in alive_allies
            if unit_matches_bitmask(mode, bitmask, getattr(a, "attr", 0), getattr(a, "camp", 0), getattr(a, "sub_races", None))
        )
        return float(v1 * max(1, cnt)) / 100.0
    return effect_value_scaled(effect_type, v1)


def compute_damage_cut_pct(
    cuts: Tuple[Tuple[int, float, int, int], ...],
    attacker_attr: int = 0,
    attacker_camp: int = 0,
    rush_before: int = 0,
    is_unison: bool = False,
    is_critical: bool = False,
    target_stunned: bool = False,
) -> float:
    """
    Exact Python mirror of C# BuffCatalogPolicy.SummarizeDamageCutPercent:
    combines multiplicative Cut passives into effective percentage (1 - Π(1 - cut_i/100)) * 100.
    Each entry is (skill_type, base_cut_pct, v2, v3).
    """
    if not cuts:
        return 0.0
    mult = 1.0
    eff_rush = rush_before if rush_before > 0 else 0
    for st, base_pct, v2, v3 in cuts:
        cut_pct = 0.0
        if st == 915:  # PassiveDamageCutType
            if v2 > 0 and attacker_attr > 0:
                if v3 == 2 and attacker_attr == v2:
                    continue
                if v3 == 1 and attacker_attr != v2:
                    continue
            cut_pct = base_pct
        elif st == 909:  # PassiveDamageCutRace
            if v2 > 0 and attacker_camp > 0:
                if v3 == 2 and attacker_camp == v2:
                    continue
                if v3 == 1 and attacker_camp != v2:
                    continue
            cut_pct = base_pct
        elif st == 925:  # PassiveDamageDownRush: decays by v2 (0.01% units) per Rush
            rem_pct = base_pct - (float(v2) / 100.0) * eff_rush
            cut_pct = rem_pct if rem_pct > 0.0 else 0.0
        elif st == 929:  # PassiveDamageCutUnderRush
            if v2 > 0 and eff_rush >= v2:
                continue
            cut_pct = base_pct
        elif st == 926:  # PassiveDamageCutRushCount
            if v2 > 0 and eff_rush < v2:
                continue
            cut_pct = base_pct
        elif st == 927:  # PassiveDamageCutNoCritical
            if is_critical:
                continue
            cut_pct = base_pct
        elif st == 919:  # PassiveDamageCutUnison
            if not is_unison:
                continue
            cut_pct = base_pct
        elif st == 933:  # PassiveDamageCutStunUnit
            if not target_stunned:
                continue
            cut_pct = base_pct
        else:
            cut_pct = base_pct

        if cut_pct <= 0.0:
            continue
        if cut_pct >= 100.0:
            return 100.0
        mult *= (1.0 - cut_pct / 100.0)

    combined = (1.0 - mult) * 100.0
    return combined if combined > 0.0 else 0.0


def resolve_ally_targets(
    target_type: int,
    actor,
    alive_allies: list,
    unison_allies: Optional[list] = None,
    target_val: int = 0,
    target_val2: int = 0,
) -> list:
    """Resolve exact TSKBattleSkillData.Target for ally-targeted effects."""
    if not alive_allies:
        return []
    if target_type in (1, 5):  # Self / Attacker
        return [actor]
    if target_type == 3:  # AllyAll
        return list(alive_allies)
    if target_type == 23:  # AllyTargetNoteFront (all allies tied at the front-most positive CT position)
        on_track = [u for u in alive_allies if u.ct_pos > 0]
        pool = on_track if on_track else alive_allies
        min_ct = min(u.ct_pos for u in pool)
        return [u for u in pool if u.ct_pos == min_ct]
    if target_type == 25:  # AllyTargetNoteLast (all allies tied at the rear-most CT position)
        on_track = [u for u in alive_allies if u.ct_pos > 0]
        pool = on_track if on_track else alive_allies
        max_ct = max(u.ct_pos for u in pool)
        return [u for u in pool if u.ct_pos == max_ct]
    if target_type == 26:  # AllyTargetStan
        stunned = [u for u in alive_allies if u.is_stun]
        return stunned or [actor]
    if target_type == 31:  # AllyTargetLeft2
        left = [u for u in alive_allies if u.slot < actor.slot]
        left.sort(key=lambda u: actor.slot - u.slot)
        return left[:2] or [actor]
    if target_type == 34:  # AllyTargetRight1
        right = [u for u in alive_allies if u.slot > actor.slot]
        right.sort(key=lambda u: u.slot - actor.slot)
        return right[:1] or [actor]
    if target_type == 36:  # AllyTargetRight3
        right = [u for u in alive_allies if u.slot > actor.slot]
        right.sort(key=lambda u: u.slot - actor.slot)
        return right[:3] or [actor]
    if target_type == 56:  # AllyTargetRightOrLeft (adjacent slots)
        adj = [u for u in alive_allies if abs(u.slot - actor.slot) == 1]
        return adj or [actor]
    if target_type == 61:  # AllyNoteAfterN (allies behind actor on CT track)
        behind = [u for u in alive_allies if u.slot != actor.slot and u.ct_pos >= actor.ct_pos]
        behind.sort(key=lambda u: u.ct_pos)
        return behind or [u for u in alive_allies if u.slot != actor.slot]
    if target_type == 63:  # AllyUnison
        return list(unison_allies) if unison_allies else [actor]
    if target_type == 47 and target_val > 0:  # AllyTargetType (attr)
        matched = [u for u in alive_allies if u.attr == target_val]
        return matched or [actor]
    if target_type == 48 and target_val > 0:  # AllyTargetRace (camp or race bitmask incl. SubRace 377)
        matched = [
            u for u in alive_allies
            if getattr(u, "camp", 0) == target_val
            or unit_matches_bitmask(2, target_val, getattr(u, "attr", 0), getattr(u, "camp", 0), getattr(u, "sub_races", None))
        ]
        return matched or list(alive_allies)
    if target_type == 50:  # AllyTargetTypeOrRace (target_val=attr, target_val2=camp/race BITMASK incl. SubRace 377)
        if target_val > 0 or target_val2 > 0:
            matched = [
                u for u in alive_allies
                if (target_val > 0 and u.attr == target_val)
                or (
                    target_val2 > 0
                    and unit_matches_bitmask(2, target_val2, getattr(u, "attr", 0), getattr(u, "camp", 0), getattr(u, "sub_races", None))
                )
            ]
            if matched:
                return matched
        return list(alive_allies)
    if target_type == 51:  # AllyTargetTypeAndAttackType
        return list(alive_allies)
    if target_type == 300:  # Sister/Special ally-all or unison target
        return list(unison_allies) if unison_allies else list(alive_allies)
    # Fallback: single/self if unknown small code, else all allies
    return [actor] if target_type <= 2 else list(alive_allies)


def resolve_enemy_targets(target_type: int, primary_target, alive_enemies: list) -> list:
    """Resolve exact TSKBattleSkillData.Target for enemy-targeted effects."""
    if not alive_enemies:
        return []
    if target_type in (4, 11, 12, 13):  # EnemyAll / multi-target
        return list(alive_enemies)
    return [primary_target] if primary_target in alive_enemies else [alive_enemies[0]]


def audit_skill_effects(units: list) -> List[UnmodeledEffect]:
    """Scan all active and specific/awakening skills on units and report any unrecognized effect_type."""
    unmodeled: List[UnmodeledEffect] = []
    seen = set()
    for u in units:
        all_skills = list(getattr(u, "skills", []) or []) + list(getattr(u, "specific_skills", []) or [])
        for sk in all_skills:
            for ef in getattr(sk, "effects", []):
                et = int(getattr(ef, "effect_type", 0))
                if et > 0 and et not in ALL_KNOWN_EFFECT_TYPES:
                    key = (u.name, sk.skill_id, et)
                    if key not in seen:
                        seen.add(key)
                        unmodeled.append(
                            UnmodeledEffect(
                                unit_name=u.name,
                                skill_id=sk.skill_id,
                                skill_name=sk.name,
                                effect_type=et,
                                v1=int(getattr(ef, "v1", 0)),
                                target=int(getattr(ef, "target", 0)),
                            )
                        )
    return unmodeled
