using System;
using System.Collections.Generic;
using System.Text;
using TskAnalyzer.Model;

namespace TskAnalyzer.Output;

/// <summary>
/// Pure POCO -> JSONL line serializer implementing the 6-event protocol from
/// tsk_bepinex_architecture.md §5:
///   api_sync | battle_start | tick_snapshot | action_commit | damage_segment | battle_summary
/// Zero reflection, zero Unity dependencies -- verified in BehaviorTests.
/// </summary>
public static class JsonlSerializer
{
    public static string SerializeApiSync(string endpoint, string rawJson, string battleRef = "")
    {
        var sb = new StringBuilder(rawJson != null ? rawJson.Length + 128 : 128);
        sb.Append("{\"type\":\"api_sync\",\"schema\":").Append(JsonText.Q(BuildInfo.SchemaVersion));
        sb.Append(",\"ts\":").Append(JsonText.Q(DateTime.UtcNow.ToString("O")));
        if (!string.IsNullOrEmpty(battleRef)) sb.Append(",\"battle_ref\":").Append(JsonText.Q(battleRef));
        sb.Append(",\"endpoint\":").Append(JsonText.Q(endpoint));
        sb.Append(",\"raw_json\":").Append(JsonText.Q(rawJson));
        sb.Append('}');
        return sb.ToString();
    }

    public static string SerializeBattleStart(BattleStartInfo info)
    {
        var sb = new StringBuilder(2048);
        sb.Append("{\"type\":\"battle_start\",\"schema\":").Append(JsonText.Q(BuildInfo.SchemaVersion));
        sb.Append(",\"battle_ref\":").Append(JsonText.Q(info.BattleRef));
        sb.Append(",\"quest_name\":").Append(JsonText.Q(info.QuestName));
        sb.Append(",\"stage_name\":").Append(JsonText.Q(info.StageName));
        sb.Append(",\"battle_mode\":").Append(info.BattleMode);
        sb.Append(",\"time_limit_ct\":").Append(info.TimeLimitCt);
        sb.Append(",\"boost_setting\":").Append(info.BoostSetting);
        sb.Append(",\"battle_seed\":").Append(info.BattleSeed);
        sb.Append(",\"rocket_start\":").Append(JsonText.Q(info.RocketStart));
        sb.Append(",\"rocket_start_advance\":").Append(info.RocketStartAdvance);
        sb.Append(",\"player_team_max_hp\":").Append(info.PlayerTeamMaxHp);
        sb.Append(",\"enemy_team_max_hp\":").Append(info.EnemyTeamMaxHp);
        sb.Append(",\"player_init_ex\":").Append(info.PlayerInitEx);
        sb.Append(",\"wave_count\":").Append(info.WaveCount);
        sb.Append(",\"allies\":"); AppendUnitInitList(sb, info.Allies);
        sb.Append(",\"enemies\":"); AppendUnitInitList(sb, info.Enemies);
        sb.Append(",\"sisters\":"); AppendUnitInitList(sb, info.Sisters);
        if (info.Waves != null && info.Waves.Count > 0)
        {
            sb.Append(",\"waves\":[");
            for (int i = 0; i < info.Waves.Count; i++)
            {
                if (i > 0) sb.Append(',');
                var w = info.Waves[i];
                sb.Append("{\"wave\":").Append(w.Wave)
                  .Append(",\"is_boss\":").Append(JsonText.Bool(w.IsBoss))
                  .Append(",\"enemy_hp\":").Append(w.EnemyTeamHp)
                  .Append(",\"enemy_max_hp\":").Append(w.EnemyTeamMaxHp)
                  .Append(",\"enemy_stun\":").Append(w.EnemyStunGauge)
                  .Append(",\"enemy_keys\":[");
                for (int j = 0; j < w.EnemyUnitKeys.Count; j++)
                {
                    if (j > 0) sb.Append(',');
                    sb.Append(JsonText.Q(w.EnemyUnitKeys[j]));
                }
                sb.Append("]}");
            }
            sb.Append(']');
        }
        sb.Append('}');
        return sb.ToString();
    }

