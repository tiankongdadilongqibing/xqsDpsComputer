using System;
using System.Collections.Generic;
using TskAnalyzer.Model;

namespace TskAnalyzer.Policy;

/// <summary>
/// Battle reconciliation policy (inspired by DpsMeter CalcReconcile):
///   1) Per-segment formula accuracy against observed damage (exact <=1.2% covering 1.00-1.01 roll,
///      approx <=5%, unexplained >5%);
///   2) Team HP drop residual reconciliation to catch missed/double-hooked damage paths.
/// Pure C#, zero Unity/IL2CPP dependencies.
/// </summary>
public static class ReconcilePolicy
{
    // Exact band covers the 1.00-1.01 random roll (+ rounding tolerance)
    public const double ExactTolerance = 0.012;
    public const double ApproxTolerance = 0.05;

    public static void EvaluateSegment(DamageSegmentRecord seg)
    {
        if (seg == null) return;
        if (seg.BattleAtk <= 0 || seg.Damage <= 0)
        {
            seg.TheoreticalDamage = 0;
            seg.EstimatedRoll = 0;
            seg.RelativeError = 0;
            return;
        }

        double baseTheory = seg.BattleAtk * seg.Brackets.Product();
        if (seg.Brackets.I_DamageCutMult <= 1e-9) baseTheory = 1.0;

        seg.TheoreticalDamage = baseTheory * DamageFormulaPolicy.ExpectedRandomRoll;
        seg.EstimatedRoll = baseTheory > 1e-9 ? seg.Damage / baseTheory : 0.0;
        seg.RelativeError = seg.TheoreticalDamage > 1e-9
            ? Math.Abs(seg.Damage - seg.TheoreticalDamage) / seg.TheoreticalDamage
            : 0.0;
    }

    public static ReconcileSummary Summarize(
        IReadOnlyList<DamageSegmentRecord> segments,
        long enemyTeamInitialHp,
        long enemyTeamFinalHp,
        long enemyTotalHealed,
        long enemyBarrierAbsorbed,
        long playerTeamInitialHp,
        long playerTeamFinalHp,
        long playerTotalHealed)
    {
        var s = new ReconcileSummary();
        if (segments == null) return s;

        double errSum = 0.0;
        int errCount = 0;

        for (int i = 0; i < segments.Count; i++)
        {
            var seg = segments[i];
            s.TotalSegments++;

            if (seg.AttackerIsPlayer)
                s.TotalLoggedPlayerDamage += seg.Damage;
            else
                s.TotalLoggedEnemyDamage += seg.Damage;

            if (seg.TheoreticalDamage > 0.0)
            {
                errCount++;
                errSum += seg.RelativeError;
                if (seg.RelativeError > s.MaxRelativeError) s.MaxRelativeError = seg.RelativeError;

                if (seg.RelativeError <= ExactTolerance) s.ExactMatches++;
                else if (seg.RelativeError <= ApproxTolerance) s.ApproxMatches++;
                else s.UnexplainedSegments++;
            }
        }

        s.MeanRelativeError = errCount > 0 ? errSum / errCount : 0.0;
        s.EnemyTeamHpDrop = Math.Max(0, enemyTeamInitialHp - enemyTeamFinalHp + enemyTotalHealed);
        s.PlayerTeamHpDrop = Math.Max(0, playerTeamInitialHp - playerTeamFinalHp + playerTotalHealed);

        // Residual HP = observed enemy HP drop + barrier absorbed - logged player damage
        // Note: Overkill on final hit can make TotalLoggedPlayerDamage > EnemyTeamHpDrop, so
        // if enemyFinalHp == 0 we clamp negative residual (overkill) separately rather than flagging error.
        long effectiveAbsorbed = s.EnemyTeamHpDrop + Math.Max(0, enemyBarrierAbsorbed);
        if (enemyTeamFinalHp <= 0 && s.TotalLoggedPlayerDamage >= effectiveAbsorbed)
            s.ResidualHp = 0;
        else
            s.ResidualHp = effectiveAbsorbed - s.TotalLoggedPlayerDamage;

        return s;
    }
}
