"""
Team-agnostic, data-driven EX Overflow & Marginal EX ROI Auditor (Items 1-3).
Works on ANY team composition without per-character hardcoding:
  - Uses exact logged ex_delta events (v0.2.2+ TSKBattleTeam.AddExGague hook) when present,
    or reconstructs per-CT EX overflow estimates on historical v0.1.x-0.2.1 logs.
  - Attributes each EX cast's total marginal value = direct_dmg + buff_marginal_dmg
    (computed from actual observed team damage over the remaining active window [ct, min(end_ct, ct+dur)]),
    explicitly preserving 1CT loop-pull engines so mandatory pullers are never falsely flagged.
  - Identifies exact "小收益 EX" (low-ROI / endgame-wasted EX casts) and recommends higher-ROI swaps.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from mechanics import EX_GAUGE_CAP, compute_ex_gain, compute_unison_ex_gain
from skill_interpreter import (
    ATK_UP_TYPES,
    CRIT_DMG_TYPES,
    DMG_TAKEN_UP_TYPES,
    NAMED_DEBUFF_DEFAULTS,
    PULL_FORWARD_TYPES,
)


def _match_skill_meta(start: dict, unit_id: int, skill_id: int, skill_name: str) -> Optional[dict]:
    """Find skill metadata from battle_start by positive skill_id or (unit_id, skill_name)."""
    for u in start.get("allies", []) or []:
        if unit_id and int(u.get("unit_id", 0)) != unit_id:
            continue
        for sk in u.get("skills", []) or []:
            if int(sk.get("cost_ex", -1)) < 0:
                continue
            if skill_id > 0 and int(sk.get("id", 0)) == skill_id:
                return sk
            if skill_name and str(sk.get("name", "")) == skill_name:
                return sk
    # Fallback by skill_name alone
    for u in start.get("allies", []) or []:
        for sk in u.get("skills", []) or []:
            if int(sk.get("cost_ex", -1)) >= 0 and skill_name and str(sk.get("name", "")) == skill_name:
                return sk
    return None


def _estimate_skill_buff_profile(sk: Optional[dict], party_size: int = 5) -> dict:
    """Summarize a skill's buff/debuff/pull profile generically from battle_start effects."""
    atk_pct = 0.0
    crit_dmg_pct = 0.0
    vuln_pct = 0.0
    named_pct = 0.0
    max_dur = 0
    has_pull = False
    pull_ct = 0
    if not sk:
        return {
            "atk_pct": 0.0,
            "crit_dmg_pct": 0.0,
            "vuln_pct": 0.0,
            "named_pct": 0.0,
            "duration_ct": 0,
            "has_pull": False,
            "pull_ct": 0,
        }

    for ef in sk.get("effects", []) or []:
        et = int(ef.get("type", 0) or 0)
        v1 = int(ef.get("v1", 0) or 0)
        v2 = int(ef.get("v2", 0) or 0)
        v3 = int(ef.get("v3", 0) or 0)
        dur = int(ef.get("time", 0) or 0)

        if et in PULL_FORWARD_TYPES:
            has_pull = True
            pull_ct = max(pull_ct, abs(v1) if v1 != 0 else 5)
        elif et in ATK_UP_TYPES:
            val = (v1 * party_size / 100.0) if et == 30009 else (v1 / 100.0)
            atk_pct += val
            max_dur = max(max_dur, dur if dur > 0 else 20)
        elif et in CRIT_DMG_TYPES:
            val = (v1 * party_size / 100.0) if et == 30007 else (v1 / 100.0)
            crit_dmg_pct += val
            max_dur = max(max_dur, dur if dur > 0 else 20)
        elif et in DMG_TAKEN_UP_TYPES:
            if et == 426:
                val = v1 * party_size / 100.0
            elif et == 447:
                val = (v3 if v3 > 0 else v1 + v2 * 5) / 100.0
            else:
                val = v1 / 100.0
            vuln_pct += val
            max_dur = max(max_dur, dur if dur > 0 else 20)
        elif et in NAMED_DEBUFF_DEFAULTS:
            named_pct += (v1 / 100.0) if v1 > 0 else NAMED_DEBUFF_DEFAULTS[et]
            max_dur = max(max_dur, dur if dur > 0 else 20)

    return {
        "atk_pct": atk_pct,
        "crit_dmg_pct": crit_dmg_pct,
        "vuln_pct": vuln_pct,
        "named_pct": named_pct,
        "duration_ct": max_dur,
        "has_pull": has_pull,
        "pull_ct": pull_ct,
    }