    public static string SerializeTickSnapshot(string battleRef, TickSnapshot s)
    {
        var sb = new StringBuilder(2048);
        sb.Append("{\"type\":\"tick_snapshot\",\"battle_ref\":").Append(JsonText.Q(battleRef));
        sb.Append(",\"ct\":").Append(s.Ct);
        sb.Append(",\"max_ct\":").Append(s.MaxCt);
        sb.Append(",\"wave\":").Append(s.Wave);
        sb.Append(",\"phase\":").Append(JsonText.Q(s.Phase));
        sb.Append(",\"ally_ex\":").Append(s.PlayerTeam.ExGauge);
        sb.Append(",\"enemy_ex\":").Append(s.EnemyTeam.ExGauge);
        sb.Append(",\"rush\":").Append(s.PlayerTeam.RushCount);
        sb.Append(",\"enemy_rush\":").Append(s.EnemyTeam.RushCount);
        sb.Append(",\"over_rush_cap\":").Append(s.OverRushCap);
        sb.Append(",\"player_team\":"); AppendTeam(sb, s.PlayerTeam);
        sb.Append(",\"enemy_team\":"); AppendTeam(sb, s.EnemyTeam);
        sb.Append(",\"units\":[");
        for (int i = 0; i < s.Units.Count; i++)
        {
            if (i > 0) sb.Append(',');
            AppendUnitSnap(sb, s.Units[i]);
        }
        sb.Append("],\"sisters\":[");
        for (int i = 0; i < s.Sisters.Count; i++)
        {
            if (i > 0) sb.Append(',');
            var sis = s.Sisters[i];
            sb.Append("{\"slot\":").Append(sis.SlotIndex)
              .Append(",\"unit_id\":").Append(sis.UnitId)
              .Append(",\"name\":").Append(JsonText.Q(sis.Name))
              .Append(",\"gauge_now\":").Append(sis.GaugeNow)
              .Append(",\"gauge_max\":").Append(sis.GaugeMax)
              .Append(",\"uses\":").Append(sis.UsesCount).Append('}');
        }
        sb.Append("]}");
        return sb.ToString();
    }

    public static string SerializeExDelta(string battleRef, ExDeltaRecord e)
    {
        var sb = new StringBuilder(192);
        sb.Append("{\"type\":\"ex_delta\",\"battle_ref\":").Append(JsonText.Q(battleRef));
        sb.Append(",\"seq\":").Append(e.Seq);
        sb.Append(",\"ct\":").Append(e.Ct);
        sb.Append(",\"wave\":").Append(e.Wave);
        sb.Append(",\"is_player\":").Append(JsonText.Bool(e.IsPlayer));
        sb.Append(",\"before\":").Append(e.Before);
        sb.Append(",\"delta\":").Append(e.Delta);
        sb.Append(",\"after\":").Append(e.After);
        sb.Append(",\"max_ex\":").Append(e.MaxGauge);
        sb.Append(",\"overflow\":").Append(e.Overflow);
        if (e.IsDrain) sb.Append(",\"drain\":true");
        sb.Append('}');
        return sb.ToString();
    }

    public static string SerializeActionCommit(string battleRef, ActionCommitRecord a)
    {
        var sb = new StringBuilder(512);
        sb.Append("{\"type\":\"action_commit\",\"battle_ref\":").Append(JsonText.Q(battleRef));
        sb.Append(",\"seq\":").Append(a.Seq);
        sb.Append(",\"ct\":").Append(a.Ct);
        sb.Append(",\"wave\":").Append(a.Wave);
        if (!a.IsPlayer) sb.Append(",\"is_player\":false");
        sb.Append(",\"command\":").Append(JsonText.Q(a.CommandKind));
        sb.Append(",\"leader_slot\":").Append(a.LeaderSlot);
        sb.Append(",\"target_slot\":").Append(a.TargetSlot);
        sb.Append(",\"ex_index\":").Append(a.ExSkillIndex);
        if (a.SkillId != 0) sb.Append(",\"skill_id\":").Append(a.SkillId);
        if (a.ActualExCost > 0) sb.Append(",\"actual_ex_cost\":").Append(a.ActualExCost);
        if (a.IsSpecificForm) sb.Append(",\"is_specific\":true");
        sb.Append(",\"actor_unit_id\":").Append(a.ActorUnitId);
        sb.Append(",\"actor_name\":").Append(JsonText.Q(a.ActorName));
        sb.Append(",\"actors\":"); AppendIntList(sb, a.ActorSlots);
        sb.Append(",\"sampled_base_ct\":"); AppendIntList(sb, a.SampledBaseCt);
        sb.Append(",\"return_ct\":"); AppendIntList(sb, a.ReturnCt);
        if (a.AvailableExOptions != null && a.AvailableExOptions.Count > 0)
        {
            sb.Append(",\"avail_ex\":[");
            for (int i = 0; i < a.AvailableExOptions.Count; i++)
            {
                if (i > 0) sb.Append(',');
                var o = a.AvailableExOptions[i];
                sb.Append("{\"slot\":").Append(o.SlotIndex)
                  .Append(",\"uid\":").Append(o.UnitId)
                  .Append(",\"ex\":").Append(o.ExIndex)
                  .Append(",\"sid\":").Append(o.SkillId)
                  .Append(",\"name\":").Append(JsonText.Q(o.SkillName))
                  .Append(",\"cost\":").Append(o.ActualCost)
                  .Append(",\"cd\":").Append(o.CoolTime);
                if (o.IsSpecific) sb.Append(",\"spec\":true");
                sb.Append('}');
            }
            sb.Append(']');
        }
        sb.Append(",\"player_ex_before\":").Append(a.PlayerExBefore);
        sb.Append(",\"rush_before\":").Append(a.RushBefore);
        sb.Append('}');
        return sb.ToString();
    }

