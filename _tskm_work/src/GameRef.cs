using UnityEngine;

namespace TskAnalyzer;

/// <summary>
/// Safe Unity/IL2CPP object helpers.
/// IMPORTANT: IsNull / IsAlive / Same are ONLY valid for UnityEngine.Object subclasses
/// (MonoBehaviour, GameObject, Canvas, Font, TSKBattleMain, TSKBattleNote, TSKBattleTeam, ...).
/// For plain IL2CPP objects (TSKBattleUnit, TSKBattleSkillData, TSKBattleSisterUnit, ...),
/// use plain C# `x == null`.
/// </summary>
public static class GameRef
{
    public static bool IsNull(object o)
    {
        if (o == null) return true;
        if (o is UnityEngine.Object uo) return uo == null;
        return false;
    }

    public static bool IsAlive(object o)
    {
        return !IsNull(o);
    }

    public static bool Same(object a, object b)
    {
        if (a == null && b == null) return true;
        if (a is UnityEngine.Object ua && b is UnityEngine.Object ub) return ua == ub;
        return ReferenceEquals(a, b);
    }
}