def _audit_ex_overflow(events: List[dict], ticks_by_ct: Dict[int, dict], commits_by_ct: Dict[int, list]) -> dict:
    """Compute exact EX overflow from ex_delta hook events, or estimate from ticks + Unison gains."""
    ex_deltas = [e for e in events if e.get("type") == "ex_delta" and e.get("is_player", True)]
    if ex_deltas:
        ovf_events = []
        total_gained = 0
        total_spent = 0
        total_ovf = 0
        for d in ex_deltas:
            delta = int(d.get("delta", 0) or 0)
            ovf = int(d.get("overflow", 0) or 0)
            if delta > 0:
                total_gained += delta
            elif delta < 0:
                total_spent += -delta
            if ovf > 0:
                total_ovf += ovf
                ovf_events.append(
                    {
                        "ct": int(d.get("ct", 0)),
                        "before": int(d.get("before", 0)),
                        "delta": delta,
                        "after": int(d.get("after", 0)),
                        "overflow": ovf,
                        "exact": True,
                    }
                )
        return {
            "mode": "exact_hook",
            "total_ex_gained": total_gained,
            "total_ex_spent": total_spent,
            "total_ex_overflow": total_ovf,
            "overflow_count": len(ovf_events),
            "missed_ex2_equiv": round(total_ovf / 180.0, 2),
            "events": ovf_events,
        }

    # Historical log fallback (pre-v0.2.2 without AddExGague hook):
    # Estimate lower-bound overflow whenever a turn starts or ends at >= 385 EX with positive Unison/normal gain!
    est_events = []
    est_total = 0
    for ct in sorted(commits_by_ct.keys()):
        cs = commits_by_ct[ct]
        t_now = ticks_by_ct.get(ct)
        t_next = ticks_by_ct.get(ct + 1)
        if not t_now:
            continue
        start_ex = int(t_now.get("player_team", {}).get("ex", 0) or 0)
        end_ex = int(t_next.get("player_team", {}).get("ex", start_ex) or 0) if t_next else start_ex

        atk_cmd = next((c for c in cs if c.get("command") == "Attack"), None)
        actors = atk_cmd.get("actors", []) if atk_cmd else []
        n_actors = len(actors)
        if n_actors <= 0:
            continue

        # Estimate normal + unison EX gain on this turn
        units_map = {int(u.get("slot", -1)): u for u in t_now.get("units", []) if u.get("is_player")}
        norm_gain = 0
        for sl in actors:
            u = units_map.get(sl)
            ex_rate = int(u.get("base_ex_rate", 0) or 0) if u else 0
            div = 3.0 if (u and u.get("charged")) else 3.75
            norm_gain += compute_ex_gain(ex_rate, 0.0, div)
        uni_gain = compute_unison_ex_gain(n_actors) if n_actors >= 2 else 0

        # Check end-of-turn Unison overflow when ending at 400 (or >= 393 after big 5-unit Unison)
        ex_casts = [c for c in cs if c.get("command") in ("Ex1", "Ex2")]
        last_ex_before = int(ex_casts[-1].get("player_ex_before", start_ex)) if ex_casts else start_ex
        if end_ex >= EX_GAUGE_CAP and (uni_gain > 0 or start_ex >= 380):
            # Conservative lower bound: when ending capped at 400 after a Unison, estimate excess from Unison/start
            est_ovf = max(10, min(uni_gain, max(0, last_ex_before + uni_gain - EX_GAUGE_CAP))) if ex_casts else max(0, start_ex + norm_gain + uni_gain - EX_GAUGE_CAP)
            if est_ovf > 0:
                est_total += est_ovf
                est_events.append(
                    {
                        "ct": ct,
                        "before": start_ex,
                        "delta": norm_gain + uni_gain,
                        "after": end_ex,
                        "overflow": est_ovf,
                        "exact": False,
                    }
                )

    return {
        "mode": "estimated_from_ticks",
        "total_ex_gained": 0,
        "total_ex_spent": 0,
        "total_ex_overflow": est_total,
        "overflow_count": len(est_events),
        "missed_ex2_equiv": round(est_total / 180.0, 2),
        "events": est_events,
    }