    public static string SerializeDamageSegment(string battleRef, DamageSegmentRecord d)
    {
        var sb = new StringBuilder(512);
        sb.Append("{\"type\":\"damage_segment\",\"battle_ref\":").Append(JsonText.Q(battleRef));
        sb.Append(",\"seq\":").Append(d.Seq);
        sb.Append(",\"ct\":").Append(d.Ct);
        sb.Append(",\"wave\":").Append(d.Wave);
        sb.Append(",\"hit_kind\":").Append(JsonText.Q(d.HitKind));
        sb.Append(",\"attacker_is_player\":").Append(JsonText.Bool(d.AttackerIsPlayer));
        sb.Append(",\"attacker_slot\":").Append(d.AttackerSlot);
        sb.Append(",\"attacker_unit_id\":").Append(d.AttackerUnitId);
        sb.Append(",\"attacker\":").Append(JsonText.Q(d.AttackerName));
        sb.Append(",\"target_slot\":").Append(d.TargetSlot);
        sb.Append(",\"target_unit_id\":").Append(d.TargetUnitId);
        sb.Append(",\"target\":").Append(JsonText.Q(d.TargetName));
        sb.Append(",\"damage\":").Append(d.Damage);
        sb.Append(",\"raw_rate\":").Append(d.RawRate);
        sb.Append(",\"is_crit\":").Append(JsonText.Bool(d.IsCritical));
        sb.Append(",\"compatibility\":").Append(d.Compatibility);
        sb.Append(",\"battle_atk\":").Append(d.BattleAtk);
        sb.Append(",\"rush\":").Append(d.RushCount);
        sb.Append(",\"over_rush_cap\":").Append(d.OverRushCap);
        sb.Append(",\"target_stunned\":").Append(JsonText.Bool(d.TargetStunned));
        sb.Append(",\"target_hp_before\":").Append(d.TargetTeamHpBefore);
        sb.Append(",\"target_hp_after\":").Append(d.TargetTeamHpAfter);
        sb.Append(",\"theory\":").Append(JsonText.Num(d.TheoreticalDamage));
        sb.Append(",\"roll\":").Append(JsonText.Num(d.EstimatedRoll));
        sb.Append(",\"rel_err\":").Append(JsonText.Num(d.RelativeError));
        sb.Append(",\"brackets\":{\"A\":").Append(JsonText.Num(d.Brackets.A_SkillRate))
          .Append(",\"B\":").Append(JsonText.Num(d.Brackets.B_CritMult))
          .Append(",\"C\":").Append(JsonText.Num(d.Brackets.C_AttrMult))
          .Append(",\"D\":").Append(JsonText.Num(d.Brackets.D_StunMult))
          .Append(",\"E\":").Append(JsonText.Num(d.Brackets.E_DmgTakenMult))
          .Append(",\"F\":").Append(JsonText.Num(d.Brackets.F_NamedDebuffMult))
          .Append(",\"G\":").Append(JsonText.Num(d.Brackets.G_RushMult))
          .Append(",\"H\":").Append(JsonText.Num(d.Brackets.H_BoostMult))
          .Append(",\"I\":").Append(JsonText.Num(d.Brackets.I_DamageCutMult))
          .Append("}}");
        return sb.ToString();
    }

