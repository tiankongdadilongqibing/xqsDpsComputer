using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using TskAnalyzer.Model;

namespace TskAnalyzer.Policy;

public enum HudViewMode
{
    Timeline = 0, // F5: CT轨道与队伍状态
    Damage = 1,   // F6: 实时伤害与A-I乘区
    Buffs = 2,    // F7: Buff/Debuff精确剩余CT与无封顶数值
    Summary = 3,  // F8: 战况汇总与HP残差对账
}

public enum HudRowTone
{
    Header,
    Ally,
    Enemy,
    Neutral,
    Warn,
    Dim,
    Highlight,
}

public sealed class HudRow
{
    public string Text;
    public HudRowTone Tone;

    public HudRow(string text, HudRowTone tone)
    {
        Text = text;
        Tone = tone;
    }
}

/// <summary>
/// Pure deterministic HUD row builder. Zero Unity dependencies -- compiled &amp; tested in BehaviorTests.
/// </summary>
public static class HudFormatPolicy
{
    public static string FormatNum(long n)
    {
        long abs = Math.Abs(n);
        if (abs >= 1_000_000_000L) return (n / 1_000_000_000.0).ToString("0.00", CultureInfo.InvariantCulture) + "B";
        if (abs >= 1_000_000L) return (n / 1_000_000.0).ToString("0.00", CultureInfo.InvariantCulture) + "M";
        if (abs >= 10_000L) return (n / 1_000.0).ToString("0.0", CultureInfo.InvariantCulture) + "k";
        return n.ToString(CultureInfo.InvariantCulture);
    }

    public static string FormatCtPos(int ctPos, bool isStun, int stunWt)
    {
        string pos = ctPos > CtTimelinePolicy.VisibleTrackMaxCt
            ? $"{ctPos}CT(+{ctPos - CtTimelinePolicy.VisibleTrackMaxCt})"
            : $"{ctPos}CT";
        if (isStun) pos += $"[晕{stunWt}]";
        return pos;
    }