def audit_ex_allocation(events: List[dict]) -> dict:
    """
    Full team-agnostic audit of EX overflow & marginal EX ROI across a battle log.
    Returns:
      {
        "overflow": {...},
        "skill_roi_ranking": [...],
        "cast_ledger": [...],
        "low_roi_findings": [...]
      }
    """
    starts = [e for e in events if e.get("type") == "battle_start"]
    start = starts[-1] if starts else {}
    summary = next((e for e in reversed(events) if e.get("type") == "battle_summary"), {}) or {}
    ticks_by_ct: Dict[int, dict] = {}
    for e in events:
        if e.get("type") == "tick_snapshot":
            ticks_by_ct[int(e.get("ct", 0))] = e

    commits_by_seq: Dict[int, dict] = {}
    for e in events:
        if e.get("type") == "action_commit" and e.get("is_player", True) and e.get("command") != "EnemyDeploy":
            commits_by_seq[int(e.get("seq", 0))] = e
    commits = [commits_by_seq[k] for k in sorted(commits_by_seq.keys())]

    commits_by_ct: Dict[int, list] = defaultdict(list)
    for c in commits:
        commits_by_ct[int(c.get("ct", 0))].append(c)

    segs = [e for e in events if e.get("type") == "damage_segment" and e.get("attacker_is_player", True)]
    ct_team_dmg: Dict[int, int] = defaultdict(int)
    for s in segs:
        ct_team_dmg[int(s.get("ct", 0))] += int(s.get("damage", 0) or 0)

    end_ct = max([int(summary.get("end_ct", 0) or 0)] + list(ticks_by_ct.keys()) + list(ct_team_dmg.keys()) + [1])
    party_size = max(1, len(start.get("allies", []) or []))

    overflow = _audit_ex_overflow(events, ticks_by_ct, commits_by_ct)

    # Audit every EX1 / EX2 cast
    cast_ledger: List[dict] = []
    skill_agg: Dict[str, dict] = {}

    for c in commits:
        cmd = str(c.get("command", ""))
        if cmd not in ("Ex1", "Ex2"):
            continue
        ct = int(c.get("ct", 0))
        uid = int(c.get("actor_unit_id", 0) or 0)
        actor_label = str(c.get("actor_name", "") or f"Unit#{uid}")
        short_skill = actor_label.split(":")[-1]
        skill_id = int(c.get("skill_id", 0) or 0)

        sk_meta = _match_skill_meta(start, uid, skill_id, short_skill)
        base_cost = int(sk_meta.get("cost_ex", 180 if cmd == "Ex2" else 90)) if sk_meta else (180 if cmd == "Ex2" else 90)
        actual_cost = int(c.get("actual_ex_cost", 0) or 0)
        eff_cost = actual_cost if actual_cost > 0 else max(1, base_cost)

        # Direct damage dealt by this unit's Skill hits on this CT
        direct_dmg = sum(
            int(s.get("damage", 0) or 0)
            for s in segs
            if int(s.get("ct", -1)) == ct and int(s.get("attacker_unit_id", -1)) == uid and s.get("hit_kind") == "Skill"
        )

        # Marginal buff/debuff contribution over actual observed remaining team damage in [ct, min(end_ct, ct + dur)]
        prof = _estimate_skill_buff_profile(sk_meta, party_size=party_size)
        dur = prof["duration_ct"]
        rem_window_dmg = 0
        if dur > 0:
            hi_ct = min(end_ct, ct + dur)
            # Exclude this cast's own direct damage on ct; attribute subsequent/teammate damage in window
            rem_window_dmg = max(0, sum(d for t_ct, d in ct_team_dmg.items() if ct <= t_ct <= hi_ct) - direct_dmg)

        # Estimate current baseline bracket denominators from tick_snapshot at ct so marginal delta is realistic
        t_snap = ticks_by_ct.get(ct)
        base_atk_mult = 4.0
        base_vuln_mult = 3.0
        base_crit_mult = 3.0
        if t_snap:
            # Estimate live denominators from observed buffs
            e_units = [u for u in t_snap.get("units", []) if not u.get("is_player") and not u.get("dead")]
            if e_units:
                eb = e_units[0].get("buffs", [])
                cur_vuln = 100.0 + sum((b.get("eff_val") or b.get("val", 0)) / 100.0 for b in eb if b.get("type") in DMG_TAKEN_UP_TYPES)
                base_vuln_mult = max(1.0, cur_vuln / 100.0)
            p_units = [u for u in t_snap.get("units", []) if u.get("is_player") and not u.get("dead")]
            if p_units:
                pb = p_units[0].get("buffs", [])
                cur_atk = 100.0 + sum((b.get("eff_val") or b.get("val", 0)) / 100.0 for b in pb if b.get("type") in ATK_UP_TYPES)
                cur_cd = 150.0 + sum((b.get("eff_val") or b.get("val", 0)) / 100.0 for b in pb if b.get("type") in CRIT_DMG_TYPES)
                base_atk_mult = max(1.0, cur_atk / 100.0)
                base_crit_mult = max(1.5, cur_cd / 100.0)

        frac_gain = 0.0
        if prof["atk_pct"] > 0:
            frac_gain += (prof["atk_pct"] / 100.0) / (base_atk_mult + prof["atk_pct"] / 100.0)
        if prof["crit_dmg_pct"] > 0:
            frac_gain += (prof["crit_dmg_pct"] / 100.0) / (base_crit_mult + prof["crit_dmg_pct"] / 100.0)
        if prof["vuln_pct"] > 0:
            frac_gain += (prof["vuln_pct"] / 100.0) / (base_vuln_mult + prof["vuln_pct"] / 100.0)
        if prof["named_pct"] > 0:
            # Target (+50%) adds 0.5 / 1.5 = 33.3% if newly applied, or refreshes existing
            frac_gain += 0.15

        buff_marginal_dmg = int(round(rem_window_dmg * min(0.65, frac_gain)))
        total_marginal_dmg = direct_dmg + buff_marginal_dmg
        dmg_per_ex = int(round(total_marginal_dmg / float(eff_cost)))
        rem_cts_left = max(0, end_ct - ct)

        # Classify verdict (never falsely flag mandatory 1CT pullers early/mid fight)
        is_endgame = rem_cts_left <= 2
        if prof["has_pull"] and not is_endgame:
            role_tag = "LOOP_ENGINE"
        elif buff_marginal_dmg > direct_dmg * 1.5:
            role_tag = "BUFF_ENGINE"
        else:
            role_tag = "BURST_DPS"

        entry = {
            "ct": ct,
            "rem_ct_after": rem_cts_left,
            "command": cmd,
            "actor_unit_id": uid,
            "actor_name": actor_label,
            "skill_name": short_skill,
            "ex_cost": eff_cost,
            "direct_dmg": direct_dmg,
            "buff_marginal_dmg": buff_marginal_dmg,
            "total_marginal_dmg": total_marginal_dmg,
            "dmg_per_ex": dmg_per_ex,
            "has_pull": prof["has_pull"],
            "role_tag": role_tag,
            "verdict": "OK",
        }
        cast_ledger.append(entry)

        agg = skill_agg.setdefault(
            actor_label,
            {
                "skill": actor_label,
                "casts": 0,
                "total_ex": 0,
                "total_direct_dmg": 0,
                "total_marginal_dmg": 0,
                "has_pull": prof["has_pull"],
            },
        )
        agg["casts"] += 1
        agg["total_ex"] += eff_cost
        agg["total_direct_dmg"] += direct_dmg
        agg["total_marginal_dmg"] += total_marginal_dmg

    # Compute team high-ROI benchmark (top quartile dmg_per_ex among burst casts in the last third of the fight)
    late_start = max(1, int(end_ct * 0.65))
    late_bursts = [x for x in cast_ledger if x["ct"] >= late_start and x["dmg_per_ex"] > 0]
    late_bursts.sort(key=lambda x: x["dmg_per_ex"], reverse=True)
    top_burst_ref = late_bursts[0] if late_bursts else None
    median_late_roi = late_bursts[len(late_bursts) // 2]["dmg_per_ex"] if late_bursts else 0

    # Detect low-ROI ("小收益 EX") casts:
    # Case A: Endgame cast (rem_ct_after <= 3) whose dmg_per_ex < 35% of top burst AND not an essential pull before final turn
    # Case B: Unison turn where another arrived ally had a higher-ROI skill available (from avail_ex or team ranking) and did not cast!
    low_roi_findings: List[dict] = []
    skill_avg_roi = {
        k: int(v["total_marginal_dmg"] // max(1, v["total_ex"]))
        for k, v in skill_agg.items()
    }

    for entry in cast_ledger:
        ct = entry["ct"]
        if top_burst_ref and ct >= late_start and entry["dmg_per_ex"] < int(top_burst_ref["dmg_per_ex"] * 0.30):
            # Endgame (last 2 CT) buffs/pulls with almost no remaining turns to benefit are prime low-ROI candidates
            if entry["rem_ct_after"] <= 2 and entry["direct_dmg"] < top_burst_ref["direct_dmg"] * 0.35:
                entry["verdict"] = "LOW_ROI_ENDGAME"
                est_gain = max(0, int((top_burst_ref["dmg_per_ex"] - entry["dmg_per_ex"]) * entry["ex_cost"] * 0.6))
                low_roi_findings.append(
                    {
                        "ct": ct,
                        "category": "LOW_ROI_ENDGAME",
                        "cast_skill": entry["actor_name"],
                        "ex_cost": entry["ex_cost"],
                        "cast_dmg_per_ex": entry["dmg_per_ex"],
                        "better_skill": top_burst_ref["actor_name"],
                        "better_dmg_per_ex": top_burst_ref["dmg_per_ex"],
                        "est_damage_gain": est_gain,
                        "reason": (
                            f"CT {ct} 残局仅余 {entry['rem_ct_after']}CT, {entry['actor_name']} 边际收益仅 "
                            f"{entry['dmg_per_ex']:,}/EX (Buff难吃满), 对比峰值技能 {top_burst_ref['actor_name']} ({top_burst_ref['dmg_per_ex']:,}/EX)"
                        ),
                    }
                )
            elif not entry["has_pull"] and entry["role_tag"] == "BURST_DPS" and entry["dmg_per_ex"] < int(median_late_roi * 0.45):
                entry["verdict"] = "LOW_ROI_BURST"
                est_gain = max(0, int((top_burst_ref["dmg_per_ex"] - entry["dmg_per_ex"]) * entry["ex_cost"] * 0.5))
                low_roi_findings.append(
                    {
                        "ct": ct,
                        "category": "LOW_ROI_BURST",
                        "cast_skill": entry["actor_name"],
                        "ex_cost": entry["ex_cost"],
                        "cast_dmg_per_ex": entry["dmg_per_ex"],
                        "better_skill": top_burst_ref["actor_name"],
                        "better_dmg_per_ex": top_burst_ref["dmg_per_ex"],
                        "est_damage_gain": est_gain,
                        "reason": (
                            f"CT {ct} {entry['actor_name']} 单点EX收益仅 {entry['dmg_per_ex']:,}/EX "
                            f"(低于后期中位数 {median_late_roi:,}/EX), 建议将EX留给 {top_burst_ref['actor_name']}"
                        ),
                    }
                )

        # Also check v0.2.2+ avail_ex on the same CT for uncast higher-ROI teammates!
        atk_cmd = next((c for c in commits_by_ct.get(ct, []) if c.get("command") == "Attack" and c.get("avail_ex")), None)
        if atk_cmd and entry["verdict"] == "OK" and not entry["has_pull"]:
            cast_uids = {int(c.get("actor_unit_id", 0)) for c in commits_by_ct.get(ct, []) if c.get("command") in ("Ex1", "Ex2")}
            for opt in atk_cmd.get("avail_ex", []):
                ouid = int(opt.get("uid", 0))
                if ouid in cast_uids or int(opt.get("cd", 0)) > 0:
                    continue
                oname = str(opt.get("name", ""))
                # Look up observed average ROI of this uncast skill in the same fight
                matched_roi = next((roi for k, roi in skill_avg_roi.items() if oname and k.endswith(":" + oname)), 0)
                if matched_roi > entry["dmg_per_ex"] * 1.8 and int(opt.get("cost", 180)) <= entry["ex_cost"] + 40:
                    entry["verdict"] = "LOW_ROI_SAME_TURN_SWAP"
                    est_gain = int((matched_roi - entry["dmg_per_ex"]) * entry["ex_cost"] * 0.6)
                    low_roi_findings.append(
                        {
                            "ct": ct,
                            "category": "LOW_ROI_SAME_TURN_SWAP",
                            "cast_skill": entry["actor_name"],
                            "ex_cost": entry["ex_cost"],
                            "cast_dmg_per_ex": entry["dmg_per_ex"],
                            "better_skill": oname,
                            "better_dmg_per_ex": matched_roi,
                            "est_damage_gain": est_gain,
                            "reason": f"CT {ct} 同回合到位队友可用 {oname} ({matched_roi:,}/EX) 未放, 优于 {entry['actor_name']} ({entry['dmg_per_ex']:,}/EX)",
                        }
                    )
                    break

    ranking = []
    for k, v in skill_agg.items():
        avg_dir = int(v["total_direct_dmg"] // max(1, v["casts"]))
        avg_marg = int(v["total_marginal_dmg"] // max(1, v["casts"]))
        per_ex = int(v["total_marginal_dmg"] // max(1, v["total_ex"]))
        ranking.append(
            {
                "skill": v["skill"],
                "casts": v["casts"],
                "total_ex": v["total_ex"],
                "avg_direct_dmg": avg_dir,
                "avg_marginal_dmg": avg_marg,
                "marginal_dmg_per_ex": per_ex,
                "has_pull": v["has_pull"],
            }
        )
    ranking.sort(key=lambda x: x["marginal_dmg_per_ex"], reverse=True)

    return {
        "overflow": overflow,
        "skill_roi_ranking": ranking,
        "cast_ledger": cast_ledger,
        "low_roi_findings": low_roi_findings,
    }