    public static string SerializeBattleSummary(BattleSummaryInfo s)
    {
        var sb = new StringBuilder(768);
        sb.Append("{\"type\":\"battle_summary\",\"schema\":").Append(JsonText.Q(BuildInfo.SchemaVersion));
        sb.Append(",\"battle_ref\":").Append(JsonText.Q(s.BattleRef));
        sb.Append(",\"result\":").Append(JsonText.Q(s.Result));
        sb.Append(",\"end_ct\":").Append(s.EndCt);
        sb.Append(",\"max_ct\":").Append(s.MaxCt);
        sb.Append(",\"remaining_ct\":").Append(s.RemainingCt);
        sb.Append(",\"wave\":").Append(s.Wave);
        sb.Append(",\"max_rush\":").Append(s.MaxRush);
        sb.Append(",\"max_turn_damage\":").Append(s.MaxTurnDamage);
        sb.Append(",\"max_damage\":").Append(s.MaxSingleHitDamage);
        sb.Append(",\"overkill\":").Append(s.OverkillDamage);
        sb.Append(",\"total_player_damage\":").Append(s.TotalPlayerDamage);
        sb.Append(",\"total_enemy_damage\":").Append(s.TotalEnemyDamage);
        sb.Append(",\"tw_max_dmg_score\":").Append(JsonText.Num(s.TotalWarMaxDamageScore));
        sb.Append(",\"tw_overkill_score\":").Append(JsonText.Num(s.TotalWarOverkillScore));
        sb.Append(",\"actions\":").Append(s.ActionCount);
        sb.Append(",\"unisons\":").Append(s.UnisonCount);
        sb.Append(",\"rumble_wins\":").Append(s.RumbleWinCount);
        sb.Append(",\"charges\":").Append(s.ChargeCount);
        sb.Append(",\"sister_skills\":").Append(s.SisterSkillCount);
        if (s.TotalExGained > 0 || s.TotalExSpent > 0 || s.TotalExOverflow > 0)
        {
            sb.Append(",\"ex_gained\":").Append(s.TotalExGained)
              .Append(",\"ex_spent\":").Append(s.TotalExSpent)
              .Append(",\"ex_overflow\":").Append(s.TotalExOverflow)
              .Append(",\"ex_overflow_events\":").Append(s.ExOverflowCount);
        }
        sb.Append(",\"reconcile\":{\"segments\":").Append(s.Reconcile.TotalSegments)
          .Append(",\"exact\":").Append(s.Reconcile.ExactMatches)
          .Append(",\"approx\":").Append(s.Reconcile.ApproxMatches)
          .Append(",\"unexplained\":").Append(s.Reconcile.UnexplainedSegments)
          .Append(",\"max_rel_err\":").Append(JsonText.Num(s.Reconcile.MaxRelativeError))
          .Append(",\"mean_rel_err\":").Append(JsonText.Num(s.Reconcile.MeanRelativeError))
          .Append(",\"enemy_hp_drop\":").Append(s.Reconcile.EnemyTeamHpDrop)
          .Append(",\"residual_hp\":").Append(s.Reconcile.ResidualHp)
          .Append("},\"degraded_hooks\":[");
        for (int i = 0; i < s.DegradedHooks.Count; i++)
        {
            if (i > 0) sb.Append(',');
            sb.Append(JsonText.Q(s.DegradedHooks[i]));
        }
        sb.Append("]}");
        return sb.ToString();
    }

    private static void AppendTeam(StringBuilder sb, TeamSnapshot t)
    {
        sb.Append("{\"hp\":").Append(t.Hp)
          .Append(",\"max_hp\":").Append(t.MaxHp)
          .Append(",\"ex\":").Append(t.ExGauge)
          .Append(",\"max_ex\":").Append(t.MaxExGauge)
          .Append(",\"stun\":").Append(t.StunGauge)
          .Append(",\"max_stun\":").Append(t.MaxStunGauge)
          .Append(",\"rush\":").Append(t.RushCount)
          .Append(",\"barrier_hp\":").Append(t.BarrierHp)
          .Append(",\"barrier_type\":").Append(t.BarrierType)
          .Append(",\"barrier_val\":").Append(t.BarrierValue)
          .Append(",\"barrier_rem_ct\":").Append(t.BarrierRemCt)
          .Append(",\"overheal\":").Append(t.OverHealValue)
          .Append(",\"weak_val\":").Append(t.WeakGaugeValue)
          .Append(",\"weak_warn\":").Append(JsonText.Bool(t.WeakIsWarning))
          .Append(",\"weak_break\":").Append(JsonText.Bool(t.WeakIsBreak))
          .Append('}');
    }