    public static List<HudRow> BuildRows(
        HudViewMode view,
        string battleRef,
        string stageName,
        bool inBattle,
        bool showEnemies,
        TickSnapshot snap,
        IReadOnlyList<UnitAggregateStats> unitStats,
        IReadOnlyList<DamageSegmentRecord> recentSegments,
        BattleSummaryInfo summary,
        IReadOnlyList<string> degradedHooks,
        string advisorHint = null)
    {
        var rows = new List<HudRow>(32);
        string modeTag = view switch
        {
            HudViewMode.Timeline => "CT轨道",
            HudViewMode.Damage => "乘区伤害",
            HudViewMode.Buffs => "Buff倒计时",
            HudViewMode.Summary => "汇总对账",
            _ => "概览",
        };

        string header = $"[TskAnalyzer v{BuildInfo.Version}] {modeTag} | {(string.IsNullOrEmpty(battleRef) ? "待机" : battleRef)}";
        if (!string.IsNullOrEmpty(stageName)) header += $" ({stageName})";
        rows.Add(new HudRow(header, HudRowTone.Header));

        rows.Add(new HudRow("F5:CT轨道  F6:乘区伤害  F7:Buff倒计时  F8:汇总对账  F9:显隐  F10:敌方  Shift:瞬隐", HudRowTone.Dim));

        if (degradedHooks != null && degradedHooks.Count > 0)
        {
            rows.Add(new HudRow($"[降级警告] {degradedHooks.Count} 项Hook缺失: {string.Join(", ", degradedHooks.Take(3))}", HudRowTone.Warn));
        }

        if (snap == null)
        {
            rows.Add(new HudRow(inBattle ? "等待首个战斗快照..." : "未进入战斗（进入关卡后自动采集，战后增量落盘 .jsonl）", HudRowTone.Neutral));
            if (summary != null && !string.IsNullOrEmpty(summary.BattleRef))
            {
                AppendSummarySection(rows, summary);
            }
            return rows;
        }

        // Shared top telemetry strip
        int remCt = snap.MaxCt > 0 ? Math.Max(0, snap.MaxCt - snap.Ct) : 0;
        double rushMult = DamageFormulaPolicy.ComputeRushMultiplier(snap.PlayerTeam.RushCount, snap.OverRushCap);
        string topLine = $"CT:{snap.Ct}/{snap.MaxCt}(余{remCt}) W{snap.Wave} | " +
                         $"EX:{snap.PlayerTeam.ExGauge}/{snap.PlayerTeam.MaxExGauge}" +
                         (summary != null && summary.TotalExOverflow > 0 ? $"(溢{summary.TotalExOverflow})" : "") +
                         $" | RUSH:{snap.PlayerTeam.RushCount}({rushMult.ToString("0.00", CultureInfo.InvariantCulture)}x" +
                         (snap.OverRushCap > 101 ? "/OR300" : "") + ")";
        rows.Add(new HudRow(topLine, HudRowTone.Highlight));

        string hpLine = $"我方HP:{FormatNum(snap.PlayerTeam.Hp)}/{FormatNum(snap.PlayerTeam.MaxHp)} 晕:{snap.PlayerTeam.StunGauge}/{snap.PlayerTeam.MaxStunGauge}" +
                        (snap.PlayerTeam.BarrierValue > 0 ? $" 盾:{FormatNum(snap.PlayerTeam.BarrierValue)}" : "") +
                        $"  |  敌方HP:{FormatNum(snap.EnemyTeam.Hp)}/{FormatNum(snap.EnemyTeam.MaxHp)} 晕:{snap.EnemyTeam.StunGauge}/{snap.EnemyTeam.MaxStunGauge}" +
                        (snap.EnemyTeam.WeakIsWarning ? $" WEAK:{snap.EnemyTeam.WeakGaugeValue}" : "");
        rows.Add(new HudRow(hpLine, HudRowTone.Neutral));

        switch (view)
        {
            case HudViewMode.Timeline:
                BuildTimelineView(rows, snap, showEnemies);
                break;
            case HudViewMode.Damage:
                BuildDamageView(rows, unitStats, recentSegments, showEnemies);
                break;
            case HudViewMode.Buffs:
                BuildBuffsView(rows, snap, showEnemies);
                break;
            case HudViewMode.Summary:
                BuildSummaryView(rows, summary, unitStats);
                break;
        }

        if (!string.IsNullOrEmpty(advisorHint))
        {
            rows.Add(new HudRow(advisorHint, HudRowTone.Highlight));
        }

        return rows;
    }

