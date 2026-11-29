using System;

namespace TskAnalyzer.Model;

/// <summary>
/// Stable battle identifier matching the DpsMeter BattleRef convention:
///   B-{launchNs}-{seq:D4}
/// Pure C#, injectable time/random for deterministic unit testing.
/// </summary>
public sealed class BattleRefAllocator
{
    public string LaunchNamespace { get; }
    private int _seq;

    public BattleRefAllocator(string launchNamespace)
    {
        LaunchNamespace = string.IsNullOrWhiteSpace(launchNamespace) ? "000000" : launchNamespace;
    }

    public static BattleRefAllocator CreateDefault()
    {
        var now = DateTime.Now;
        var ns = now.ToString("yyMMdd-HHmmss");
        return new BattleRefAllocator(ns);
    }

    public string Next()
    {
        _seq++;
        return $"B-{LaunchNamespace}-{_seq:D4}";
    }

    public int CurrentSequence => _seq;
}
