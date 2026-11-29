using System;
using System.Collections.Generic;
using TKS.Network.Domain;
using TskAnalyzer.Model;
using TskAnalyzer.Policy;

namespace TskAnalyzer.Hooks;

/// <summary>
/// Strictly read-only bridge that copies scalar values out of live IL2CPP game objects
/// into pure managed POCO DTOs. Never stores IL2CPP references in Model/Runtime/Ui
/// and never writes back to any game field.
/// </summary>
internal static class GameStateReader
{
    public static TSKBattleMain CurrentBattleMain;

    public static BattleStartInfo ReadBattleStart(TSKBattleMain main, BattleStartResultEntity data)
    {
        var info = new BattleStartInfo
        {
            TimeLimitCt = 180,
            WaveCount = 1,
        };

        try
        {
            if (main != null && GameRef.IsAlive(main))
            {
                info.BattleMode = (int)main.battleMode;
                if (main.maxTurnCount > 0) info.TimeLimitCt = main.maxTurnCount;
            }

            if (data != null)
            {
                info.QuestName = data.quest_name ?? "";
                info.StageName = data.stage_name ?? "";
                info.BattleMode = data.battle_mode;
                info.BoostSetting = data.boost_setting;
                info.BattleSeed = data.battle_seed;
                // DamageAttack (4), DamageChallengeAtMode (6), DamageChallenge (7) store turn/CT limit in clear_condition_value
                if ((data.battle_mode == 4 || data.battle_mode == 6 || data.battle_mode == 7) && data.clear_condition_value > 0)
                {
                    info.TimeLimitCt = data.clear_condition_value;
                }
                info.PlayerTeamMaxHp = data.player_team_hp;
                if (data.wave_list != null)
                {
                    info.WaveCount = data.wave_list.Length;
                    for (int i = 0; i < data.wave_list.Length; i++)
                    {
                        var wl = data.wave_list[i];
                        if (wl == null) continue;
                        var wi = new WaveInitialInfo
                        {
                            Wave = wl.wave > 0 ? wl.wave : (i + 1),
                            IsBoss = wl.is_boss != 0,
                            EnemyTeamHp = wl.enemy_team_hp,
                            EnemyTeamMaxHp = wl.max_enemy_team_hp > 0 ? wl.max_enemy_team_hp : wl.enemy_team_hp,
                            EnemyStunGauge = wl.enemy_stun_gauge,
                        };
                        if (wl.enemy_team_position_list != null)
                        {
                            for (int j = 0; j < wl.enemy_team_position_list.Length; j++)
                            {
                                var pos = wl.enemy_team_position_list[j];
                                if (pos != null && !string.IsNullOrEmpty(pos.unit_key))
                                    wi.EnemyUnitKeys.Add(pos.unit_key);
                            }
                        }
                        info.Waves.Add(wi);
                    }
                }

                int initEx = 0;
                if (data.player_unit_list != null)
                {
                    for (int i = 0; i < data.player_unit_list.Length; i++)
                    {
                        var u = ReadInitialUnit(data.player_unit_list[i], i, true);
                        if (u != null)
                        {
                            info.Allies.Add(u);
                            initEx += u.InitExGauge;
                        }
                    }
                }
                info.PlayerInitEx = Math.Min(DamageFormulaPolicy.ExGaugeCap, initEx);

                if (data.enemy_unit_list != null)
                {
                    long enemyHp = 0;
                    for (int i = 0; i < data.enemy_unit_list.Length; i++)
                    {
                        var u = ReadInitialUnit(data.enemy_unit_list[i], i, false);
                        if (u != null)
                        {
                            info.Enemies.Add(u);
                            enemyHp += u.Hp;
                        }
                    }
                    info.EnemyTeamMaxHp = enemyHp;
                }

                if (data.player_sister_list != null)
                {
                    for (int i = 0; i < data.player_sister_list.Length; i++)
                    {
                        var s = ReadInitialUnit(data.player_sister_list[i], i, true);
                        if (s != null) info.Sisters.Add(s);
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("ReadBattleStart", ex.Message);
        }

        return info;
    }

    private static UnitInitialInfo ReadInitialUnit(BattleStartUnitListEntity e, int slot, bool isPlayer)
    {
        if (e == null) return null;
        var u = new UnitInitialInfo
        {
            SlotIndex = slot,
            IsPlayer = isPlayer,
            UnitKey = e.unit_key ?? "",
            UnitId = e.unit_id,
            Name = !string.IsNullOrEmpty(e.character_name) ? e.character_name : (e.unit_name ?? $"Unit#{e.unit_id}"),
            AttrType = e.attr_type,
            Camp = e.camp,
            Role = e.role,
            AttackKind = e.attack_type,
            Hp = e.hp,
            Attack = e.attack,
            Critical = e.critical,
            MinWt = e.min_wt,
            MaxWt = e.max_wt,
            InitMinWt = e.init_position_min,
            InitMaxWt = e.init_position_max,
            ChargeWt = e.charge_wt,
            Weight = e.weight,
            InitExGauge = e.init_ex_gauge,
            ExGaugeRate = e.ex_gauge_rate,
            InitSisterGauge = e.init_gauge,
            DownRecoveryTime = e.down_recovery_turn,
        };

        try
        {
            if (e.skill_data != null)
            {
                for (int i = 0; i < e.skill_data.Length; i++)
                {
                    var sd = e.skill_data[i];
                    if (sd == null) continue;
                    var sk = new SkillInitialInfo
                    {
                        SkillId = sd.skill_id != 0 ? sd.skill_id : sd.m_skill_id,
                        SpecialSkillId = sd.special_skill_id,
                        SkillDataType = sd.skill_data_type,
                        Name = sd.skill_name ?? "",
                        CostEx = sd.cost_ex_gauge,
                        CoolTime = sd.cool_time,
                        Lv = sd.lv,
                    };
                    if (sd.skill_effect != null)
                    {
                        for (int j = 0; j < sd.skill_effect.Length; j++)
                        {
                            var ef = sd.skill_effect[j];
                            if (ef == null) continue;
                            sk.Effects.Add(new SkillEffectInitialInfo
                            {
                                EffectType = ef.effect_type,
                                Value1 = ef.effect_value_1,
                                Value2 = ef.effect_value_2,
                                Value3 = ef.effect_value_3,
                                Value4 = ef.effect_value_4,
                                Value5 = ef.effect_value_5,
                                Time = ef.effect_time,
                                TimeType = ef.effect_time_type,
                                TargetType = ef.effect_target_type,
                                TargetValue = ef.effect_target_value,
                                TargetValue2 = ef.effect_target_value_2,
                                TargetValue3 = ef.effect_target_value_3,
                                ApplyType = ef.apply_type,
                                ApplyRate = ef.apply_rate,
                                ApplyValue1 = ef.apply_value_1,
                                ApplyValue2 = ef.apply_value_2,
                                ApplyValue3 = ef.apply_value_3,
                            });
                        }
                    }
                    u.Skills.Add(sk);
                }
            }
        }
        catch { }

        return u;
    }

    public static TickSnapshot ReadTickSnapshot(TSKBattleMain main, string phase)
    {
        if (GameRef.IsNull(main)) return null;
        try
        {
            var snap = new TickSnapshot
            {
                Ct = main.turnCount,
                MaxCt = main.maxTurnCount,
                Wave = main.nowWave + 1,
                Phase = phase ?? main.scene.ToString(),
                OverRushCap = DamageFormulaPolicy.StandardRushCap,
            };

            if (GameRef.IsAlive(main.playerTeam)) snap.PlayerTeam = ReadTeam(main.playerTeam);
            if (GameRef.IsAlive(main.enemyTeam)) snap.EnemyTeam = ReadTeam(main.enemyTeam);

            bool hasOverRush = false;
            if (main.playerNotes != null)
            {
                for (int i = 0; i < main.playerNotes.Count; i++)
                {
                    var u = ReadUnit(main.playerNotes[i], i, true);
                    if (u != null)
                    {
                        snap.Units.Add(u);
                        if (!hasOverRush && HasOverRushBuff(u.Buffs)) hasOverRush = true;
                    }
                }
            }

            if (main.enemyNotes != null)
            {
                for (int i = 0; i < main.enemyNotes.Count; i++)
                {
                    var u = ReadUnit(main.enemyNotes[i], i, false);
                    if (u != null) snap.Units.Add(u);
                }
            }

            snap.OverRushCap = hasOverRush ? DamageFormulaPolicy.OverRushCap : DamageFormulaPolicy.StandardRushCap;

            if (main.PlayerSisterUnitList != null)
            {
                for (int i = 0; i < main.PlayerSisterUnitList.Count; i++)
                {
                    var sis = main.PlayerSisterUnitList[i];
                    if (sis == null) continue;
                    var uData = sis.UnitData;
                    snap.Sisters.Add(new SisterSnapshot
                    {
                        SlotIndex = i,
                        UnitId = uData != null ? uData.Id : 0,
                        Name = uData != null ? (!string.IsNullOrEmpty(uData.CharacterName) ? uData.CharacterName : (uData.UnitName ?? "")) : "",
                        GaugeNow = sis.ActiveSkillGaugeNow,
                        GaugeMax = sis.ActiveSkillGaugeMax,
                        UsesCount = sis.ActiveSkillUsesCount,
                    });
                }
            }

            return snap;
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("ReadTickSnapshot", ex.Message);
            return null;
        }
    }

    public static TeamSnapshot ReadTeam(TSKBattleTeam team)
    {
        var t = new TeamSnapshot();
        if (GameRef.IsNull(team)) return t;
        try
        {
            t.Hp = team.HP;
            t.MaxHp = team.MaxHP;
            t.ExGauge = team.SkillGauge;
            t.MaxExGauge = team.MaxSkillGauge;
            t.StunGauge = team.StunGauge;
            t.MaxStunGauge = team.MaxStunGauge;
            t.RushCount = team.RushCount;
            t.BarrierHp = team.BarrierHP;
            t.OverHealValue = team.OverHealValue;
            t.TotalReceivedDamage = team.TotalRecivedDamage;

            var bs = team.BarrierSkill;
            if (bs != null)
            {
                t.BarrierType = (int)bs.Type;
                t.BarrierValue = bs.Value;
                t.BarrierRemCt = bs.Time;
            }

            var wg = team.WeakGauge;
            if (GameRef.IsAlive(wg))
            {
                t.WeakGaugeValue = wg.WeakGaugeValue;
                t.WeakIsWarning = wg.isWarning;
                t.WeakIsBreak = wg.isBreak;
            }
        }
        catch { }
        return t;
    }

    public static UnitSnapshot ReadUnit(TSKBattleNote note, int slotIndex, bool isPlayer)
    {
        if (GameRef.IsNull(note)) return null;
        try
        {
            var ud = note.UnitData;
            int battleAtk = 0;
            int baseAtk = 0;
            int crit = 0;
            int weight = 30;
            int baseExRate = 0;
            int minWt = 0;
            int maxWt = 0;
            int chargeWt = 0;

            try { battleAtk = note.GetAttack(false); } catch { battleAtk = ud != null ? ud.Attack : 0; }
            try { baseAtk = note.GetBaseAttack(); } catch { baseAtk = ud != null ? ud.Attack : 0; }
            try { crit = note.GetCritical(); } catch { crit = ud != null ? ud.Critical : 0; }
            try { weight = note.GetWeight(); } catch { weight = ud != null ? ud.Weight : 30; }
            try { baseExRate = note.GetBaseExGaugeRate(); } catch { baseExRate = ud != null ? ud.ExGaugeRate : 0; }
            if (baseExRate == 0 && ud != null && ud.ExGaugeRate > 0) baseExRate = ud.ExGaugeRate;
            try { minWt = note.GetMinWt(); } catch { minWt = ud != null ? ud.MinWt : 0; }
            try { maxWt = note.GetMaxWt(); } catch { maxWt = ud != null ? ud.MaxWt : 0; }
            try { chargeWt = note.GetChargeWt(); } catch { chargeWt = ud != null ? ud.ChargeWt : 0; }

            var u = new UnitSnapshot
            {
                SlotIndex = slotIndex >= 0 ? slotIndex : note.LaneId,
                LaneId = note.LaneId,
                IsPlayer = isPlayer,
                UnitId = ud != null ? ud.Id : 0,
                Name = ud != null ? (!string.IsNullOrEmpty(ud.CharacterName) ? ud.CharacterName : (ud.UnitName ?? $"Unit#{ud.Id}")) : $"Lane#{note.LaneId}",
                AttrType = ud != null ? ud.AttrType : 0,
                Role = ud != null ? ud.Role : 0,
                AttackKind = ud != null ? ud.AttackKind : 0,
                Hp = note.CurrentHP,
                MaxHp = note.MaxHP,
                BaseAtk = baseAtk,
                BattleAtk = battleAtk,
                Critical = crit,
                Weight = weight,
                BaseExRate = baseExRate,
                CtPos = note.GetNoteCount,
                PrevCtPos = note.PrevNoteCount,
                RawCtField = note.CT,
                MinWt = minWt,
                MaxWt = maxWt,
                ChargeWt = chargeWt,
                IsDead = note.isDead,
                IsArrive = note.isArrive,
                IsCharge = note.isCharge,
                IsSuperCharge = note.isSuperCharge,
                IsStun = note.isStun,
                StunWt = note.StunWT,
                StunCount = note.StunCount,
                NormalStunCount = note.NormalStunCount,
                IsUnison = note.isUnison,
                IsRumble = note.isRumble,
                IsBoss = note.isBoss,
                SkillCoolTime1 = note.SkillCoolTime1,
                SkillCoolTime2 = note.SkillCoolTime2,
                ExplosionLv = SafeReadExplosionLv(note),
            };
            ReadGenericSpecificGauge(note, u);

            u.Buffs = ReadBuffs(note);
            return u;
        }
        catch (Exception ex)
        {
            Output.RuntimeLog.Warn("ReadUnit", ex.Message);
            return null;
        }
    }

    private static int SafeReadExplosionLv(TSKBattleNote note)
    {
        try { return note.explosionLv; }
        catch { return 0; }
    }

    private static void ReadGenericSpecificGauge(TSKBattleNote note, UnitSnapshot u)
    {
        try
        {
            var sd = note.SpecificSkillData;
            if (sd == null) return;
            u.IsAwakening = sd.isAwakening || sd.isNowAwakening;
            u.SpecGaugeNow = sd.NowGauge;
            u.SpecGaugeMax = sd.MaxGauge;
        }
        catch { }
    }

    public static List<BuffSnapshot> ReadBuffs(TSKBattleNote note)
    {
        var list = new List<BuffSnapshot>();
        if (GameRef.IsNull(note)) return list;
        try
        {
            var effects = note.SkillEffectList;
            if (effects == null) return list;
            for (int i = 0; i < effects.Count; i++)
            {
                var ef = effects[i];
                if (ef == null) continue;
                try
                {
                    if (ef.IsEffectSuppressed || ef.IsProhibited) continue;
                }
                catch { }
                int st = (int)ef.Type;
                var (label, cat) = BuffCatalogPolicy.DescribeSkillType(st);
                int srcId = 0;
                int casterExpLv = 0;
                try
                {
                    if (GameRef.IsAlive(ef.Note))
                    {
                        if (ef.Note.UnitData != null) srcId = ef.Note.UnitData.Id;
                        casterExpLv = ef.Note.explosionLv;
                    }
                }
                catch { }

                int v1 = ef.SkillValue1;
                int v2 = ef.SkillValue2;
                int v3 = 0;
                int gameEffVal = 0;
                try { v3 = ef.SkillValue3; } catch { }
                try { gameEffVal = ef.SkillEffectValue; } catch { }

                int matchCount = 0;
                if (gameEffVal <= 0 && (st == 426 || st == 30007 || st == 30052 || st == 30009))
                {
                    int mode = st == 30009 ? 2 : v2;
                    int bitmask = st == 30009 ? v2 : v3;
                    matchCount = CountMatchingPlayerAllies(mode, bitmask);
                }

                int effVal = BuffCatalogPolicy.ComputeDynamicEffectiveValue(
                    st, v1, v2, v3, gameEffVal, matchCount, casterExpLv);

                list.Add(new BuffSnapshot
                {
                    EffectId = ef.ID,
                    SkillType = st,
                    TypeName = label,
                    Category = cat,
                    Value1 = v1,
                    Value2 = v2,
                    Value3 = v3,
                    EffectiveValue = effVal,
                    RemainingCt = ef.Time,
                    MaxCt = ef.TimeMax,
                    TimeType = (int)ef.TimeType,
                    SourceUnitId = srcId,
                });
            }
        }
        catch { }
        return list;
    }

    private static int CountMatchingPlayerAllies(int mode, int bitmask)
    {
        try
        {
            var main = CurrentBattleMain;
            if (GameRef.IsNull(main) || main.playerNotes == null) return 1;
            int count = 0;
            for (int i = 0; i < main.playerNotes.Count; i++)
            {
                var pn = main.playerNotes[i];
                if (GameRef.IsNull(pn) || pn.isDead || pn.UnitData == null) continue;
                int attr = pn.UnitData.AttrType;
                int camp = pn.UnitData.Camp;
                List<int> subRaces = null;
                try
                {
                    var pEffs = pn.SkillEffectList;
                    if (pEffs != null)
                    {
                        for (int j = 0; j < pEffs.Count; j++)
                        {
                            var pe = pEffs[j];
                            if (pe != null && (int)pe.Type == 377 && pe.SkillValue1 > 0) // SubRace
                            {
                                subRaces ??= new List<int>(2);
                                subRaces.Add(pe.SkillValue1);
                            }
                        }
                    }
                }
                catch { }
                if (BuffCatalogPolicy.UnitMatchesBitmask(mode, bitmask, attr, camp, subRaces))
                    count++;
            }
            return count > 0 ? count : 1;
        }
        catch
        {
            return 1;
        }
    }

    public static bool IsPlayerNote(TSKBattleNote note)
    {
        if (GameRef.IsNull(note)) return false;
        try
        {
            var team = note.Team;
            if (GameRef.IsAlive(team)) return team.Type == TSKBattleTeam.TeamType.Player;
        }
        catch { }
        return false;
    }

    public static int FindSlotIndex(TSKBattleNote note)
    {
        if (GameRef.IsNull(note)) return -1;
        try
        {
            var team = note.Team;
            if (GameRef.IsAlive(team) && team.NoteList != null)
            {
                for (int i = 0; i < team.NoteList.Count; i++)
                {
                    if (GameRef.Same(team.NoteList[i], note)) return i;
                }
            }
            return note.LaneId;
        }
        catch { return -1; }
    }

    public static bool HasOverRushBuff(IReadOnlyList<BuffSnapshot> buffs)
    {
        if (buffs == null) return false;
        for (int i = 0; i < buffs.Count; i++)
        {
            if (buffs[i].SkillType == 30043) return true;
        }
        return false;
    }
}