    private static void BuildTimelineView(List<HudRow> rows, TickSnapshot snap, bool showEnemies)
    {
        rows.Add(new HudRow("---- 行动轨道 (0CT=行动线, 22CT=可见边, 30CT=硬上限) ----", HudRowTone.Dim));

        var ordered = snap.Units
            .Where(u => !u.IsDead && (showEnemies || u.IsPlayer))
            .OrderBy(u => u.CtPos)
            .ThenBy(u => u.IsPlayer ? 0 : 1)
            .ThenBy(u => u.SlotIndex)
            .ToList();

        foreach (var u in ordered)
        {
            var (atkPct, crtPct, crtDmgPct, ctRedPct, dmgTakenPct, namedPct, _, _, _) =
                BuffCatalogPolicy.SummarizeUnitBuffs(u.Buffs);
            string side = u.IsPlayer ? "我" : "敌";
            string flags = "";
            if (u.IsArrive) flags += "[ACT]";
            if (u.IsUnison) flags += "[UNI]";
            if (u.IsRumble) flags += "[RMB]";
            if (u.IsSuperCharge) flags += "[S-CHG]";
            else if (u.IsCharge) flags += "[CHG]";
            if (u.IsBoss) flags += "[BOSS]";

            string exPredict = "";
            if (u.IsPlayer)
            {
                double exBuff = BuffCatalogPolicy.SummarizeExRateBuff(u.Buffs);
                bool charging = u.IsCharge || u.IsSuperCharge;
                var (nextAtkEx, nextChgEx) = DamageFormulaPolicy.PredictNextHitExGain(u.BaseExRate, exBuff, charging);
                exPredict = charging
                    ? $" 下击EX:+{nextAtkEx}(蓄力)"
                    : $" 下击EX:+{nextAtkEx}/蓄+{nextChgEx}";
                if (Math.Abs(exBuff) > 0.5)
                    exPredict += $"[升{u.BaseExRate}+{exBuff:0}]";
            }

            string buffBrief = "";
            if (Math.Abs(atkPct) > 0.5) buffBrief += $" ATK+{atkPct:0}%";
            if (Math.Abs(ctRedPct) > 0.5) buffBrief += $" CT-{ctRedPct:0}%";
            if (Math.Abs(crtDmgPct) > 0.5) buffBrief += $" 暴伤+{crtDmgPct:0}%";
            if (Math.Abs(dmgTakenPct) > 0.5) buffBrief += $" 易伤+{dmgTakenPct:0}%";
            if (Math.Abs(namedPct) > 0.5) buffBrief += $" 异名+{namedPct:0}%";

            string line = $"{FormatCtPos(u.CtPos, u.IsStun, u.StunWt),-11} [{side}{u.SlotIndex + 1}] {Trunc(u.Name, 10),-10} " +
                          $"ATK:{FormatNum(u.BattleAtk)} WT:{u.MinWt}-{u.MaxWt} W:{u.Weight}{exPredict}{flags}{buffBrief}";
            rows.Add(new HudRow(line, u.IsPlayer ? HudRowTone.Ally : HudRowTone.Enemy));
        }

        if (snap.Sisters != null && snap.Sisters.Count > 0)
        {
            var sParts = snap.Sisters.Select(s => $"{Trunc(s.Name, 8)}:{s.GaugeNow}/{s.GaugeMax}(用{s.UsesCount})");
            rows.Add(new HudRow("修女: " + string.Join(" | ", sParts), HudRowTone.Neutral));
        }
    }

    private static void BuildDamageView(
        List<HudRow> rows,
        IReadOnlyList<UnitAggregateStats> unitStats,
        IReadOnlyList<DamageSegmentRecord> recentSegments,
        bool showEnemies)
    {
        rows.Add(new HudRow("---- 角色伤害统计 ----", HudRowTone.Dim));
        if (unitStats != null && unitStats.Count > 0)
        {
            long totalAlly = unitStats.Where(x => x.IsPlayer).Sum(x => x.TotalDamage);
            foreach (var st in unitStats.Where(x => showEnemies || x.IsPlayer).OrderByDescending(x => x.TotalDamage))
            {
                double share = (st.IsPlayer && totalAlly > 0) ? (100.0 * st.TotalDamage / totalAlly) : 0.0;
                double critRate = st.HitCount > 0 ? (100.0 * st.CritCount / st.HitCount) : 0.0;
                string side = st.IsPlayer ? "我" : "敌";
                string line = $"[{side}{st.SlotIndex + 1}] {Trunc(st.Name, 10),-10} 总:{FormatNum(st.TotalDamage),8} " +
                              $"({share:0.0}%) 单次最高:{FormatNum(st.MaxHit),8} 命中:{st.HitCount} 暴:{critRate:0}%";
                rows.Add(new HudRow(line, st.IsPlayer ? HudRowTone.Ally : HudRowTone.Enemy));
            }
        }

        rows.Add(new HudRow("---- 最近伤害段与 A-I 乘区明细 ----", HudRowTone.Dim));
        if (recentSegments != null && recentSegments.Count > 0)
        {
            int start = Math.Max(0, recentSegments.Count - 8);
            for (int i = recentSegments.Count - 1; i >= start; i--)
            {
                var seg = recentSegments[i];
                if (!showEnemies && !seg.AttackerIsPlayer) continue;
                var b = seg.Brackets;
                string crit = seg.IsCritical ? "暴" : "非";
                string err = seg.TheoreticalDamage > 0
                    ? $" 误:{(seg.RelativeError * 100.0).ToString("0.0", CultureInfo.InvariantCulture)}%"
                    : "";
                string line = $"CT{seg.Ct,3} [{seg.HitKind}] {Trunc(seg.AttackerName, 7)}->{Trunc(seg.TargetName, 7)} " +
                              $"{FormatNum(seg.Damage)} ({crit}) A:{b.A_SkillRate:0.0} B:{b.B_CritMult:0.0} C:{b.C_AttrMult:0.0} " +
                              $"D:{b.D_StunMult:0.0} E:{b.E_DmgTakenMult:0.0} F:{b.F_NamedDebuffMult:0.0} G:{b.G_RushMult:0.00}{err}";
                rows.Add(new HudRow(line, seg.AttackerIsPlayer ? HudRowTone.Ally : HudRowTone.Enemy));
            }
        }
    }

