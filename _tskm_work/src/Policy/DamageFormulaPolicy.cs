using System;
using System.Collections.Generic;
using TskAnalyzer.Model;

namespace TskAnalyzer.Policy;

/// <summary>
/// Pure 4-stage ATK, A-I 9-bracket damage equation, Rush/OverRush, Unison/Rumble,
/// EX gauge economy, and Total War (総力戦) scoring rules.
/// Matches tsk_game_mechanics_reference.md (verified as of 2026-11).
/// </summary>
public static class DamageFormulaPolicy
{
    public const int StandardRushCap = 101;
    public const int OverRushCap = 300;
    public const int ExGaugeCap = 400;
    public const int ExRateBuffCap = 300;
    public const double MinRandomRoll = 1.00;
    public const double MaxRandomRoll = 1.01;
    public const double ExpectedRandomRoll = 1.005;

    /// <summary>
    /// Stage 2: Pre-sortie ATK (A4) with exact per-term ceil rounding.
    /// Weapon matching attack type receives ceil(weaponAtk * 1.5).
    /// </summary>
    public static int ComputePreSortieAtk(
        int rawBaseAtkA1,
        double lovePercent,
        double abilityAtkPercent,
        double enchantAndSuperPercent,
        double sisterBaseAtkPercent,
        int weaponAtk,
        bool weaponMatchesAttackKind,
        int otherEquipAtk)
    {
        int equipWeapon = weaponMatchesAttackKind
            ? (int)Math.Ceiling(weaponAtk * 1.5 - 1e-9)
            : weaponAtk;

        return rawBaseAtkA1
            + (int)Math.Ceiling(rawBaseAtkA1 * (lovePercent / 100.0) - 1e-9)
            + (int)Math.Ceiling(rawBaseAtkA1 * (abilityAtkPercent / 100.0) - 1e-9)
            + (int)Math.Ceiling(rawBaseAtkA1 * (enchantAndSuperPercent / 100.0) - 1e-9)
            + (int)Math.Ceiling(rawBaseAtkA1 * (sisterBaseAtkPercent / 100.0) - 1e-9)
            + equipWeapon
            + otherEquipAtk;
    }

    /// <summary>
    /// Stage 4: Live BattleATK (A5), ceil rounding since 2023/08/07, flat ATK added after %.
    /// </summary>
    public static int ComputeBattleAtk(
        double stageBaseAtk,
        double atkPercentBuffSum,
        bool isCharging,
        int flatAtkBonus)
    {
        double totalPct = atkPercentBuffSum + (isCharging ? 50.0 : 0.0);
        double scaled = stageBaseAtk * (1.0 + totalPct / 100.0);
        int ceiled = (int)Math.Ceiling(scaled - 1e-9);
        return Math.Max(1, ceiled + flatAtkBonus);
    }

    /// <summary>
    /// Bracket G: Rush multiplier.
    /// Rush &lt;= 1 -> 1.00x.
    /// For each hit i from 2..min(rush, 101): adds floor(i / 10) + 1 percent.
    ///   At Rush 101: +570% -> 6.70x.
    /// With OverRush (cap = 300, Light Liebel 2026/04/26):
    ///   Continues scaling smoothly up to +704% -> 8.04x at Rush 300.
    /// </summary>
    public static double ComputeRushMultiplier(int rushCount, int rushCap = StandardRushCap, double extraRushRatePercent = 0.0)
    {
        if (rushCount <= 1) return 1.0;
        int cap = rushCap < StandardRushCap ? StandardRushCap : rushCap;
        int r = Math.Min(rushCount, cap);

        double pct = 0.0;
        int stdLimit = Math.Min(r, StandardRushCap);
        for (int i = 2; i <= stdLimit; i++)
        {
            pct += (i / 10) + 1;
        }
        if (r > StandardRushCap && cap > StandardRushCap)
        {
            // Standard 101 -> 570%, OverRush 300 -> 704% (+134% over 199 steps)
            double overSteps = r - StandardRushCap;
            double maxOverSteps = OverRushCap - StandardRushCap; // 199
            pct += 134.0 * (overSteps / maxOverSteps);
        }
        pct += extraRushRatePercent;
        return 1.0 + pct / 100.0;
    }

