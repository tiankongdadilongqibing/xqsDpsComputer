using System;
using System.Collections.Generic;

namespace TskAnalyzer.Policy;

/// <summary>
/// Pure discrete CT timeline, Rocket Start, Charge, Knockback and Stun decay rules
/// from tsk_game_mechanics_reference.md (verified as of 2026-11).
/// Zero Unity/IL2CPP dependencies -- compiled directly by BehaviorTests.
/// </summary>
public static class CtTimelinePolicy
{
    public const int VisibleTrackMaxCt = 22;
    public const int HardTrackMaxCt = 30;
    public const int ReturnCtFloor = 5;
    public const int PullForwardMinCt = 1;
    public const int UnisonChargeMinCt = 1;
    public const int RumbleWinnerRetreatCt = 3;

    public const int RocketPerfectAdvance = 10;
    public const int RocketGoodAdvance = 6;
    public const int RocketOkAdvance = 3;

    public const int DefaultAllyWeight = 30;
    public const int DefRoleWeight = 80; // Updated 2024/06/05
    public const int NormalAttackBaseKb = 5;

    /// <summary>Clamp a timeline CT coordinate to [0, 30].</summary>
    public static int ClampTrackCt(int ct)
    {
        if (ct < 0) return 0;
        if (ct > HardTrackMaxCt) return HardTrackMaxCt;
        return ct;
    }

    /// <summary>Rocket Start QTE advance in CT (TSKBattleQTE+Timing: 3=PERFECT, 2=GOOD, 1=OK, 0=NG).</summary>
    public static int RocketStartAdvance(int qteTimingEnum)
    {
        return qteTimingEnum switch
        {
            3 => RocketPerfectAdvance,
            2 => RocketGoodAdvance,
            1 => RocketOkAdvance,
            _ => RocketOkAdvance,
        };
    }

    public static string RocketStartLabel(int qteTimingEnum)
    {
        return qteTimingEnum switch
        {
            3 => "PERFECT",
            2 => "GOOD",
            1 => "OK",
            0 => "NG",
            _ => "UNKNOWN",
        };
    }

    /// <summary>
    /// Post-action ReturnCT:
    ///   ReturnCT = max(5, floor(baseCT * (100 - sum(CT_Reduction%)) / 100))
    /// </summary>
    public static int ComputeReturnCt(int baseCt, double ctReductionPercentSum)
    {
        double factor = (100.0 - ctReductionPercentSum) / 100.0;
        if (factor < 0.0) factor = 0.0;
        int raw = (int)Math.Floor(baseCt * factor + 1e-9);
        int clamped = Math.Max(ReturnCtFloor, raw);
        return ClampTrackCt(clamped);
    }

    /// <summary>
    /// Infer the pre-reduction sampled baseCT in [minWt, maxWt] from the observed post-reduction
    /// landing CT (GetNoteCount) and active CT reduction %. Used by DeployNote because TSKBattleNote.CT
    /// holds the global turn count rather than the rolled baseCT.
    /// </summary>
    public static int InferSampledBaseCt(int finalReturnCt, double ctReductionPercentSum, int minWt, int maxWt)
    {
        int lo = minWt > 0 ? minWt : finalReturnCt;
        int hi = maxWt >= lo ? maxWt : lo;
        if (Math.Abs(ctReductionPercentSum) < 1e-6)
        {
            if (finalReturnCt >= lo && finalReturnCt <= hi) return finalReturnCt;
            return Math.Max(1, finalReturnCt);
        }

        for (int cand = lo; cand <= hi; cand++)
        {
            if (ComputeReturnCt(cand, ctReductionPercentSum) == finalReturnCt)
                return cand;
        }

        double factor = (100.0 - ctReductionPercentSum) / 100.0;
        if (factor > 0.05)
        {
            int approx = (int)Math.Round(finalReturnCt / factor);
            if (approx < lo) return lo;
            if (approx > hi) return hi;
            return approx;
        }
        return lo;
    }

    /// <summary>
    /// Note forward pull (ノーツ前方移動):
    /// Cannot pull directly to 0 CT (minimum 1 CT); stunned units cannot be pulled.
    /// </summary>
    public static int ApplyPullForward(int currentCt, int pullAmount, bool isStunned)
    {
        if (isStunned || pullAmount <= 0) return ClampTrackCt(currentCt);
        if (currentCt <= 0) return 0;
        int target = currentCt - pullAmount;
        if (target < PullForwardMinCt) target = PullForwardMinCt;
        return ClampTrackCt(target);
    }