    private static void BuildBuffsView(List<HudRow> rows, TickSnapshot snap, bool showEnemies)
    {
        rows.Add(new HudRow("---- Buff/Debuff 精确剩余CT (突破 UI +999% 封顶, 敌方置顶) ----", HudRowTone.Dim));

        // 1. Show living enemies FIRST when showEnemies is enabled so enemy debuff countdowns
        // are ALWAYS visible at the top without scrolling past 40+ ally buff rows!
        if (showEnemies)
        {
            var enemies = snap.Units.Where(u => !u.IsDead && !u.IsPlayer).OrderBy(u => u.SlotIndex).ToList();
            if (enemies.Count > 0)
            {
                rows.Add(new HudRow("== 敌方 Debuff/Buff 倒计时 ==", HudRowTone.Enemy));
                foreach (var u in enemies)
                {
                    AppendUnitBuffSection(rows, u, maxGroupedLines: 6);
                }
            }
        }

        // 2. Show living allies below
        var allies = snap.Units.Where(u => !u.IsDead && u.IsPlayer).OrderBy(u => u.SlotIndex).ToList();
        if (allies.Count > 0)
        {
            rows.Add(new HudRow("== 我方 Buff 倒计时 ==", HudRowTone.Ally));
            foreach (var u in allies)
            {
                AppendUnitBuffSection(rows, u, maxGroupedLines: 5);
            }
        }
    }

