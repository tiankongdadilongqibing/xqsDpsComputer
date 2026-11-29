using System.Collections.Generic;
using TskAnalyzer.Model;

namespace TskAnalyzer.Policy;

/// <summary>
/// Maps real TSKBattleSkillData+SkillType enum values (verified from Twinkle_StarKnightsX
/// Assembly-CSharp.dll) to readable labels and A-I / CT / EX bracket categories.
/// Pure C#, zero IL2CPP dependencies.
/// </summary>
public static class BuffCatalogPolicy
{
    public const string CatAtk = "ATK";
    public const string CatCritRate = "CRT";
    public const string CatCritDmg = "CRTDMG";
    public const string CatCtSpd = "CT";
    public const string CatDmgTaken = "DMGTKN";
    public const string CatNamedDebuff = "F_DEBUFF";
    public const string CatDmgCut = "CUT";
    public const string CatStunDmg = "STUNDMG";
    public const string CatAdvDmg = "ADVDMG";
    public const string CatExRate = "EXRATE";
    public const string CatExCost = "EXCOST";
    public const string CatRush = "RUSH";
    public const string CatBarrier = "BARRIER";
    public const string CatStatus = "STATUS";
    public const string CatOther = "OTHER";

    public static (string Label, string Category) DescribeSkillType(int skillType)
    {
        return skillType switch
        {
            // ATK buffs
            300 => ("ATK+", CatAtk),
            320 => ("属性ATK+", CatAtk),
            325 => ("非属性ATK+", CatAtk),
            336 => ("HP比ATK+", CatAtk),
            337 => ("基础ATK+", CatAtk),
            340 => ("种族ATK+", CatAtk),
            349 => ("超疗ATK+", CatAtk),
            360 => ("RUSH ATK+", CatAtk),
            362 => ("属种ATK+", CatAtk),
            363 => ("属营ATK+", CatAtk),
            378 => ("变身ATK+", CatAtk),
            380 => ("阶段ATK+", CatAtk),
            381 => ("次数ATK+", CatAtk),
            389 => ("Buff数ATK+", CatAtk),
            397 => ("站位ATK+", CatAtk),
            30003 => ("属性数ATK+", CatAtk),
            30027 => ("职业ATK+", CatAtk),
            30035 => ("眩晕槽ATK+", CatAtk),
            30036 => ("敌晕数ATK+", CatAtk),
            30037 => ("攻型ATK+", CatAtk),

            // Crit rate & Crit damage (B bracket)
            301 => ("暴击率+", CatCritRate),
            321 => ("属性暴率+", CatCritRate),
            341 => ("种族暴率+", CatCritRate),
            385 => ("连携暴率+", CatCritRate),
            399 => ("RUSH暴率+", CatCritRate),
            357 => ("暴伤+", CatCritDmg),
            366 => ("指定技暴伤+", CatCritDmg),
            373 => ("连携暴伤+", CatCritDmg),
            374 => ("人数暴伤+", CatCritDmg),
            382 => ("次数暴伤+", CatCritDmg),
            398 => ("敌晕暴伤+", CatCritDmg),
            30000 => ("属种暴伤+", CatCritDmg),
            30001 => ("RUSH暴伤+", CatCritDmg),
            30042 => ("属攻暴伤+", CatCritDmg),
            30060 => ("超疗暴伤+", CatCritDmg),
            2001 => ("修女暴伤+", CatCritDmg),
            2021 => ("修女RUSH暴伤+", CatCritDmg),

            // CT speed / acceleration / weight
            302 => ("行动CT缩短", CatCtSpd),
            322 => ("属性CT缩短", CatCtSpd),
            327 => ("非属CT缩短", CatCtSpd),
            342 => ("种族CT缩短", CatCtSpd),
            388 => ("变身CT缩短", CatCtSpd),
            390 => ("属数CT缩短", CatCtSpd),
            394 => ("营数CT缩短", CatCtSpd),
            30002 => ("CT缩短固定", CatCtSpd),
            319 => ("蓄力CT缩短", CatCtSpd),
            303 => ("重量+", CatOther),
            402 => ("行动CT延长", CatCtSpd),
            403 => ("重量-", CatOther),

            // OverRush / Rush
            30043 => ("OverRush(300)", CatRush),
            375 => ("RUSH+", CatRush),
            2002 => ("修女RUSH倍率+", CatRush),
            3000 => ("附魔RUSH倍率+", CatRush),

            // Advantage / Deity / ForceWeak (C bracket)
            30006 => ("神属性(全克制)", CatAdvDmg),
            417 => ("弱点付与", CatAdvDmg),
            2000 => ("修女有利增伤", CatAdvDmg),
            2019 => ("修女RUSH有利+", CatAdvDmg),
            3003 => ("附魔有利增伤", CatAdvDmg),

            // Stun damage (D bracket)
            30013 => ("眩晕增伤+", CatStunDmg),
            30034 => ("职业外眩晕增伤", CatStunDmg),
            30059 => ("参照眩晕增伤", CatStunDmg),
            3004 => ("附魔眩晕增伤", CatStunDmg),

            // Damage taken up/down (E bracket)
            304 => ("被伤减轻", CatDmgTaken),
            324 => ("属种被伤减轻", CatDmgTaken),
            344 => ("种族被伤减轻", CatDmgTaken),
            404 => ("被伤增加", CatDmgTaken),
            410 => ("友方被伤+", CatDmgTaken),
            411 => ("晕槽被伤+", CatDmgTaken),
            412 => ("敌晕被伤+", CatDmgTaken),
            415 => ("RUSH被伤+", CatDmgTaken),
            418 => ("蓄力被伤+", CatDmgTaken),
            419 => ("属性被伤+", CatDmgTaken),
            420 => ("属种被伤+", CatDmgTaken),
            421 => ("属营被伤+", CatDmgTaken),
            422 => ("连携被伤+", CatDmgTaken),
            424 => ("阶段被伤+", CatDmgTaken),
            428 => ("次数被伤+", CatDmgTaken),
            441 => ("种营被伤+", CatDmgTaken),
            442 => ("职业被伤+", CatDmgTaken),

            // Independent named debuffs (F bracket)
            414 => ("標的(+50%)", CatNamedDebuff),
            416 => ("煉獄/融解(+20%)", CatNamedDebuff),
            423 => ("崩壊(+10~30%)", CatNamedDebuff),
            425 => ("聖痕(+20%)", CatNamedDebuff),
            429 => ("極冷(+20%)", CatNamedDebuff),
            430 => ("魔障(+20%)", CatNamedDebuff),
            434 => ("帯電(+20%)", CatNamedDebuff),
            435 => ("破砕(+20%)", CatNamedDebuff),
            436 => ("裂傷(+20%)", CatNamedDebuff),
            439 => ("審判(+20%)", CatNamedDebuff),

            // Damage Cut (I bracket)
            909 => ("种族Cut", CatDmgCut),
            913 => ("攻型Cut", CatDmgCut),
            915 => ("属性Cut", CatDmgCut),
            919 => ("连携Cut", CatDmgCut),
            922 => ("多段Cut", CatDmgCut),
            923 => ("种属Cut", CatDmgCut),
            926 => ("RUSH Cut", CatDmgCut),
            927 => ("非暴Cut", CatDmgCut),
            929 => ("低RUSH Cut", CatDmgCut),
            933 => ("眩晕Cut", CatDmgCut),

            // EX gauge economy (plain integer values, e.g. 60 = +60 EX上昇)
            339 => ("EX上升+", CatExRate),
            370 => ("人数EX上升+", CatExRate),
            30019 => ("非属EX上升+", CatExRate),
            30044 => ("次数EX上升+", CatExRate),
            30046 => ("固有EX上升+", CatExRate),
            30053 => ("友方EX上升+", CatExRate),
            433 => ("EX上升-", CatExRate),
            330 => ("EX消耗-%", CatExCost),
            338 => ("EX消耗-固定", CatExCost),
            350 => ("属性EX消耗-", CatExCost),
            352 => ("种族EX消耗-", CatExCost),
            431 => ("EX消耗+", CatExCost),

            // Barrier & status
            308 => ("次数护盾", CatBarrier),
            318 => ("HP护盾", CatBarrier),
            354 => ("固定HP护盾", CatBarrier),
            395 => ("反击护盾", CatBarrier),
            305 => ("光环/阈值盾", CatBarrier),
            405 => ("强制眩晕", CatStatus),
            413 => ("魅惑", CatStatus),
            443 => ("睡眠", CatStatus),
            500 => ("毒", CatStatus),
            501 => ("麻痹", CatStatus),
            502 => ("混乱", CatStatus),
            503 => ("萎缩", CatStatus),
            504 => ("封印", CatStatus),
            505 => ("蓄力封印", CatStatus),
            506 => ("连携封印", CatStatus),
            507 => ("灼烧", CatStatus),
            508 => ("冻伤", CatStatus),

            _ => ($"Eff#{skillType}", CatOther),
        };
    }