    private static void AppendUnitSnap(StringBuilder sb, UnitSnapshot u)
    {
        sb.Append("{\"slot\":").Append(u.SlotIndex)
          .Append(",\"lane\":").Append(u.LaneId)
          .Append(",\"is_player\":").Append(JsonText.Bool(u.IsPlayer))
          .Append(",\"unit_id\":").Append(u.UnitId)
          .Append(",\"name\":").Append(JsonText.Q(u.Name))
          .Append(",\"attr\":").Append(u.AttrType)
          .Append(",\"role\":").Append(u.Role)
          .Append(",\"hp\":").Append(u.Hp)
          .Append(",\"max_hp\":").Append(u.MaxHp)
          .Append(",\"base_atk\":").Append(u.BaseAtk)
          .Append(",\"battle_atk\":").Append(u.BattleAtk)
          .Append(",\"crit\":").Append(u.Critical)
          .Append(",\"weight\":").Append(u.Weight)
          .Append(",\"base_ex_rate\":").Append(u.BaseExRate)
          .Append(",\"ct_pos\":").Append(u.CtPos)
          .Append(",\"prev_ct_pos\":").Append(u.PrevCtPos)
          .Append(",\"raw_ct\":").Append(u.RawCtField)
          .Append(",\"min_wt\":").Append(u.MinWt)
          .Append(",\"max_wt\":").Append(u.MaxWt)
          .Append(",\"charge_wt\":").Append(u.ChargeWt)
          .Append(",\"dead\":").Append(JsonText.Bool(u.IsDead))
          .Append(",\"arrive\":").Append(JsonText.Bool(u.IsArrive))
          .Append(",\"charged\":").Append(JsonText.Bool(u.IsCharge))
          .Append(",\"super_charged\":").Append(JsonText.Bool(u.IsSuperCharge))
          .Append(",\"stun\":").Append(JsonText.Bool(u.IsStun))
          .Append(",\"stun_ct\":").Append(u.StunWt)
          .Append(",\"stun_decay\":").Append(u.StunCount)
          .Append(",\"unison\":").Append(JsonText.Bool(u.IsUnison))
          .Append(",\"rumble\":").Append(JsonText.Bool(u.IsRumble))
          .Append(",\"boss\":").Append(JsonText.Bool(u.IsBoss))
          .Append(",\"cd1\":").Append(u.SkillCoolTime1)
          .Append(",\"cd2\":").Append(u.SkillCoolTime2);
        if (u.IsAwakening) sb.Append(",\"awake\":true");
        if (u.SpecGaugeMax > 0) sb.Append(",\"spec_g\":").Append(u.SpecGaugeNow).Append(",\"spec_max\":").Append(u.SpecGaugeMax);
        if (u.ExplosionLv > 0) sb.Append(",\"exp_lv\":").Append(u.ExplosionLv);
        sb.Append(",\"buffs\":[");
        for (int i = 0; i < u.Buffs.Count; i++)
        {
            if (i > 0) sb.Append(',');
            var b = u.Buffs[i];
            sb.Append("{\"id\":").Append(b.EffectId)
              .Append(",\"type\":").Append(b.SkillType)
              .Append(",\"name\":").Append(JsonText.Q(b.TypeName))
              .Append(",\"cat\":").Append(JsonText.Q(b.Category))
              .Append(",\"val\":").Append(b.Value1)
              .Append(",\"val2\":").Append(b.Value2);
            if (b.Value3 != 0) sb.Append(",\"val3\":").Append(b.Value3);
            if (b.EffectiveValue > 0 && b.EffectiveValue != b.Value1) sb.Append(",\"eff_val\":").Append(b.EffectiveValue);
            sb.Append(",\"rem_ct\":").Append(b.RemainingCt)
              .Append(",\"max_ct\":").Append(b.MaxCt)
              .Append(",\"src\":").Append(b.SourceUnitId)
              .Append('}');
        }
        sb.Append("]}");
    }