    private static void AppendUnitBuffSection(List<HudRow> rows, UnitSnapshot u, int maxGroupedLines)
    {
        var (atkPct, crtPct, crtDmgPct, ctRedPct, dmgTakenPct, namedPct, _, _, overRush) =
            BuffCatalogPolicy.SummarizeUnitBuffs(u.Buffs);
        string side = u.IsPlayer ? "我" : "敌";
        string header;
        if (u.IsPlayer)
        {
            header = $"[{side}{u.SlotIndex + 1}] {Trunc(u.Name, 10)} (Buff数:{u.Buffs.Count}) " +
                     $"ATK+{atkPct:0}% 暴率+{crtPct:0}% 暴伤+{crtDmgPct:0}% CT-{ctRedPct:0}%" +
                     (Math.Abs(dmgTakenPct) > 0.5 ? $" 易伤+{dmgTakenPct:0}%" : "") +
                     (Math.Abs(namedPct) > 0.5 ? $" 异名+{namedPct:0}%" : "") +
                     (overRush ? " [OverRush]" : "");
        }
        else
        {
            header = $"[{side}{u.SlotIndex + 1}] {Trunc(u.Name, 10)} (Buff数:{u.Buffs.Count}) " +
                     $"易伤+{dmgTakenPct:0}% 异名+{namedPct:0}%" +
                     (Math.Abs(atkPct) > 0.5 ? $" ATK+{atkPct:0}%" : "") +
                     (Math.Abs(ctRedPct) > 0.5 ? $" CT-{ctRedPct:0}%" : "");
        }
        rows.Add(new HudRow(header, u.IsPlayer ? HudRowTone.Ally : HudRowTone.Enemy));

        // Prioritize timed buffs (0 < RemainingCt < 9000) over permanent passives (9999),
        // and collapse identical (SkillType, RemainingCt) stacks into "30%×4=+120%" for clarity.
        var grouped = u.Buffs
            .Where(b => (b.RemainingCt > 0 && b.RemainingCt < 9000) || BuffCatalogPolicy.EffectiveRawValue(b) != 0)
            .GroupBy(b => (b.SkillType, b.TypeName, b.Category, IsPerm: b.RemainingCt <= 0 || b.RemainingCt >= 9000, RemCt: b.RemainingCt >= 9000 ? 0 : b.RemainingCt))
            .OrderBy(g => g.Key.IsPerm ? 1 : 0)
            .ThenBy(g => g.Key.RemCt <= 0 ? 9999 : g.Key.RemCt)
            .ThenByDescending(g => g.Sum(x => Math.Abs(BuffCatalogPolicy.EffectiveRawValue(x))))
            .Take(maxGroupedLines);

        foreach (var g in grouped)
        {
            string rem = (!g.Key.IsPerm && g.Key.RemCt > 0) ? $"余{g.Key.RemCt}CT" : "常驻";
            bool isPctCat = g.Key.Category == BuffCatalogPolicy.CatAtk || g.Key.Category == BuffCatalogPolicy.CatCritRate ||
                            g.Key.Category == BuffCatalogPolicy.CatCritDmg || g.Key.Category == BuffCatalogPolicy.CatCtSpd ||
                            g.Key.Category == BuffCatalogPolicy.CatDmgTaken || g.Key.Category == BuffCatalogPolicy.CatNamedDebuff;
            int cnt = g.Count();
            int sumRaw = g.Sum(x => BuffCatalogPolicy.EffectiveRawValue(x));
            int singleRaw = BuffCatalogPolicy.EffectiveRawValue(g.First());
            string valTxt;
            if (isPctCat)
            {
                double sumPct = BuffCatalogPolicy.RawToPercent(sumRaw);
                if (cnt > 1)
                    valTxt = $"{BuffCatalogPolicy.RawToPercent(singleRaw):0.#}%×{cnt}={sumPct:0.#}%";
                else
                    valTxt = $"{sumPct:0.#}%";
            }
            else
            {
                valTxt = cnt > 1 ? $"{singleRaw}×{cnt}" : $"{singleRaw}";
            }
            rows.Add(new HudRow($"   • {g.Key.TypeName} ({valTxt}) [{rem}]", HudRowTone.Neutral));
        }
    }

    /// <summary>
    /// Clamp scroll offset cleanly to [0, max(0, totalRows - visibleRows)] so the panel
    /// NEVER scrolls when all content fits and NEVER scrolls down to a 1-line stub.
    /// </summary>
    public static int ClampScrollRow(int requestedScroll, int totalRows, int visibleRows)
    {
        if (totalRows <= 0 || visibleRows <= 0) return 0;
        int maxScroll = Math.Max(0, totalRows - visibleRows);
        if (requestedScroll < 0) return 0;
        if (requestedScroll > maxScroll) return maxScroll;
        return requestedScroll;
    }

    /// <summary>
    /// Hit-test Unity screen-space mouse coordinates (origin bottom-left) against the top-right HUD panel.
    /// Prevents global mouse-wheel scrolling elsewhere in the game from moving the HUD.
    /// </summary>
    public static bool IsPointInsideTopRightPanel(
        float mouseX,
        float mouseY,
        float screenW,
        float screenH,
        float panelW,
        float panelH,
        float margin = 12f)
    {
        if (panelW <= 0f || panelH <= 0f || screenW <= 0f || screenH <= 0f) return false;
        float right = screenW - margin;
        float left = right - panelW;
        float top = screenH - margin;
        float bottom = top - panelH;
        return mouseX >= left && mouseX <= right && mouseY >= bottom && mouseY <= top;
    }

