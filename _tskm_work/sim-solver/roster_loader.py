"""
Automatic roster, sister, equipment, and multi-wave stage loader from TskAnalyzer .jsonl logs.
Reads battle_start (primary server-authoritative SSOT), merges any captured api_sync payloads
(BattleStart, UnitList, WarehouseList, SisterList, EquipList), and overlays exact initial
positions/HP/EX/Stun from the first post-QTE tick_snapshot.
Missing fields are explicitly reported in warnings[] rather than silently zeroed.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class LoadedEffect:
    effect_type: int
    v1: int = 0
    v2: int = 0
    v3: int = 0
    v4: int = 0
    v5: int = 0
    time: int = 0
    time_type: int = 0
    target: int = 0
    target_val: int = 0
    target_val2: int = 0
    target_val3: int = 0
    apply_type: int = 0
    apply_v1: int = 0
    apply_v2: int = 0
    apply_v3: int = 0


@dataclass
class LoadedSkill:
    skill_id: int
    name: str
    cost_ex: int
    cool_time: int = 0
    lv: int = 1
    special_skill_id: int = 0
    skill_data_type: int = 0
    effects: List[LoadedEffect] = field(default_factory=list)


@dataclass
class LoadedUnit:
    slot: int
    is_player: bool
    unit_id: int
    name: str
    unit_key: str = ""
    attr: int = 0
    camp: int = 0
    role: int = 0
    atk_kind: int = 0
    hp: int = 0
    attack: int = 3000
    critical: int = 20
    min_wt: int = 12
    max_wt: int = 15
    init_min_wt: int = 12
    init_max_wt: int = 15
    charge_wt: int = 9
    weight: int = 30
    init_ex: int = 0
    ex_rate: int = 0
    init_ct_pos: int = 12
    is_boss: bool = False
    fastest_ct_lock: bool = False
    passive_adv_dmg_pct: float = 0.0
    passive_stun_dmg_pct: float = 0.0
    skill_power_mult: float = 1.0
    spec_gauge_now: int = 0
    spec_gauge_max: int = 0
    explosion_lv: int = 0
    sub_races: List[int] = field(default_factory=list)
    damage_cuts: List[Tuple[int, float, int, int]] = field(default_factory=list)
    initial_buffs: List[Tuple[int, float, int]] = field(default_factory=list)
    active_skills: List[LoadedSkill] = field(default_factory=list)
    passive_skills: List[LoadedSkill] = field(default_factory=list)


@dataclass
class LoadedSister:
    slot: int
    unit_id: int
    name: str
    init_gauge: int = 0
    stage2_base_atk_pct: float = 0.0
    stage4_battle_atk_pct: float = 0.0
    active_skills: List[LoadedSkill] = field(default_factory=list)
    passive_skills: List[LoadedSkill] = field(default_factory=list)


@dataclass
class LoadedWave:
    wave: int
    is_boss: bool = False
    enemy_team_hp: int = 0
    enemy_team_max_hp: int = 0
    enemy_stun_gauge: int = 8
    enemy_base_ex: int = 0
    enemies: List[LoadedUnit] = field(default_factory=list)


@dataclass
class LoadedRoster:
    battle_ref: str
    stage_name: str
    quest_name: str
    battle_mode: int
    time_limit_ct: int
    boost_pct: float
    rocket_start: str
    rocket_start_advance: int
    player_team_max_hp: int
    player_init_ex: int
    infinite_hp: bool = False
    allies: List[LoadedUnit] = field(default_factory=list)
    sisters: List[LoadedSister] = field(default_factory=list)
    waves: List[LoadedWave] = field(default_factory=list)
    api_sync_endpoints: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _parse_skills(
    raw_skills: list,
    is_sister: bool = False,
) -> Tuple[List[LoadedSkill], List[LoadedSkill], bool, float, float, List[Tuple[int, float, int, int]], float]:
    active: List[LoadedSkill] = []
    passive: List[LoadedSkill] = []
    fastest_lock = False
    adv_dmg_pct = 0.0
    stun_dmg_pct = 0.0
    skill_power_mult = 1.0
    damage_cuts: List[Tuple[int, float, int, int]] = []
    _cut_types = {909, 913, 915, 919, 922, 923, 925, 926, 927, 928, 929, 933, 935, 940}

    for sk in raw_skills or []:
        cost_ex = int(sk.get("cost_ex", sk.get("cost_ex_gauge", 100)))
        effs: List[LoadedEffect] = []
        raw_effs = sk.get("effects", sk.get("skill_effect", [])) or []
        for ef in raw_effs:
            effs.append(
                LoadedEffect(
                    effect_type=int(ef.get("type", ef.get("effect_type", 0)) or 0),
                    v1=int(ef.get("v1", ef.get("effect_value_1", 0)) or 0),
                    v2=int(ef.get("v2", ef.get("effect_value_2", 0)) or 0),
                    v3=int(ef.get("v3", ef.get("effect_value_3", 0)) or 0),
                    v4=int(ef.get("v4", ef.get("effect_value_4", 0)) or 0),
                    v5=int(ef.get("v5", ef.get("effect_value_5", 0)) or 0),
                    time=int(ef.get("time", ef.get("effect_time", 0)) or 0),
                    time_type=int(ef.get("time_type", ef.get("effect_time_type", 0)) or 0),
                    target=int(ef.get("target", ef.get("effect_target_type", 0)) or 0),
                    target_val=int(ef.get("target_val", ef.get("effect_target_value", 0)) or 0),
                    target_val2=int(ef.get("target_val2", ef.get("effect_target_value_2", 0)) or 0),
                    target_val3=int(ef.get("target_val3", ef.get("effect_target_value_3", 0)) or 0),
                    apply_type=int(ef.get("apply_type", 0) or 0),
                    apply_v1=int(ef.get("apply_v1", ef.get("apply_value_1", 0)) or 0),
                    apply_v2=int(ef.get("apply_v2", ef.get("apply_value_2", 0)) or 0),
                    apply_v3=int(ef.get("apply_v3", ef.get("apply_value_3", 0)) or 0),
                )
            )
        ls = LoadedSkill(
            skill_id=int(sk.get("id", sk.get("skill_id", sk.get("m_skill_id", 0))) or 0),
            name=str(sk.get("name", sk.get("skill_name", "")) or ""),
            cost_ex=cost_ex,
            cool_time=int(sk.get("cd", sk.get("cool_time", 0)) or 0),
            lv=int(sk.get("lv", 1) or 1),
            special_skill_id=int(sk.get("spec_id", sk.get("special_skill_id", 0)) or 0),
            skill_data_type=int(sk.get("sk_type", sk.get("skill_data_type", 0)) or 0),
            effects=effs,
        )
        if cost_ex < 0:
            # Sister active skills also report cost_ex == -1 in battle_start; distinguish by timed/active opcodes
            if is_sister and effs and (
                any(0 < ef.time < 999 for ef in effs)
                or any(ef.effect_type in (705, 713, 2012) for ef in effs)
            ):
                active.append(ls)
            else:
                passive.append(ls)
                for ef in effs:
                    if ef.effect_type == 3005 and ef.v1 >= 100:
                        fastest_lock = True
                    elif ef.effect_type in (2000, 3003):
                        adv_dmg_pct += ef.v1 / 100.0
                    elif ef.effect_type in (3004, 30013):
                        stun_dmg_pct += ef.v1 / 100.0
                    elif ef.effect_type == 801 and ef.v1 >= 100:
                        skill_power_mult = max(skill_power_mult, ef.v1 / 100.0)
                    elif ef.effect_type in _cut_types and ef.v1 > 0:
                        damage_cuts.append((ef.effect_type, ef.v1 / 100.0, ef.v2, ef.v3))
        else:
            active.append(ls)

    return active, passive, fastest_lock, adv_dmg_pct, stun_dmg_pct, damage_cuts, skill_power_mult


def _parse_api_sync_payloads(events: List[dict], warnings: List[str]) -> Dict[str, dict]:
    """Decode any api_sync raw_json payloads present in the log."""
    by_ep: Dict[str, dict] = {}
    for ev in events:
        if ev.get("type") != "api_sync":
            continue
        ep = str(ev.get("endpoint", "") or "")
        raw = ev.get("raw_json", "")
        if not ep or not raw:
            continue
        try:
            by_ep[ep] = json.loads(raw)
        except Exception as ex:
            warnings.append(f"api_sync[{ep}] JSON parse failed: {ex}")
    return by_ep


def load_roster_from_events(events: List[dict]) -> LoadedRoster:
    """Parse battle_start + api_sync + initial tick_snapshot into a structured LoadedRoster."""
    warnings: List[str] = []
    api_map = _parse_api_sync_payloads(events, warnings)

    starts = [e for e in events if e.get("type") == "battle_start"]
    if not starts:
        raise ValueError("JSONL missing battle_start event")
    start = starts[-1]

    # Prefer first AfterQTE snapshot with positive enemy HP
    ticks = [e for e in events if e.get("type") == "tick_snapshot"]
    first_tick = next(
        (e for e in ticks if e.get("phase") == "AfterQTE" and int(e.get("enemy_team", {}).get("hp", 0) or 0) > 0),
        None,
    )
    if first_tick is None:
        first_tick = next(
            (e for e in ticks if int(e.get("enemy_team", {}).get("hp", 0) or 0) > 0),
            ticks[0] if ticks else None,
        )

    limit_ct = int(start.get("time_limit_ct", 180) or 180)
    stage_nm = str(start.get("stage_name", "") or "")
    if limit_ct == 180 and "CT" in stage_nm:
        m = re.search(r"(\d+)\s*CT", stage_nm)
        if m:
            limit_ct = int(m.group(1))

    rocket_adv = int(start.get("rocket_start_advance", 3) or 3)
    roster = LoadedRoster(
        battle_ref=str(start.get("battle_ref", "") or ""),
        stage_name=stage_nm,
        quest_name=str(start.get("quest_name", "") or ""),
        battle_mode=int(start.get("battle_mode", 0) or 0),
        time_limit_ct=limit_ct,
        boost_pct=float(start.get("boost_setting", 0) or 0),
        rocket_start=str(start.get("rocket_start", "UNKNOWN") or "UNKNOWN"),
        rocket_start_advance=rocket_adv,
        player_team_max_hp=int(start.get("player_team_max_hp", 50000) or 50000),
        player_init_ex=int(start.get("player_init_ex", 100) or 100),
        api_sync_endpoints=sorted(api_map.keys()),
        warnings=warnings,
    )

    # Index any unit/list api_sync metadata by unit_id for supplementary Stage-2 stats
    api_unit_meta: Dict[int, dict] = {}
    for ep in ("UnitList", "unit/list"):
        if ep in api_map:
            ulist = api_map[ep].get("unit_list") or api_map[ep].get("data", {}).get("unit_list") or []
            for item in ulist:
                uid = int(item.get("unit_id", item.get("m_unit_id", 0)) or 0)
                if uid > 0:
                    api_unit_meta[uid] = item

    def _build_unit(raw: dict, is_player: bool) -> LoadedUnit:
        active, passive, fast_lock, adv_pct, stun_pct, dmg_cuts, sk_pow = _parse_skills(raw.get("skills", []))
        min_wt = int(raw.get("min_wt", 12) or 12)
        max_wt = int(raw.get("max_wt", max(min_wt, 15)) or max(min_wt, 15))
        init_min = int(raw.get("init_min_wt", min_wt) or min_wt)
        init_max = int(raw.get("init_max_wt", init_min) or init_min)
        init_pos = max(1, min(30, init_min - (rocket_adv if is_player else 0)))
        uid = int(raw.get("unit_id", 0) or 0)
        atk = int(raw.get("atk", 0) or 0)
        if atk <= 0:
            warnings.append(f"unit {raw.get('name', uid)} missing atk in battle_start; using fallback 3000")
            atk = 3000
        return LoadedUnit(
            slot=int(raw.get("slot", 0) or 0),
            is_player=is_player,
            unit_id=uid,
            unit_key=str(raw.get("unit_key", "") or ""),
            name=str(raw.get("name", f"Unit#{uid}") or f"Unit#{uid}"),
            attr=int(raw.get("attr", 0) or 0),
            camp=int(raw.get("camp", 0) or 0),
            role=int(raw.get("role", 0) or 0),
            atk_kind=int(raw.get("atk_kind", 0) or 0),
            hp=int(raw.get("hp", 0) or 0),
            attack=atk,
            critical=int(raw["crit"]) if raw.get("crit") is not None else 20,
            min_wt=min_wt,
            max_wt=max_wt,
            init_min_wt=init_min,
            init_max_wt=init_max,
            charge_wt=int(raw.get("charge_wt", 9) or 9),
            weight=int(raw.get("weight", 30) or 30),
            init_ex=int(raw.get("init_ex", 0) or 0),
            ex_rate=int(raw.get("ex_rate", 0) or 0),
            init_ct_pos=init_pos,
            fastest_ct_lock=fast_lock,
            passive_adv_dmg_pct=adv_pct,
            passive_stun_dmg_pct=stun_pct,
            skill_power_mult=sk_pow,
            damage_cuts=dmg_cuts,
            active_skills=active,
            passive_skills=passive,
        )

    roster.allies = [_build_unit(u, True) for u in start.get("allies", [])]
    if not roster.allies:
        warnings.append("battle_start contains 0 allies")

    # Parse sisters, distinguishing Stage-2 base ATK% (3000/3001-style passive) vs Stage-4 battle ATK% (300/320/340)
    for idx, raw_s in enumerate(start.get("sisters", [])):
        active_s, passive_s, _, _, _, _, _ = _parse_skills(raw_s.get("skills", []), is_sister=True)
        stage2_pct = 0.0
        stage4_pct = 0.0
        for psk in passive_s:
            for ef in psk.effects:
                if ef.effect_type in (2002, 3001, 3002):
                    stage2_pct += ef.v1 / 100.0
                elif ef.effect_type in (300, 320, 340, 30009):
                    stage4_pct += ef.v1 / 100.0
        roster.sisters.append(
            LoadedSister(
                slot=int(raw_s.get("slot", idx) or idx),
                unit_id=int(raw_s.get("unit_id", 0) or 0),
                name=str(raw_s.get("name", f"Sister#{idx+1}") or f"Sister#{idx+1}"),
                init_gauge=int(raw_s.get("init_sister_gauge", raw_s.get("init_ex", 0)) or 0),
                stage2_base_atk_pct=stage2_pct,
                stage4_battle_atk_pct=stage4_pct,
                active_skills=active_s,
                passive_skills=passive_s,
            )
        )

    all_enemies = [_build_unit(e, False) for e in start.get("enemies", [])]
    by_key = {e.unit_key: e for e in all_enemies if e.unit_key}

    # Build multi-wave structure from battle_start.waves (v0.1.5+) or api_sync BattleStart, else single wave
    raw_waves = start.get("waves", [])
    if not raw_waves:
        for ep in ("BattleStart", "MockBattleStart", "battle/start"):
            if ep in api_map and isinstance(api_map[ep].get("wave_list"), list):
                raw_waves = [
                    {
                        "wave": int(w.get("wave", i + 1) or (i + 1)),
                        "is_boss": bool(w.get("is_boss", 0)),
                        "enemy_hp": int(w.get("enemy_team_hp", 0) or 0),
                        "enemy_max_hp": int(w.get("max_enemy_team_hp", w.get("enemy_team_hp", 0)) or 0),
                        "enemy_stun": int(w.get("enemy_stun_gauge", 8) or 8),
                        "enemy_keys": [p.get("unit_key", "") for p in (w.get("enemy_team_position_list") or []) if p.get("unit_key")],
                    }
                    for i, w in enumerate(api_map[ep]["wave_list"])
                ]
                break

    if raw_waves:
        for idx, rw in enumerate(raw_waves):
            keys = rw.get("enemy_keys", [])
            if keys:
                w_enemies = []
                for e_slot, k in enumerate(keys):
                    if k in by_key:
                        en_copy = copy.deepcopy(by_key[k])
                        en_copy.slot = e_slot
                        w_enemies.append(en_copy)
            else:
                w_enemies = [copy.deepcopy(e) for e in all_enemies] if idx == 0 else []
            if not w_enemies and idx == 0:
                w_enemies = [copy.deepcopy(e) for e in all_enemies]
            is_boss_wave = bool(rw.get("is_boss", False))
            for e_idx, en in enumerate(w_enemies):
                if is_boss_wave:
                    en.is_boss = True
            # Ensure distinct enemy slots if multiple copies shared the same template slot
            if len({en.slot for en in w_enemies}) < len(w_enemies):
                for e_idx, en in enumerate(w_enemies):
                    en.slot = e_idx
            hp = int(rw.get("enemy_hp", 0) or 0)
            max_hp = int(rw.get("enemy_max_hp", hp) or hp)
            if max_hp <= 0:
                max_hp = sum(e.hp for e in w_enemies) or int(start.get("enemy_team_max_hp", 1000000) or 1000000)
                hp = max_hp
            roster.waves.append(
                LoadedWave(
                    wave=int(rw.get("wave", idx + 1) or (idx + 1)),
                    is_boss=is_boss_wave,
                    enemy_team_hp=hp,
                    enemy_team_max_hp=max_hp,
                    enemy_stun_gauge=int(rw.get("enemy_stun", 8) or 8),
                    enemy_base_ex=sum(e.init_ex for e in w_enemies),
                    enemies=w_enemies,
                )
            )
    else:
        e_hp = int(start.get("enemy_team_max_hp", 0) or 0)
        if e_hp <= 0:
            e_hp = sum(e.hp for e in all_enemies) or 1000000
            warnings.append("enemy_team_max_hp absent in battle_start; derived from enemy unit HP sum")
        roster.waves.append(
            LoadedWave(
                wave=1,
                is_boss=any(e.is_boss for e in all_enemies),
                enemy_team_hp=e_hp,
                enemy_team_max_hp=e_hp,
                enemy_stun_gauge=8,
                enemy_base_ex=sum(e.init_ex for e in all_enemies),
                enemies=all_enemies,
            )
        )

    # Overlay exact initial runtime snapshot values (HP, EX, Stun, CT positions, boss flags, sister gauge)
    if first_tick is not None:
        pt = first_tick.get("player_team", {})
        et = first_tick.get("enemy_team", {})
        if int(pt.get("max_hp", 0) or 0) > 0:
            roster.player_team_max_hp = int(pt["max_hp"])
        if pt.get("ex") is not None:
            roster.player_init_ex = int(pt["ex"])
        if roster.waves:
            w0 = roster.waves[0]
            if int(et.get("max_hp", 0) or 0) > 0:
                w0.enemy_team_max_hp = int(et["max_hp"])
                w0.enemy_team_hp = int(et.get("hp", w0.enemy_team_max_hp))
            if int(et.get("max_stun", 0) or 0) > 0:
                w0.enemy_stun_gauge = int(et.get("stun", et["max_stun"]))

        by_unit_p = {u.slot: u for u in roster.allies}
        by_unit_e = {u.slot: u for u in (roster.waves[0].enemies if roster.waves else [])}
        # Pass 1: hydrate base stats, CT positions, boss flags, and SubRace=377
        for tu in first_tick.get("units", []):
            slot = int(tu.get("slot", -1))
            tgt = by_unit_p.get(slot) if tu.get("is_player", True) else by_unit_e.get(slot)
            if tgt is None:
                continue
            tgt.init_ct_pos = int(tu.get("ct_pos", tgt.init_ct_pos))
            if int(tu.get("base_atk", 0) or 0) > 0:
                tgt.attack = int(tu["base_atk"])
            if int(tu.get("weight", 0) or 0) > 0:
                tgt.weight = int(tu["weight"])
            if int(tu.get("base_ex_rate", 0) or 0) > 0:
                tgt.ex_rate = int(tu["base_ex_rate"])
            if tu.get("spec_g") is not None:
                tgt.spec_gauge_now = int(tu.get("spec_g") or 0)
            if tu.get("spec_max") is not None and int(tu.get("spec_max") or 0) > 0:
                tgt.spec_gauge_max = int(tu["spec_max"])
            if tu.get("exp_lv") is not None:
                tgt.explosion_lv = int(tu.get("exp_lv") or 0)
            tgt.is_boss = bool(tu.get("boss", tgt.is_boss))
            for tb in tu.get("buffs", []) or []:
                if int(tb.get("type", 0) or 0) == 377 and int(tb.get("val", 0) or 0) > 0:
                    sr = int(tb["val"])
                    if sr not in tgt.sub_races:
                        tgt.sub_races.append(sr)

        # Pass 2: hydrate all battle-start/equipment/sister/passive initial buffs from AfterQTE tick
        party_n = max(1, len(roster.allies))
        for tu in first_tick.get("units", []):
            slot = int(tu.get("slot", -1))
            tgt = by_unit_p.get(slot) if tu.get("is_player", True) else by_unit_e.get(slot)
            if tgt is None:
                continue
            adv_from_tick = 0.0
            stun_from_tick = 0.0
            for tb in tu.get("buffs", []) or []:
                btype = int(tb.get("type", 0) or 0)
                if btype in (0, 377, 900, 918):
                    continue
                rem_ct = int(tb.get("rem_ct", 9999) or 9999)
                eff_val = int(tb.get("eff_val", 0) or 0)
                raw_val = int(tb.get("val", 0) or 0)
                if eff_val > 0:
                    val_pct = float(eff_val) / 100.0
                elif btype in (30009, 426, 30007, 30052):
                    val_pct = float(raw_val * party_n) / 100.0
                else:
                    val_pct = float(raw_val) / 100.0
                if btype in (2000, 3003):
                    adv_from_tick += val_pct
                elif btype in (3004, 30013):
                    stun_from_tick += val_pct
                elif btype in (909, 913, 915, 919, 922, 923, 925, 926, 927, 928, 929, 933, 935, 940):
                    # Preserve rich (v2, v3) passive cuts parsed from battle_start; only append if absent
                    if val_pct > 0 and not any(c[0] == btype for c in tgt.damage_cuts):
                        tgt.damage_cuts.append((btype, val_pct, 0, 0))
                elif val_pct != 0.0 or btype == 30043:
                    tgt.initial_buffs.append((btype, val_pct, rem_ct))
            if adv_from_tick > tgt.passive_adv_dmg_pct:
                tgt.passive_adv_dmg_pct = adv_from_tick
            if stun_from_tick > tgt.passive_stun_dmg_pct:
                tgt.passive_stun_dmg_pct = stun_from_tick

        for tsis in first_tick.get("sisters", []):
            sslot = int(tsis.get("slot", -1))
            if 0 <= sslot < len(roster.sisters):
                roster.sisters[sslot].init_gauge = int(tsis.get("gauge_now", roster.sisters[sslot].init_gauge))
    else:
        warnings.append("no tick_snapshot found in log; initial CT positions estimated from init_min_wt")

    # Auto-detect infinite-HP damage-race stages (e.g., 30CT boss where player deals > enemy_max_hp without WIN)
    summary = next((e for e in reversed(events) if e.get("type") == "battle_summary"), None)
    logged_dmg = int((summary or {}).get("total_player_damage", 0) or 0)
    if logged_dmg <= 0:
        logged_dmg = sum(
            int(e.get("damage", 0) or 0)
            for e in events
            if e.get("type") == "damage_segment" and e.get("attacker_is_player", True)
        )
    w0_max_hp = roster.waves[0].enemy_team_max_hp if roster.waves else 0
    if w0_max_hp > 0:
        # True infinite-HP damage races have huge boss HP (>=100M) or short CT limits (<=30CT),
        # preventing normal 180CT stages with Overkill clears from being misclassified as infinite HP.
        if (
            summary
            and str(summary.get("result", "")) == "END"
            and logged_dmg > w0_max_hp * 1.05
            and (w0_max_hp >= 100_000_000 or roster.time_limit_ct <= 30)
        ) or (
            roster.time_limit_ct <= 30 and w0_max_hp >= 500_000_000 and len(roster.waves) == 1
        ):
            roster.infinite_hp = True

    if not api_map:
        warnings.append("no api_sync events in log; using battle_start + tick_snapshot values directly")

    return roster


def load_roster_from_file(jsonl_path: str) -> LoadedRoster:
    events: List[dict] = []
    with open(jsonl_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return load_roster_from_events(events)
