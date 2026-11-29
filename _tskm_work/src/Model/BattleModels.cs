using System.Collections.Generic;

namespace TskAnalyzer.Model;

public sealed class BuffSnapshot
{
    public int EffectId;
    public int SkillType;
    public string TypeName = "";
    public string Category = "";
    public int Value1;
    public int Value2;
    public int Value3;
    public int EffectiveValue; // Live evaluated value (e.g. DmgUpAllyRateBit v1*matchingAllies, DmgUpExplosionLv min(v3,v1+v2*lv))
    public int RemainingCt;
    public int MaxCt;
    public int TimeType;
    public int SourceUnitId;
}

public sealed class UnitSnapshot
{
    public int SlotIndex;
    public int LaneId;
    public bool IsPlayer;
    public int UnitId;
    public string Name = "";
    public int AttrType;
    public int Role;
    public int AttackKind;
    public long Hp;
    public long MaxHp;
    public int BaseAtk;
    public int BattleAtk;
    public int Critical;
    public int Weight;
    public int BaseExRate;
    public int CtPos;
    public int PrevCtPos;
    public int RawCtField;
    public int MinWt;
    public int MaxWt;
    public int ChargeWt;
    public bool IsDead;
    public bool IsArrive;
    public bool IsCharge;
    public bool IsSuperCharge;
    public bool IsStun;
    public int StunWt;
    public int StunCount;
    public int NormalStunCount;
    public bool IsUnison;
    public bool IsRumble;
    public bool IsBoss;
    public int SkillCoolTime1;
    public int SkillCoolTime2;
    public bool IsAwakening;
    public int SpecGaugeNow;
    public int SpecGaugeMax;
    public int ExplosionLv;
    public List<BuffSnapshot> Buffs = new List<BuffSnapshot>();
}

public sealed class SisterSnapshot
{
    public int SlotIndex;
    public int UnitId;
    public string Name = "";
    public int GaugeNow;
    public int GaugeMax;
    public int UsesCount;
}

public sealed class TeamSnapshot
{
    public long Hp;
    public long MaxHp;
    public int ExGauge;
    public int MaxExGauge;
    public int StunGauge;
    public int MaxStunGauge;
    public int RushCount;
    public int BarrierHp;
    public int BarrierType;
    public long BarrierValue;
    public int BarrierRemCt;
    public long OverHealValue;
    public long TotalReceivedDamage;
    public long WeakGaugeValue;
    public bool WeakIsWarning;
    public bool WeakIsBreak;
}

public sealed class TickSnapshot
{
    public int Ct;
    public int MaxCt;
    public int Wave;
    public string Phase = "";
    public int OverRushCap = 101;
    public TeamSnapshot PlayerTeam = new TeamSnapshot();
    public TeamSnapshot EnemyTeam = new TeamSnapshot();
    public List<UnitSnapshot> Units = new List<UnitSnapshot>();
    public List<SisterSnapshot> Sisters = new List<SisterSnapshot>();
}

public sealed class AvailableExOption
{
    public int SlotIndex;
    public int UnitId;
    public string UnitName = "";
    public int ExIndex; // 1=EX1, 2=EX2
    public int SkillId;
    public string SkillName = "";
    public int ActualCost;
    public int CoolTime;
    public bool IsSpecific;
}

public sealed class ExDeltaRecord
{
    public int Seq;
    public int Ct;
    public int Wave;
    public bool IsPlayer;
    public int Before;
    public int Delta;
    public int After;
    public int MaxGauge;
    public int Overflow;
    public bool IsDrain;
}

public sealed class ActionCommitRecord
{
    public int Seq;
    public int Ct;
    public int Wave;
    public bool IsPlayer = true;
    public string CommandKind = ""; // Attack | Charge | Unison | Ex1 | Ex2 | Sister | EnemyDeploy
    public int LeaderSlot;
    public int TargetSlot;
    public int ExSkillIndex; // 0=normal, 1=EX1, 2=EX2
    public int SkillId;
    public int ActualExCost;
    public bool IsSpecificForm;
    public int ActorUnitId;
    public string ActorName = "";
    public List<int> ActorSlots = new List<int>();
    public List<int> SampledBaseCt = new List<int>();
    public List<int> ReturnCt = new List<int>();
    public List<AvailableExOption> AvailableExOptions = new List<AvailableExOption>();
    public int PlayerExBefore;
    public int RushBefore;
}

public sealed class DamageBrackets
{
    public double A_SkillRate = 1.0;
    public double B_CritMult = 1.0;
    public double C_AttrMult = 1.0;
    public double D_StunMult = 1.0;
    public double E_DmgTakenMult = 1.0;
    public double F_NamedDebuffMult = 1.0;
    public double G_RushMult = 1.0;
    public double H_BoostMult = 1.0;
    public double I_DamageCutMult = 1.0;

    public double Product()
    {
        return A_SkillRate * B_CritMult * C_AttrMult * D_StunMult *
               E_DmgTakenMult * F_NamedDebuffMult * G_RushMult *
               H_BoostMult * I_DamageCutMult;
    }
}

