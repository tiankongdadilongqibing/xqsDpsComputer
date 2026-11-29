using System.Collections.Generic;

namespace TskAnalyzer.Runtime;

/// <summary>
/// Captures pre-hit target state in HarmonyPrefix (HP, barrier, stun, rush, attacker BattleATK)
/// before SetDamageValue / SetSkillDamageValue / SetUnisonDamageValue mutates the target,
/// preventing post-settlement state drift. Pure C#, zero IL2CPP dependencies.
/// </summary>
public sealed class PreDamageSnapshot
{
    public long TargetTeamHpBefore;
    public int TargetBarrierBefore;
    public bool TargetStunnedBefore;
    public int RushBefore;
    public int OverRushCap = 101;
    public int AttackerBattleAtk;
    public double AttackerCritDmgPct;
    public double AttackerAdvDmgPct;
    public double AttackerStunDmgPct;
    public double TargetDmgTakenPct;
    public double TargetNamedDebuffPct;
    public double TargetDamageCutPct;
    public double EventBoostPct;
}

public static class AttackSnapshotBuffer
{
    private static readonly Stack<PreDamageSnapshot> Stack = new Stack<PreDamageSnapshot>(8);
    private static readonly object Lock = new object();

    public static void Push(PreDamageSnapshot snap)
    {
        lock (Lock)
        {
            if (Stack.Count >= 32) Stack.Clear();
            Stack.Push(snap);
        }
    }

    public static PreDamageSnapshot PopOrDefault()
    {
        lock (Lock)
        {
            return Stack.Count > 0 ? Stack.Pop() : new PreDamageSnapshot();
        }
    }

    public static void Clear()
    {
        lock (Lock) Stack.Clear();
    }
}