    /// <summary>
    /// Measured 2026-11-29 on live Twinkle_StarKnightsX BattleStart data:
    /// TSKBattleSkillData.SkillValue1 stores percentage values in 0.01% units
    /// (e.g. Target +50% = 5000, ATK+300% = 30000, CT-15% = 1500, Skill 500% = 50000).
    /// </summary>
    public const double SkillValuePercentDivisor = 100.0;

    public static double RawToPercent(int rawValue1) => rawValue1 / SkillValuePercentDivisor;

    /// <summary>
    /// Sum active skill EX上昇 buffs (plain integer units; negative for ExRateDown 433).
    /// Note: skill EX上昇 buff cap (300) is applied by DamageFormulaPolicy.ComputeExGain.
    /// </summary>
    public static double SummarizeExRateBuff(IReadOnlyList<BuffSnapshot> buffs)
    {
        if (buffs == null) return 0.0;
        double total = 0.0;
        for (int i = 0; i < buffs.Count; i++)
        {
            var b = buffs[i];
            var (_, cat) = DescribeSkillType(b.SkillType);
            if (cat != CatExRate) continue;
            if (b.SkillType == 433) total -= b.Value1;
            else total += b.Value1;
        }
        return total;
    }

    /// <summary>
    /// Standard percentage bonus for independent named F-bracket debuffs.
    /// Collapse uses level-based 10/20/30% (rawValue1 in 0.01% units when >0).
    /// </summary>
    public static double NamedDebuffBonusPercent(int skillType, int rawValue1)
    {
        double pct = rawValue1 > 0 ? RawToPercent(rawValue1) : 0.0;
        return skillType switch
        {
            414 => pct > 0 ? pct : 50.0, // Target (raw 5000 -> 50%)
            416 => pct > 0 ? pct : 20.0, // Purgatory / Melting
            425 => pct > 0 ? pct : 20.0, // Stigmata
            429 => pct > 0 ? pct : 20.0, // ExtremelyCold
            430 => pct > 0 ? pct : 20.0, // DemonicHindrance
            434 => pct > 0 ? pct : 20.0, // Electrification
            435 => pct > 0 ? pct : 20.0, // Crushing
            436 => pct > 0 ? pct : 20.0, // Laceration
            439 => pct > 0 ? pct : 20.0, // Refereeing
            423 => pct > 0 ? pct : 10.0, // Collapse (Lv1/2/3 -> 10/20/30)
            _ => 0.0,
        };
    }