    /// <summary>
    /// Build full A-I bracket multipliers.
    /// </summary>
    public static DamageBrackets BuildBrackets(
        double skillBasePercent,
        double accessoryExBonusPercent,
        bool isCritical,
        double critDamageBuffPercent,
        int compatibility, // 0=Neutral, 1=Advantage(Weak), 2=Disadvantage(Resist)
        double advantageDamageBuffPercent,
        bool targetIsStunned,
        double stunDamageBuffPercent,
        double dmgTakenUpPercent,
        double dmgTakenDownPercent,
        double namedDebuffPercentSum,
        int rushCount,
        int rushCap,
        double extraRushPercent,
        double eventBoostPercent,
        double damageCutPercent,
        bool ignoreDamageCut = false)
    {
        var b = new DamageBrackets();
        // A: EX Skill rate (Normal = 100%, accessory EX% additive)
        b.A_SkillRate = (skillBasePercent + accessoryExBonusPercent) / 100.0;
        // B: Critical (1.5 + critDmgBuff%)
        b.B_CritMult = isCritical ? (1.5 + critDamageBuffPercent / 100.0) : 1.0;
        // C: Attribute compatibility
        b.C_AttrMult = compatibility switch
        {
            1 => 1.5 + advantageDamageBuffPercent / 100.0,
            2 => 0.5,
            _ => 1.0,
        };
        // D: Stun multiplier (2.0 + stunDmgBuff%)
        b.D_StunMult = targetIsStunned ? (2.0 + stunDamageBuffPercent / 100.0) : 1.0;
        // E: Damage taken up/down
        b.E_DmgTakenMult = Math.Max(0.0, 1.0 + (dmgTakenUpPercent - dmgTakenDownPercent) / 100.0);
        // F: Independent named debuffs (Target +50%, Stigmata/ExtremelyCold/Electrification/etc. +20%, Collapse +10/20/30%)
        b.F_NamedDebuffMult = 1.0 + namedDebuffPercentSum / 100.0;
        // G: RUSH multiplier
        b.G_RushMult = ComputeRushMultiplier(rushCount, rushCap, extraRushPercent);
        // H: Event BOOST
        b.H_BoostMult = 1.0 + eventBoostPercent / 100.0;
        // I: Damage Cut (cannot be offset by E; Rumble ignores Cut)
        b.I_DamageCutMult = ignoreDamageCut ? 1.0 : Math.Max(0.0, 1.0 - damageCutPercent / 100.0);
        return b;
    }

    /// <summary>
    /// Compute expected damage from BattleATK and A-I brackets.
    /// 100% Damage Cut forces 1 damage.
    /// </summary>
    public static long ComputeDamage(double battleAtk, DamageBrackets brackets, double roll = ExpectedRandomRoll)
    {
        if (brackets.I_DamageCutMult <= 1e-9) return 1;
        double raw = battleAtk * brackets.Product() * roll;
        long val = (long)Math.Floor(raw + 1e-9);
        return val < 1 ? 1 : val;
    }

    /// <summary>Unison Attack party size multiplier (2->1.1, 3->1.2, 4->1.3, 5->1.5).</summary>
    public static double UnisonPartySizeMultiplier(int unisonCount)
    {
        return unisonCount switch
        {
            2 => 1.1,
            3 => 1.2,
            4 => 1.3,
            >= 5 => 1.5,
            _ => 1.0,
        };
    }

    /// <summary>
    /// Unison Attack per-target effective ATK:
    ///   (sum(participantBattleAtks) * UnisonPartySizeMultiplier(count)) / max(1, aliveEnemyCount).
    /// </summary>
    public static int ComputeUnisonEffectiveAtk(IReadOnlyList<int> participantBattleAtks, int aliveEnemyCount)
    {
        if (participantBattleAtks == null || participantBattleAtks.Count == 0) return 1;
        long sumAtk = 0;
        for (int i = 0; i < participantBattleAtks.Count; i++)
        {
            if (participantBattleAtks[i] > 0) sumAtk += participantBattleAtks[i];
        }
        int divisor = aliveEnemyCount > 0 ? aliveEnemyCount : 1;
        double mod = UnisonPartySizeMultiplier(participantBattleAtks.Count);
        int eff = (int)Math.Round((sumAtk * mod) / divisor);
        return eff < 1 ? 1 : eff;
    }