    /// <summary>
    /// Estimate visual column width (CJK / fullwidth = 2 cols, ASCII = 1 col).
    /// Pure helper used for dynamic background sizing and deterministic line wrapping.
    /// </summary>
    public static int VisualWidth(string text)
    {
        if (string.IsNullOrEmpty(text)) return 0;
        int cols = 0;
        for (int i = 0; i < text.Length; i++)
        {
            cols += CharCols(text[i]);
        }
        return cols;
    }

    public static int CharCols(char c)
    {
        // CJK, Kana, Fullwidth symbols take ~2 ASCII columns
        if (c >= 0x1100 && (
            (c <= 0x115F) ||
            (c >= 0x2E80 && c <= 0xA4CF) ||
            (c >= 0xAC00 && c <= 0xD7A3) ||
            (c >= 0xF900 && c <= 0xFAFF) ||
            (c >= 0xFE10 && c <= 0xFE6F) ||
            (c >= 0xFF00 && c <= 0xFF60) ||
            (c >= 0xFFE0 && c <= 0xFFE6)))
            return 2;
        return 1;
    }

    /// <summary>
    /// Compute dynamic panel pixel width so the background expands to fit row text
    /// while staying clamped within [minWidth, maxWidth].
    /// </summary>
    public static float ComputePanelWidthPx(
        IReadOnlyList<HudRow> rows,
        float minWidth,
        float maxWidth,
        float pxPerCol = 7.4f,
        float pad = 8f)
    {
        if (maxWidth < minWidth) maxWidth = minWidth;
        int maxCols = 0;
        if (rows != null)
        {
            for (int i = 0; i < rows.Count; i++)
            {
                int w = VisualWidth(rows[i].Text);
                if (w > maxCols) maxCols = w;
            }
        }
        float desired = maxCols * pxPerCol + pad * 2f + 16f;
        if (desired < minWidth) return minWidth;
        if (desired > maxWidth) return maxWidth;
        return (float)Math.Ceiling(desired);
    }

    /// <summary>
    /// Wrap any row whose visual width exceeds maxCols into multiple continuation rows,
    /// preferring space / separator breaks so no buff text is ever lost off-screen.
    /// </summary>
    public static List<HudRow> WrapRows(IReadOnlyList<HudRow> rows, int maxCols)
    {
        var output = new List<HudRow>(rows != null ? rows.Count + 8 : 0);
        if (rows == null) return output;
        int lim = Math.Max(20, maxCols);

        for (int i = 0; i < rows.Count; i++)
        {
            var r = rows[i];
            if (VisualWidth(r.Text) <= lim)
            {
                output.Add(r);
                continue;
            }

            string indent = r.Text.StartsWith("   ") ? "     " : "  ";
            var wrapped = WrapLine(r.Text, lim, indent);
            for (int j = 0; j < wrapped.Count; j++)
            {
                output.Add(new HudRow(wrapped[j], r.Tone));
            }
        }
        return output;
    }

    public static List<string> WrapLine(string text, int maxCols, string continuationIndent = "  ")
    {
        var lines = new List<string>();
        if (string.IsNullOrEmpty(text))
        {
            lines.Add("");
            return lines;
        }
        int lim = Math.Max(16, maxCols);
        int indentCols = VisualWidth(continuationIndent);
        int pos = 0;
        bool first = true;

        while (pos < text.Length)
        {
            int budget = first ? lim : Math.Max(10, lim - indentCols);
            int cols = 0;
            int idx = pos;
            int lastBreak = -1;

            while (idx < text.Length)
            {
                char ch = text[idx];
                int cw = CharCols(ch);
                if (cols + cw > budget) break;
                cols += cw;
                if (ch == ' ' || ch == '|' || ch == '·' || ch == ',' || ch == '、')
                {
                    lastBreak = idx + 1;
                }
                idx++;
            }

            if (idx >= text.Length)
            {
                string tail = text.Substring(pos).TrimEnd();
                lines.Add(first ? tail : continuationIndent + tail.TrimStart());
                break;
            }

            // Use clean break point if it preserves at least half the line width
            int split = (lastBreak > pos && (lastBreak - pos) >= (idx - pos) / 2) ? lastBreak : idx;
            if (split <= pos) split = Math.Min(text.Length, pos + 1);

            string chunk = text.Substring(pos, split - pos).TrimEnd();
            lines.Add(first ? chunk : continuationIndent + chunk.TrimStart());
            pos = split;
            while (pos < text.Length && text[pos] == ' ') pos++;
            first = false;
        }
        return lines;
    }