    /// <summary>
    /// Aggregate uncapped buff totals (in percentage points, e.g. 300.0 = +300%) for a unit
    /// from its live SkillEffectList snapshot. Breaks the in-game UI +999% visual cap!
    /// </summary>
    public static (double AtkPct, double CritRatePct, double CritDmgPct, double CtRedPct, double DmgTakenPct, double NamedDebuffPct, double AdvDmgPct, double StunDmgPct, bool HasOverRush)
        SummarizeUnitBuffs(IReadOnlyList<BuffSnapshot> buffs)
    {
        double atk = 0, crt = 0, crtDmg = 0, ctRed = 0, dmgTaken = 0, namedDebuff = 0, advDmg = 0, stunDmg = 0;
        bool overRush = false;
        if (buffs == null) return (0, 0, 0, 0, 0, 0, 0, 0, false);

        var seenNamed = new HashSet<int>();
        for (int i = 0; i < buffs.Count; i++)
        {
            var b = buffs[i];
            var (_, cat) = DescribeSkillType(b.SkillType);
            if (b.SkillType == 30043) overRush = true;
            double pct = RawToPercent(b.Value1);

            switch (cat)
            {
                case CatAtk:
                    atk += pct;
                    break;
                case CatCritRate:
                    crt += pct;
                    break;
                case CatCritDmg:
                    crtDmg += pct;
                    break;
                case CatCtSpd:
                    if (b.SkillType == 402) ctRed -= pct;
                    else ctRed += pct;
                    break;
                case CatDmgTaken:
                    if (b.SkillType == 304 || b.SkillType == 324 || b.SkillType == 344) dmgTaken -= pct;
                    else dmgTaken += pct;
                    break;
                case CatAdvDmg:
                    if (b.SkillType != 30006 && b.SkillType != 417) advDmg += pct;
                    break;
                case CatStunDmg:
                    stunDmg += pct;
                    break;
                case CatNamedDebuff:
                    // Same named debuff refreshes duration and does NOT stack; distinct named debuffs add.
                    if (seenNamed.Add(b.SkillType))
                        namedDebuff += NamedDebuffBonusPercent(b.SkillType, b.Value1);
                    break;
            }
        }
        return (atk, crt, crtDmg, ctRed, dmgTaken, namedDebuff, advDmg, stunDmg, overRush);
    }
}