    private static void AppendUnitInitList(StringBuilder sb, List<UnitInitialInfo> list)
    {
        sb.Append('[');
        if (list != null)
        {
            for (int i = 0; i < list.Count; i++)
            {
                if (i > 0) sb.Append(',');
                var u = list[i];
                sb.Append("{\"slot\":").Append(u.SlotIndex)
                  .Append(",\"is_player\":").Append(JsonText.Bool(u.IsPlayer));
                if (!string.IsNullOrEmpty(u.UnitKey)) sb.Append(",\"unit_key\":").Append(JsonText.Q(u.UnitKey));
                sb.Append(",\"unit_id\":").Append(u.UnitId)
                  .Append(",\"name\":").Append(JsonText.Q(u.Name))
                  .Append(",\"attr\":").Append(u.AttrType);
                if (u.Camp != 0) sb.Append(",\"camp\":").Append(u.Camp);
                sb.Append(",\"role\":").Append(u.Role)
                  .Append(",\"atk_kind\":").Append(u.AttackKind)
                  .Append(",\"hp\":").Append(u.Hp)
                  .Append(",\"atk\":").Append(u.Attack)
                  .Append(",\"crit\":").Append(u.Critical)
                  .Append(",\"min_wt\":").Append(u.MinWt)
                  .Append(",\"max_wt\":").Append(u.MaxWt)
                  .Append(",\"init_min_wt\":").Append(u.InitMinWt)
                  .Append(",\"init_max_wt\":").Append(u.InitMaxWt)
                  .Append(",\"charge_wt\":").Append(u.ChargeWt)
                  .Append(",\"weight\":").Append(u.Weight)
                  .Append(",\"init_ex\":").Append(u.InitExGauge)
                  .Append(",\"ex_rate\":").Append(u.ExGaugeRate);
                if (u.InitSisterGauge != 0) sb.Append(",\"init_sister_gauge\":").Append(u.InitSisterGauge);
                sb.Append(",\"down_rec\":").Append(u.DownRecoveryTime)
                  .Append(",\"skills\":[");
                for (int j = 0; j < u.Skills.Count; j++)
                {
                    if (j > 0) sb.Append(',');
                    var sk = u.Skills[j];
                    sb.Append("{\"id\":").Append(sk.SkillId);
                    if (sk.SpecialSkillId != 0) sb.Append(",\"spec_id\":").Append(sk.SpecialSkillId);
                    if (sk.SkillDataType != 0) sb.Append(",\"sk_type\":").Append(sk.SkillDataType);
                    sb.Append(",\"name\":").Append(JsonText.Q(sk.Name))
                      .Append(",\"cost_ex\":").Append(sk.CostEx)
                      .Append(",\"cd\":").Append(sk.CoolTime)
                      .Append(",\"lv\":").Append(sk.Lv)
                      .Append(",\"effects\":[");
                    for (int k = 0; k < sk.Effects.Count; k++)
                    {
                        if (k > 0) sb.Append(',');
                        var ef = sk.Effects[k];
                        sb.Append("{\"type\":").Append(ef.EffectType)
                          .Append(",\"v1\":").Append(ef.Value1)
                          .Append(",\"v2\":").Append(ef.Value2)
                          .Append(",\"v3\":").Append(ef.Value3);
                        if (ef.Value4 != 0) sb.Append(",\"v4\":").Append(ef.Value4);
                        if (ef.Value5 != 0) sb.Append(",\"v5\":").Append(ef.Value5);
                        sb.Append(",\"time\":").Append(ef.Time)
                          .Append(",\"time_type\":").Append(ef.TimeType)
                          .Append(",\"target\":").Append(ef.TargetType)
                          .Append(",\"target_val\":").Append(ef.TargetValue);
                        if (ef.TargetValue2 != 0) sb.Append(",\"target_val2\":").Append(ef.TargetValue2);
                        if (ef.TargetValue3 != 0) sb.Append(",\"target_val3\":").Append(ef.TargetValue3);
                        if (ef.ApplyType != 0) sb.Append(",\"apply_type\":").Append(ef.ApplyType);
                        if (ef.ApplyRate != 0) sb.Append(",\"apply_rate\":").Append(ef.ApplyRate);
                        if (ef.ApplyValue1 != 0) sb.Append(",\"apply_v1\":").Append(ef.ApplyValue1);
                        if (ef.ApplyValue2 != 0) sb.Append(",\"apply_v2\":").Append(ef.ApplyValue2);
                        if (ef.ApplyValue3 != 0) sb.Append(",\"apply_v3\":").Append(ef.ApplyValue3);
                        sb.Append('}');
                    }
                    sb.Append("]}");
                }
                sb.Append("]}");
            }
        }
        sb.Append(']');
    }

    private static void AppendIntList(StringBuilder sb, List<int> list)
    {
        sb.Append('[');
        if (list != null)
        {
            for (int i = 0; i < list.Count; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append(list[i]);
            }
        }
        sb.Append(']');
    }
}