    private static void BuildSummaryView(
        List<HudRow> rows,
        BattleSummaryInfo summary,
        IReadOnlyList<UnitAggregateStats> unitStats)
    {
        if (summary == null)
        {
            rows.Add(new HudRow("暂无汇总数据", HudRowTone.Neutral));
            return;
        }
        AppendSummarySection(rows, summary);
        if (unitStats != null && unitStats.Count > 0)
        {
            rows.Add(new HudRow("---- 角色行动统计 ----", HudRowTone.Dim));
            foreach (var st in unitStats.Where(x => x.IsPlayer).OrderByDescending(x => x.TotalDamage))
            {
                rows.Add(new HudRow(
                    $"[我{st.SlotIndex + 1}] {Trunc(st.Name, 10),-10} 伤:{FormatNum(st.TotalDamage),8} 行动:{st.ActionCount} EX1:{st.Ex1Count} EX2:{st.Ex2Count} 蓄:{st.ChargeCount}",
                    HudRowTone.Ally));
            }
        }
    }

    private static void AppendSummarySection(List<HudRow> rows, BattleSummaryInfo s)
    {
        rows.Add(new HudRow($"---- 战况汇总 ({s.BattleRef} | {s.Result}) ----", HudRowTone.Header));
        rows.Add(new HudRow($"CT:{s.EndCt}/{s.MaxCt}(余{s.RemainingCt}) MaxRush:{s.MaxRush} 行动:{s.ActionCount} 连携:{s.UnisonCount} 蓄力:{s.ChargeCount} 修女:{s.SisterSkillCount}", HudRowTone.Neutral));
        if (s.TotalExGained > 0 || s.TotalExOverflow > 0)
        {
            rows.Add(new HudRow(
                $"EX统计: 累计获得+{s.TotalExGained} | 消耗-{s.TotalExSpent} | 溢出浪费:{s.TotalExOverflow} ({s.ExOverflowCount}次)",
                s.TotalExOverflow > 0 ? HudRowTone.Warn : HudRowTone.Neutral));
        }
        rows.Add(new HudRow($"总输出:{FormatNum(s.TotalPlayerDamage)} 单次最高:{FormatNum(s.MaxSingleHitDamage)} 最大回合伤:{FormatNum(s.MaxTurnDamage)} Overkill:{FormatNum(s.OverkillDamage)}", HudRowTone.Highlight));
        rows.Add(new HudRow($"总力战估算分: 最大伤害分={s.TotalWarMaxDamageScore:0} | Overkill分={s.TotalWarOverkillScore:0}", HudRowTone.Neutral));
        var r = s.Reconcile;
        HudRowTone recTone = (r.ResidualHp == 0 && r.UnexplainedSegments == 0) ? HudRowTone.Highlight : HudRowTone.Warn;
        rows.Add(new HudRow(
            $"对账: 段={r.TotalSegments} 精确={r.ExactMatches} 近似={r.ApproxMatches} 未解={r.UnexplainedSegments} 均误={(r.MeanRelativeError * 100.0):0.00}% HP残差={r.ResidualHp}",
            recTone));
    }

    private static string Trunc(string s, int maxLen)
    {
        if (string.IsNullOrEmpty(s)) return "?";
        return s.Length <= maxLen ? s : s.Substring(0, maxLen);
    }
}
