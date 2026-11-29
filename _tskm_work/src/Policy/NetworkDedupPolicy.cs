using System;
using System.Collections.Generic;

namespace TskAnalyzer.Policy;

/// <summary>
/// Pure API capture deduplication policy.
/// Uses (apiName, payloadHash) with short 300ms burst filtering for battle-state APIs
/// (to collapse the 4x ~2ms XOR FormatData calls without dropping rapid retry clicks)
/// and 1500ms dedup for idempotent read APIs (unit/list, warehouse/list, etc.).
/// </summary>
public sealed class NetworkDedupPolicy
{
    public const long BattleApiWindowMs = 300;
    public const long ReadApiWindowMs = 1500;
    private const int MaxTrackedEntries = 128;

    private readonly object _lock = new object();
    private readonly Dictionary<string, long> _lastSeenMs = new Dictionary<string, long>();

    public static bool IsBattleStateApi(string apiName)
    {
        if (string.IsNullOrEmpty(apiName)) return false;
        string s = apiName.ToLowerInvariant();
        return s.Contains("battlestart")
            || s.Contains("battleend")
            || s.Contains("battle/start")
            || s.Contains("battle/end")
            || s.Contains("battle/retire")
            || s.Contains("battle/giveup")
            || s.Contains("battleretire");
    }

    public static long WindowMsFor(string apiName)
    {
        return IsBattleStateApi(apiName) ? BattleApiWindowMs : ReadApiWindowMs;
    }

    public static ulong ComputePayloadHash(string payload)
    {
        if (string.IsNullOrEmpty(payload)) return 0UL;
        // 64-bit FNV-1a over UTF-16 chars (fast, zero-alloc)
        ulong hash = 14695981039346656037UL;
        for (int i = 0; i < payload.Length; i++)
        {
            hash ^= payload[i];
            hash *= 1099511628211UL;
        }
        return hash;
    }

    /// <summary>
    /// Returns true if the (apiName, payload) event should be recorded at timestamp nowMs.
    /// </summary>
    public bool ShouldAccept(string apiName, string payload, long nowMs)
    {
        if (string.IsNullOrEmpty(apiName) || string.IsNullOrEmpty(payload)) return false;
        ulong hash = ComputePayloadHash(payload);
        string key = $"{apiName}:{payload.Length}:{hash:X16}";
        long window = WindowMsFor(apiName);

        lock (_lock)
        {
            if (_lastSeenMs.TryGetValue(key, out long prevMs))
            {
                long delta = nowMs - prevMs;
                if (delta >= 0 && delta < window)
                {
                    return false;
                }
            }

            if (_lastSeenMs.Count >= MaxTrackedEntries)
            {
                EvictStaleLocked(nowMs);
            }

            _lastSeenMs[key] = nowMs;
            return true;
        }
    }

    public void Reset()
    {
        lock (_lock) _lastSeenMs.Clear();
    }

    private void EvictStaleLocked(long nowMs)
    {
        var stale = new List<string>();
        foreach (var kv in _lastSeenMs)
        {
            if (nowMs - kv.Value > ReadApiWindowMs * 4)
            {
                stale.Add(kv.Key);
            }
        }
        foreach (var k in stale) _lastSeenMs.Remove(k);
        if (_lastSeenMs.Count >= MaxTrackedEntries)
        {
            _lastSeenMs.Clear();
        }
    }
}