    /// <summary>Rumble Attack party size multiplier (1->2.0, 2->2.2, 3->2.4, 4->2.6).</summary>
    public static double RumblePartySizeMultiplier(int participantCount)
    {
        return participantCount switch
        {
            1 => 2.0,
            2 => 2.2,
            3 => 2.4,
            >= 4 => 2.6,
            _ => 2.0,
        };
    }

    /// <summary>Unison Attack fixed EX gain: participantCount * 40.</summary>
    public static int ComputeUnisonExGain(int participantCount, int extraUnisonEx = 0)
    {
        if (participantCount < 2) return 0;
        return participantCount * 40 + extraUnisonEx;
    }

    /// <summary>
    /// Standard EX gain formula:
    ///   EX_Gain = ceil((100 + baseAndEquipExUp + min(300, skillExUpBuff)) / baseDivisor)
    ///   Divisors: Normal=3.75, Charge=1.5, ChargedAttack=3.0, RumbleWin=5.0, NonDefHit=10.0
    /// </summary>
    public static int ComputeExGain(double baseAndEquipExUp, double skillExUpBuff, double baseDivisor)
    {
        if (baseDivisor <= 0.0) return 0;
        double cappedSkillBuff = Math.Min(ExRateBuffCap, skillExUpBuff);
        double totalExUp = Math.Max(0.0, Math.Max(0.0, baseAndEquipExUp) + cappedSkillBuff);
        return (int)Math.Ceiling((100.0 + totalExUp) / baseDivisor - 1e-9);
    }

    /// <summary>
    /// Predict a unit's next-hit EX gain given base+equip EX上昇, live skill EX上昇 buff sum,
    /// and current charging state:
    ///   - Charging: can only Attack next (divisor 3.0 -> +25% EX vs normal), NextChargeEx = 0
    ///   - Not charging: Attack gives divisor 3.75, Charge gives divisor 1.5 (2.5x normal)
    /// </summary>
    public static (int NextAttackEx, int NextChargeEx) PredictNextHitExGain(
        int baseAndEquipExUp,
        double skillExUpBuff,
        bool isCharging)
    {
        if (isCharging)
        {
            return (ComputeExGain(baseAndEquipExUp, skillExUpBuff, 3.0), 0);
        }
        return (
            ComputeExGain(baseAndEquipExUp, skillExUpBuff, 3.75),
            ComputeExGain(baseAndEquipExUp, skillExUpBuff, 1.5)
        );
    }

    /// <summary>
    /// Total War (総力戦) MaxDamage &amp; Overkill score components:
    ///   MaxDamageScore = 2000 * (log4(MaxDamage))^2
    ///   OverkillScore  = 1000 * (log4(Overkill))^2
    /// </summary>
    public static double ComputeTotalWarMaxDamageScore(long maxDamage)
    {
        if (maxDamage <= 1) return 0.0;
        double l4 = Math.Log(maxDamage) / Math.Log(4.0);
        return 2000.0 * l4 * l4;
    }

    public static double ComputeTotalWarOverkillScore(long overkill)
    {
        if (overkill <= 1) return 0.0;
        double l4 = Math.Log(overkill) / Math.Log(4.0);
        return 1000.0 * l4 * l4;
    }

    /// <summary>
    /// Lightweight runtime range validation for positional damage hook arguments.
    /// Returns true if all values are within plausible bounds; otherwise outputs a diagnostic reason.
    /// </summary>
    public static bool ValidateDamageHookArgs(long damage, long rawRate, int ct, out string reason)
    {
        if (damage < 0)
        {
            reason = $"damage={damage}<0";
            return false;
        }
        if (rawRate < -1000)
        {
            reason = $"rawRate={rawRate}<-1000";
            return false;
        }
        if (ct < 0 || ct > 999)
        {
            reason = $"ct={ct} out of [0,999]";
            return false;
        }
        reason = "";
        return true;
    }
}
