"""
Automatic post-battle mistake attribution engine (WP-2 Task 2.1).
Detects and quantifies 4 high-frequency strategic mistakes in actual_trace vs optimal_trace:
  1. EX_OVERFLOW          : EX gain exceeds 400 cap, wasting EX gauge.
  2. PRE_BURST_BUFF_EXPIRY: Key ATK / Crit / CritDmg / DmgTaken buff expired 1-3 CT before a high-multiplier EX burst.
  3. UNISON_LEADER_ORDER  : Swapping Unison leader among arrived allies yields higher compatibility or break-before-burst damage.
  4. LOOP_1CT_BREAK       : Ally returned at 5 CT floor (or pull-forward available) failed to chain into a 1 CT arrival.
Every mistake quantifies both damage_loss and Total War score_loss:
  TW_Score = 2000*(log4(MaxDmg))^2 + 1000*(log4(Overkill))^2.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from engine import (
    ActionDecision,
    BattleState,
    SimBuff,
    apply_player_decision,
    step_until_player_decision,
)
from mechanics import (
    compute_total_war_max_dmg_score,
    compute_total_war_overkill_score,
)
from skill_interpreter import (
    ATK_UP_TYPES,
    CRIT_DMG_TYPES,
    CRIT_RATE_TYPES,
    DMG_TAKEN_UP_TYPES,
    NAMED_DEBUFF_DEFAULTS,
    PULL_FORWARD_TYPES,
)

KEY_BURST_BUFF_TYPES = ATK_UP_TYPES | CRIT_RATE_TYPES | CRIT_DMG_TYPES | DMG_TAKEN_UP_TYPES | set(NAMED_DEBUFF_DEFAULTS.keys())


def _score_delta(base_max_dmg: int, base_ok: int, alt_max_dmg: int, alt_ok: int) -> float:
    base_s = compute_total_war_max_dmg_score(base_max_dmg) + compute_total_war_overkill_score(base_ok)
    alt_s = compute_total_war_max_dmg_score(alt_max_dmg) + compute_total_war_overkill_score(alt_ok)
    return round(max(0.0, alt_s - base_s), 2)


def _has_pull_skill(unit) -> bool:
    for sk in getattr(unit, "skills", []):
        for ef in getattr(sk, "effects", []):
            if ef.effect_type in PULL_FORWARD_TYPES:
                return True
    return False


def analyze_mistakes(
    initial_state: BattleState,
    actual_replay: BattleState,
    optimal_state: Optional[BattleState] = None,
    recorded_base_cts: Optional[List[int]] = None,
    recorded_return_cts: Optional[List[int]] = None,
) -> List[dict]:
    """
    Replay actual_replay step-by-step from initial_state to run exact counterfactual checks
    at each decision point, returning structured mistake diagnostics with damage & score impact.
    """
    mistakes: List[dict] = []
    st = initial_state.clone()
    step_until_player_decision(st)

    base_peak = max(actual_replay.max_single_hit, actual_replay.max_turn_damage, 1)
    base_ok = actual_replay.overkill_damage
    unit_names = {u.slot: u.name for u in initial_state.allies}

    # Track recent buff expirations on both allies and enemies as we advance through the actual trace
    # Map: (is_player, slot) -> list of (expired_ct, skill_type, value)
    expired_log: List[Tuple[int, bool, int, int, float]] = []

    def _record_expirations_between(prev_state: BattleState, next_state: BattleState) -> None:
        # Compare buff counts/rem_ct transitions from prev_state to next_state
        dt = max(0, next_state.ct - prev_state.ct)
        if dt <= 0:
            return
        for u in prev_state.allies:
            for b in u.buffs:
                if b.rem_ct < 999 and 1 <= b.rem_ct <= dt:
                    exp_ct = prev_state.ct + b.rem_ct
                    if b.skill_type in KEY_BURST_BUFF_TYPES:
                        expired_log.append((exp_ct, True, u.slot, b.skill_type, b.value))
        for e in prev_state.enemies:
            for b in e.buffs:
                if b.rem_ct < 999 and 1 <= b.rem_ct <= dt:
                    exp_ct = prev_state.ct + b.rem_ct
                    if b.skill_type in KEY_BURST_BUFF_TYPES:
                        expired_log.append((exp_ct, False, e.slot, b.skill_type, b.value))

    for step_idx, step in enumerate(actual_replay.history):
        if st.done:
            break
        dec = step.decision
        pre_state = st.clone()
        arrived = pre_state.arrived_allies()

        # --- Detector 1: EX_OVERFLOW (> 400 cap) ---
        if step.ex_overflow > 0:
            # Estimate damage opportunity cost proportional to wasted EX fraction of an EX1 (100 EX)
            ref_atk = max((u.battle_atk() for u in pre_state.alive_allies()), default=5000)
            est_dmg_loss = int(round((step.ex_overflow / 100.0) * ref_atk * 2.5))
            sc_loss = _score_delta(base_peak, base_ok, base_peak + est_dmg_loss, base_ok)
            mistakes.append(
                {
                    "step": step_idx + 1,
                    "ct": step.ct,
                    "category": "EX_OVERFLOW",
                    "severity": "high" if step.ex_overflow >= 40 else "medium",
                    "summary": f"EX溢出浪费 +{step.ex_overflow} EX (动作前 {step.ex_before} -> 上限 400)",
                    "detail": {
                        "ex_before": step.ex_before,
                        "ex_after": step.ex_after,
                        "wasted_ex": step.ex_overflow,
                    },
                    "damage_loss": est_dmg_loss,
                    "score_loss": sc_loss,
                }
            )

        # --- Detector 2: PRE_BURST_BUFF_EXPIRY (key buff expired 1-3 CT before high-mult EX burst) ---
        has_ex_burst = dec.kind == "ATTACK" and any(v in (1, 2) for v in dec.ex_choices.values())
        if has_ex_burst:
            burst_slots = {slot for slot, ex_idx in dec.ex_choices.items() if ex_idx in (1, 2)}
            missed_buffs = [
                (exp_ct, is_p, slot, stype, val)
                for (exp_ct, is_p, slot, stype, val) in expired_log
                if 1 <= (step.ct - exp_ct) <= 3 and ((is_p and slot in burst_slots) or (not is_p and slot == dec.target_slot))
            ]
            if missed_buffs:
                # Exact counterfactual: re-apply those just-expired buffs on a clone and re-execute the same decision!
                cf = pre_state.clone()
                for _exp_ct, is_p, slot, stype, val in missed_buffs:
                    pool = cf.allies if is_p else cf.enemies
                    tgt_u = next((u for u in pool if u.slot == slot), None)
                    if tgt_u is not None:
                        tgt_u.add_buff(stype, val, 5)
                apply_player_decision(cf, dec)
                cf_dmg = cf.history[-1].damage_dealt if cf.history else step.damage_dealt
                dmg_loss = max(0, cf_dmg - step.damage_dealt)
                if dmg_loss > 0:
                    sc_loss = _score_delta(
                        base_peak,
                        base_ok,
                        max(base_peak, cf_dmg),
                        max(base_ok, cf.overkill_damage),
                    )
                    early_cts = sorted({step.ct - x[0] for x in missed_buffs})
                    mistakes.append(
                        {
                            "step": step_idx + 1,
                            "ct": step.ct,
                            "category": "PRE_BURST_BUFF_EXPIRY",
                            "severity": "high",
                            "summary": f"爆发前关键Buff提前 {early_cts[0]} CT 过期 (损失 {dmg_loss:,} 伤害)",
                            "detail": {
                                "expired_early_ct": early_cts,
                                "expired_count": len(missed_buffs),
                                "actual_dmg": step.damage_dealt,
                                "with_buff_dmg": cf_dmg,
                            },
                            "damage_loss": dmg_loss,
                            "score_loss": sc_loss,
                        }
                    )

        # --- Detector 3: UNISON_LEADER_ORDER (swapping Unison leader gives strictly higher damage) ---
        if dec.kind == "ATTACK" and len(arrived) >= 2:
            # Evaluate exact actual damage from pre_state and every alternative leader in arrived
            actual_cf = pre_state.clone()
            apply_player_decision(actual_cf, dec)
            actual_turn_dmg = actual_cf.history[-1].damage_dealt if actual_cf.history else step.damage_dealt

            best_alt_ldr = None
            best_alt_dmg = actual_turn_dmg
            best_alt_ok = actual_cf.overkill_damage
            for alt_u in arrived:
                if alt_u.slot == dec.leader_slot:
                    continue
                alt_dec = ActionDecision(
                    ct=dec.ct,
                    kind=dec.kind,
                    leader_slot=alt_u.slot,
                    target_slot=dec.target_slot,
                    ex_choices=dict(dec.ex_choices),
                )
                alt_cf = pre_state.clone()
                apply_player_decision(alt_cf, alt_dec)
                alt_dmg = alt_cf.history[-1].damage_dealt if alt_cf.history else 0
                if alt_dmg > best_alt_dmg:
                    best_alt_dmg = alt_dmg
                    best_alt_ldr = alt_u
                    best_alt_ok = alt_cf.overkill_damage

            # Require meaningful improvement (> 2% or > 500 dmg) to guarantee zero noise/false positives
            dmg_gain = best_alt_dmg - actual_turn_dmg
            if best_alt_ldr is not None and dmg_gain > max(500, int(actual_turn_dmg * 0.02)):
                cur_name = unit_names.get(dec.leader_slot, f"Slot{dec.leader_slot + 1}")
                sc_loss = _score_delta(base_peak, base_ok, max(base_peak, best_alt_dmg), max(base_ok, best_alt_ok))
                mistakes.append(
                    {
                        "step": step_idx + 1,
                        "ct": step.ct,
                        "category": "UNISON_LEADER_ORDER",
                        "severity": "high" if dmg_gain >= actual_turn_dmg * 0.1 else "medium",
                        "summary": f"Unison队长切为 {best_alt_ldr.name} (当前 {cur_name}) 可多打 +{dmg_gain:,} 伤害",
                        "detail": {
                            "actual_leader": cur_name,
                            "better_leader": best_alt_ldr.name,
                            "actual_turn_dmg": actual_turn_dmg,
                            "better_turn_dmg": best_alt_dmg,
                        },
                        "damage_loss": dmg_gain,
                        "score_loss": sc_loss,
                    }
                )

        # --- Detector 4: LOOP_1CT_BREAK (ally returned at 5 CT floor or pull skill skipped -> missed 5->1 CT chain) ---
        if dec.kind == "ATTACK" and arrived:
            # Check if an ally at 5 CT floor (or within 2..6 CT) could have been pulled to 1 CT by an affordable EX1/EX2
            # that the player did NOT cast!
            others_behind = [u for u in pre_state.alive_allies() if u not in arrived and not u.is_stun and 2 <= u.ct_pos <= 6]
            if others_behind:
                for u in arrived:
                    chosen_ex = dec.ex_choices.get(u.slot, 0)
                    if chosen_ex != 0 or not _has_pull_skill(u):
                        continue
                    # Check if u has an affordable pull skill that would land at least one ally onto 1 CT
                    for sk_idx, sk in enumerate(u.skills[:2], start=1):
                        if pre_state.player_ex < sk.cost_ex:
                            continue
                        if not any(ef.effect_type in PULL_FORWARD_TYPES for ef in sk.effects):
                            continue
                        cf_pull = pre_state.clone()
                        alt_ex = dict(dec.ex_choices)
                        alt_ex[u.slot] = sk_idx
                        alt_dec = ActionDecision(
                            ct=dec.ct,
                            kind="ATTACK",
                            leader_slot=dec.leader_slot,
                            target_slot=dec.target_slot,
                            ex_choices=alt_ex,
                        )
                        apply_player_decision(cf_pull, alt_dec)
                        # Compare next ally arrival CT: did pull achieve 1 CT chain while actual did not?
                        act_after = pre_state.clone()
                        apply_player_decision(act_after, dec)
                        act_min_ct = min((a.ct_pos for a in act_after.alive_allies() if not a.is_stun and a.ct_pos > 0), default=99)
                        cf_min_ct = min((a.ct_pos for a in cf_pull.alive_allies() if not a.is_stun and a.ct_pos > 0), default=99)
                        if cf_min_ct == 1 and act_min_ct >= 3:
                            saved_ct = act_min_ct - cf_min_ct
                            cf_dmg = cf_pull.history[-1].damage_dealt if cf_pull.history else step.damage_dealt
                            ref_dmg = max(1, step.damage_dealt, int(u.battle_atk() * 1.5))
                            est_loss = max(0, cf_dmg - step.damage_dealt) + int(ref_dmg * 0.25 * saved_ct)
                            sc_loss = _score_delta(base_peak, base_ok, max(base_peak, base_peak + est_loss), base_ok)
                            mistakes.append(
                                {
                                    "step": step_idx + 1,
                                    "ct": step.ct,
                                    "category": "LOOP_1CT_BREAK",
                                    "severity": "high",
                                    "summary": f"1CT循环断链: {u.name} 未释放拉条EX{sk_idx}, 友军落点 {act_min_ct}CT (本可拉至1CT衔接)",
                                    "detail": {
                                        "unit": u.name,
                                        "suggested_ex": sk_idx,
                                        "actual_next_ct": act_min_ct,
                                        "pulled_next_ct": cf_min_ct,
                                        "saved_ct": saved_ct,
                                    },
                                    "damage_loss": est_loss,
                                    "score_loss": sc_loss,
                                }
                            )
                            break

        # Advance main replay state cleanly to next decision while recording buff expirations
        apply_player_decision(
            st,
            dec,
            recorded_base_cts=recorded_base_cts,
            recorded_return_cts=recorded_return_cts,
        )
        post_act = st.clone()
        step_until_player_decision(st)
        _record_expirations_between(post_act, st)

    return mistakes