    /// <summary>
    /// Forced move backward (強制移動): ignores weight and attribute, clamped at 30 CT.
    /// </summary>
    public static int ApplyForcedPushBack(int currentCt, int pushAmount)
    {
        if (pushAmount <= 0) return ClampTrackCt(currentCt);
        return ClampTrackCt(currentCt + pushAmount);
    }

    /// <summary>
    /// Standard role base Charge CT: SPD=12, SUP=10, ATK=9, HEAL=8, DEF=7.
    /// </summary>
    public static int DefaultChargeCtForRole(string roleCode)
    {
        return (roleCode ?? "").ToUpperInvariant() switch
        {
            "SPD" => 12,
            "SUP" => 10,
            "ATK" => 9,
            "HEAL" => 8,
            "DEF" => 7,
            _ => 9,
        };
    }

    /// <summary>
    /// Charge retreat CT for solo or Unison Charge.
    /// Unison Charge: floor(avg(participantChargeCts)) with reduction, min 1 CT.
    /// Solo Charge: with reduction, min 0 CT.
    /// </summary>
    public static int ComputeChargeRetreatCt(IReadOnlyList<int> participantChargeCts, double chargeCtReductionPct)
    {
        if (participantChargeCts == null || participantChargeCts.Count == 0) return 0;
        int sum = 0;
        for (int i = 0; i < participantChargeCts.Count; i++) sum += participantChargeCts[i];
        int baseVal = sum / participantChargeCts.Count; // integer floor division for positive ints
        double factor = Math.Max(0.0, (100.0 - chargeCtReductionPct) / 100.0);
        int reduced = (int)Math.Floor(baseVal * factor + 1e-9);
        int minFloor = participantChargeCts.Count >= 2 ? UnisonChargeMinCt : 0;
        return ClampTrackCt(Math.Max(minFloor, reduced));
    }

    /// <summary>
    /// Single / Skill Knockback (floor since 2023/08/07):
    ///   KB = floor((BaseKB + ElementMod) * 30 / (TargetBaseWeight * (1 + WeightMod% / 100)))
    ///   ElementMod: Advantage +2, Disadvantage -2, Neutral 0.
    ///   If target is Charging: 2x knockback.
    /// </summary>
    public static int ComputeKnockback(
        int baseKb,
        int compatibility, // 0=None, 1=Advantage(Weak), 2=Disadvantage(Resist)
        int targetBaseWeight,
        double weightModPercentSum,
        bool targetIsCharging = false)
    {
        int elemMod = compatibility == 1 ? 2 : (compatibility == 2 ? -2 : 0);
        double effWeight = targetBaseWeight * (1.0 + weightModPercentSum / 100.0);
        if (effWeight <= 0.001) effWeight = 1.0;
        int raw = (int)Math.Floor(((baseKb + elemMod) * 30.0) / effWeight + 1e-9);
        if (raw < 0) raw = 0;
        return targetIsCharging ? raw * 2 : raw;
    }

    /// <summary>
    /// Unison AoE Knockback:
    ///   KB_Unison = ceil(floor((UnisonCount + ElementMod) * 30 / EffWeight) * EnemyCountMod)
    ///   EnemyCountMod: 5->0.2, 4->0.3, 3->0.5, 2->0.7, 1->1.0
    /// </summary>
    public static int ComputeUnisonKnockback(
        int unisonCount,
        int compatibility,
        int targetBaseWeight,
        double weightModPercentSum,
        int aliveEnemyCount)
    {
        int single = ComputeKnockback(unisonCount, compatibility, targetBaseWeight, weightModPercentSum, false);
        double countMod = aliveEnemyCount switch
        {
            >= 5 => 0.2,
            4 => 0.3,
            3 => 0.5,
            2 => 0.7,
            _ => 1.0,
        };
        return (int)Math.Ceiling(single * countMod - 1e-9);
    }

    /// <summary>
    /// Stun duration decay table (floors at 3rd stun):
    ///   Normal mob: 25 -> 20 -> 15 CT
    ///   Boss:       20 -> 16 -> 12 CT
    /// stunOccurrenceIndex is 0-based (0 = first stun, 1 = second, >=2 = third+).
    /// </summary>
    public static int ComputeStunDurationCt(bool isBoss, int stunOccurrenceIndex)
    {
        int idx = stunOccurrenceIndex < 0 ? 0 : (stunOccurrenceIndex > 2 ? 2 : stunOccurrenceIndex);
        if (isBoss)
        {
            return idx switch { 0 => 20, 1 => 16, _ => 12 };
        }
        return idx switch { 0 => 25, 1 => 20, _ => 15 };
    }
}