public sealed class DamageSegmentRecord
{
    public int Seq;
    public int Ct;
    public int Wave;
    public string HitKind = ""; // Normal | Skill | Unison | Rumble
    public bool AttackerIsPlayer;
    public int AttackerSlot;
    public int AttackerUnitId;
    public string AttackerName = "";
    public int TargetSlot;
    public int TargetUnitId;
    public string TargetName = "";
    public long Damage;
    public long RawRate;
    public bool IsCritical;
    public int Compatibility; // 0=None, 1=Weak, 2=Resist
    public int BattleAtk;
    public int RushCount;
    public int OverRushCap = 101;
    public bool TargetStunned;
    public long TargetTeamHpBefore;
    public long TargetTeamHpAfter;
    public int TargetBarrierBefore;
    public int TargetBarrierAfter;
    public double TheoreticalDamage;
    public double EstimatedRoll;
    public double RelativeError;
    public DamageBrackets Brackets = new DamageBrackets();
}

public sealed class UnitInitialInfo
{
    public int SlotIndex;
    public bool IsPlayer;
    public string UnitKey = "";
    public int UnitId;
    public string Name = "";
    public int AttrType;
    public int Camp;
    public int Role;
    public int AttackKind;
    public int Hp;
    public int Attack;
    public int Critical;
    public int MinWt;
    public int MaxWt;
    public int InitMinWt;
    public int InitMaxWt;
    public int ChargeWt;
    public int Weight;
    public int InitExGauge;
    public int ExGaugeRate;
    public int InitSisterGauge;
    public int DownRecoveryTime;
    public List<SkillInitialInfo> Skills = new List<SkillInitialInfo>();
}

public sealed class SkillInitialInfo
{
    public int SkillId;
    public int SpecialSkillId;
    public int SkillDataType;
    public string Name = "";
    public int CostEx;
    public int CoolTime;
    public int Lv;
    public List<SkillEffectInitialInfo> Effects = new List<SkillEffectInitialInfo>();
}

public sealed class SkillEffectInitialInfo
{
    public int EffectType;
    public int Value1;
    public int Value2;
    public int Value3;
    public int Value4;
    public int Value5;
    public int Time;
    public int TimeType;
    public int TargetType;
    public int TargetValue;
    public int TargetValue2;
    public int TargetValue3;
    public int ApplyType;
    public int ApplyRate;
    public int ApplyValue1;
    public int ApplyValue2;
    public int ApplyValue3;
}

public sealed class WaveInitialInfo
{
    public int Wave;
    public bool IsBoss;
    public long EnemyTeamHp;
    public long EnemyTeamMaxHp;
    public int EnemyStunGauge;
    public List<string> EnemyUnitKeys = new List<string>();
}

public sealed class BattleStartInfo
{
    public string BattleRef = "";
    public string QuestName = "";
    public string StageName = "";
    public int BattleMode;
    public int TimeLimitCt;
    public int BoostSetting;
    public int BattleSeed;
    public string RocketStart = "UNKNOWN";
    public int RocketStartAdvance;
    public long PlayerTeamMaxHp;
    public long EnemyTeamMaxHp;
    public int PlayerInitEx;
    public int WaveCount;
    public List<UnitInitialInfo> Allies = new List<UnitInitialInfo>();
    public List<UnitInitialInfo> Enemies = new List<UnitInitialInfo>();
    public List<UnitInitialInfo> Sisters = new List<UnitInitialInfo>();
    public List<WaveInitialInfo> Waves = new List<WaveInitialInfo>();
}

public sealed class ReconcileSummary
{
    public int TotalSegments;
    public int ExactMatches;
    public int ApproxMatches;
    public int UnexplainedSegments;
    public double MaxRelativeError;
    public double MeanRelativeError;
    public long TotalLoggedPlayerDamage;
    public long EnemyTeamHpDrop;
    public long ResidualHp;
    public long TotalLoggedEnemyDamage;
    public long PlayerTeamHpDrop;
}

public sealed class BattleSummaryInfo
{
    public string BattleRef = "";
    public string Result = "UNKNOWN"; // WIN | LOSE | RETRY | TIMEOVER | RETIRE
    public int EndCt;
    public int MaxCt;
    public int RemainingCt;
    public int Wave;
    public int MaxRush;
    public long MaxTurnDamage;
    public long MaxSingleHitDamage;
    public long OverkillDamage;
    public long TotalPlayerDamage;
    public long TotalEnemyDamage;
    public double TotalWarMaxDamageScore;
    public double TotalWarOverkillScore;
    public int ActionCount;
    public int UnisonCount;
    public int RumbleWinCount;
    public int ChargeCount;
    public int SisterSkillCount;
    public int TotalExGained;
    public int TotalExSpent;
    public int TotalExOverflow;
    public int ExOverflowCount;
    public ReconcileSummary Reconcile = new ReconcileSummary();
    public List<string> DegradedHooks = new List<string>();
}

public sealed class UnitAggregateStats
{
    public int UnitId;
    public int SlotIndex;
    public bool IsPlayer;
    public string Name = "";
    public long TotalDamage;
    public long MaxHit;
    public int HitCount;
    public int CritCount;
    public int ActionCount;
    public int Ex1Count;
    public int Ex2Count;
    public int ChargeCount;
}
