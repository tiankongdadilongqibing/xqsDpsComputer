using System;
using System.Collections.Generic;
using System.Linq;
using TskAnalyzer.Model;
using TskAnalyzer.Policy;

namespace TskAnalyzer.Runtime;

/// <summary>
/// Pure C# battle session state manager (no Unity/IL2CPP dependencies -- directly unit-tested
/// by BehaviorTests). Receives read-only DTOs from Hooks, updates aggregates, computes
/// reconciliation, and bumps Version so the uGUI overlay only refreshes when state changed.
/// </summary>
public sealed class BattleSessionStore
{
    public const int MaxRecentSegments = 128;

    private readonly object _lock = new object();
    private readonly BattleRefAllocator _refAlloc;
    private readonly List<string> _degradedHooks = new List<string>();
    private readonly List<DamageSegmentRecord> _segments = new List<DamageSegmentRecord>();
    private readonly List<ActionCommitRecord> _actions = new List<ActionCommitRecord>();
    private readonly Dictionary<string, UnitAggregateStats> _unitStats = new Dictionary<string, UnitAggregateStats>();

    private string _currentBattleRef = "";
    private string _stageName = "";
    private bool _inBattle;
    private BattleStartInfo _startInfo;
    private TickSnapshot _latestTick;
    private BattleSummaryInfo _lastSummary;
    private int _segmentSeq;
    private int _actionSeq;
    private int _exDeltaSeq;
    private int _version;

    private long _enemyInitialHp;
    private long _enemyLastHp;
    private long _enemyTotalHealed;
    private long _enemyBarrierAbsorbed;
    private long _playerInitialHp;
    private long _playerLastHp;
    private long _playerTotalHealed;
    private long _maxSingleHit;
    private long _currentTurnDamage;
    private int _currentTurnCt = -1;
    private long _maxTurnDamage;
    private int _maxRush;
    private int _unisonCount;
    private int _rumbleWinCount;
    private int _chargeCount;
    private int _sisterSkillCount;
    private long _overkillDamage;
    private int _hookAnomalyCount;
    private int _totalExGained;
    private int _totalExSpent;
    private int _totalExOverflow;
    private int _exOverflowCount;
    private string _liveAdvisorHint = "";
    private readonly Dictionary<string, int> _hookHits = new Dictionary<string, int>();
    private Action<string, string> _jsonlSink; // (battleRef, jsonLine)

    public BattleSessionStore(BattleRefAllocator allocator = null, Action<string, string> jsonlSink = null)
    {
        _refAlloc = allocator ?? BattleRefAllocator.CreateDefault();
        _jsonlSink = jsonlSink;
    }

    public void SetJsonlSink(Action<string, string> sink)
    {
        lock (_lock) _jsonlSink = sink;
    }

    public int Version
    {
        get { lock (_lock) return _version; }
    }

    public string CurrentBattleRef
    {
        get { lock (_lock) return _currentBattleRef; }
    }

    public bool InBattle
    {
        get { lock (_lock) return _inBattle; }
    }

    public bool HasActivity
    {
        get
        {
            lock (_lock)
            {
                return _segments.Count > 0 || _actions.Count > 0 || (_latestTick != null && _latestTick.Ct > 0);
            }
        }
    }

    public int HookAnomalyCount
    {
        get { lock (_lock) return _hookAnomalyCount; }
    }

    public string LiveAdvisorHint
    {
        get { lock (_lock) return _liveAdvisorHint; }
    }

    public void SetLiveAdvisorHint(string hint)
    {
        string normalized = hint ?? "";
        lock (_lock)
        {
            if (_liveAdvisorHint == normalized) return;
            _liveAdvisorHint = normalized;
            _version++;
        }
    }

    public void RecordHookAnomaly(string hookName, string detail)
    {
        lock (_lock)
        {
            _hookAnomalyCount++;
            _hookHits.TryGetValue("anomaly", out int c);
            _hookHits["anomaly"] = c + 1;
            _version++;
        }
    }

    public void RecordHookHit(string key)
    {
        if (string.IsNullOrEmpty(key)) return;
        lock (_lock)
        {
            _hookHits.TryGetValue(key, out int c);
            _hookHits[key] = c + 1;
        }
    }

    public string FormatHeartbeat()
    {
        lock (_lock)
        {
            if (_hookHits.Count == 0) return "none";
            return string.Join(" ", _hookHits.OrderBy(k => k.Key).Select(kv => $"{kv.Key}={kv.Value}"));
        }
    }

    public void UpdateTimeLimitCt(int limitCt)
    {
        if (limitCt <= 0) return;
        lock (_lock)
        {
            if (!_inBattle || _startInfo == null) return;
            if (_startInfo.TimeLimitCt != limitCt)
            {
                _startInfo.TimeLimitCt = limitCt;
                EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeBattleStart(_startInfo));
                _version++;
            }
        }
    }

    public void RegisterDegradedHook(string reason)
    {
        if (string.IsNullOrWhiteSpace(reason)) return;
        lock (_lock)
        {
            if (!_degradedHooks.Contains(reason))
            {
                _degradedHooks.Add(reason);
                _version++;
            }
        }
    }

    public string BeginBattle(BattleStartInfo info)
    {
        lock (_lock)
        {
            // If a previous battle was still open (e.g. sudden retry or disconnect), close it cleanly as RETRY
            if (_inBattle && !string.IsNullOrEmpty(_currentBattleRef))
            {
                FinalizeLocked("RETRY", 0, 0, 0);
            }

            string bref = string.IsNullOrEmpty(info.BattleRef) ? _refAlloc.Next() : info.BattleRef;
            info.BattleRef = bref;

            _currentBattleRef = bref;
            _stageName = !string.IsNullOrEmpty(info.StageName) ? info.StageName : info.QuestName;
            _inBattle = true;
            _startInfo = info;
            _latestTick = null;
            _segments.Clear();
            _actions.Clear();
            _unitStats.Clear();
            _hookHits.Clear();
            _segmentSeq = 0;
            _actionSeq = 0;
            _exDeltaSeq = 0;

            _enemyInitialHp = info.EnemyTeamMaxHp;
            _enemyLastHp = info.EnemyTeamMaxHp;
            _enemyTotalHealed = 0;
            _enemyBarrierAbsorbed = 0;
            _playerInitialHp = info.PlayerTeamMaxHp;
            _playerLastHp = info.PlayerTeamMaxHp;
            _playerTotalHealed = 0;
            _maxSingleHit = 0;
            _currentTurnDamage = 0;
            _currentTurnCt = -1;
            _maxTurnDamage = 0;
            _maxRush = 0;
            _unisonCount = 0;
            _rumbleWinCount = 0;
            _chargeCount = 0;
            _sisterSkillCount = 0;
            _overkillDamage = 0;
            _hookAnomalyCount = 0;
            _totalExGained = 0;
            _totalExSpent = 0;
            _totalExOverflow = 0;
            _exOverflowCount = 0;
            _liveAdvisorHint = "";

            EmitLocked(bref, Output.JsonlSerializer.SerializeBattleStart(info));
            _version++;
            return bref;
        }
    }

    public void RecordRocketStart(int qteTimingEnum)
    {
        lock (_lock)
        {
            if (!_inBattle || _startInfo == null) return;
            _startInfo.RocketStart = CtTimelinePolicy.RocketStartLabel(qteTimingEnum);
            _startInfo.RocketStartAdvance = CtTimelinePolicy.RocketStartAdvance(qteTimingEnum);
            EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeBattleStart(_startInfo));
            _version++;
        }
    }

    public void RecordTickSnapshot(TickSnapshot snap, bool emitJsonl = true)
    {
        if (snap == null) return;
        lock (_lock)
        {
            if (!_inBattle) return;

            if (_enemyInitialHp <= 0 && snap.EnemyTeam.MaxHp > 0)
            {
                _enemyInitialHp = snap.EnemyTeam.MaxHp;
                _enemyLastHp = snap.EnemyTeam.Hp;
            }
            else if (snap.EnemyTeam.Hp > _enemyLastHp && _enemyLastHp > 0)
            {
                _enemyTotalHealed += (snap.EnemyTeam.Hp - _enemyLastHp);
            }
            if (snap.EnemyTeam.Hp >= 0) _enemyLastHp = snap.EnemyTeam.Hp;

            if (_playerInitialHp <= 0 && snap.PlayerTeam.MaxHp > 0)
            {
                _playerInitialHp = snap.PlayerTeam.MaxHp;
                _playerLastHp = snap.PlayerTeam.Hp;
            }
            else if (snap.PlayerTeam.Hp > _playerLastHp && _playerLastHp > 0)
            {
                _playerTotalHealed += (snap.PlayerTeam.Hp - _playerLastHp);
            }
            if (snap.PlayerTeam.Hp >= 0) _playerLastHp = snap.PlayerTeam.Hp;

            if (snap.PlayerTeam.RushCount > _maxRush) _maxRush = snap.PlayerTeam.RushCount;

            bool changed = emitJsonl || !TickSnapshotVisuallyEqual(_latestTick, snap);
            _latestTick = snap;
            if (emitJsonl)
            {
                EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeTickSnapshot(_currentBattleRef, snap));
            }
            if (changed)
            {
                _version++;
            }
        }
    }

    private static bool TickSnapshotVisuallyEqual(TickSnapshot a, TickSnapshot b)
    {
        if (ReferenceEquals(a, b)) return true;
        if (a == null || b == null) return false;
        if (a.Ct != b.Ct || a.MaxCt != b.MaxCt || a.Wave != b.Wave || a.OverRushCap != b.OverRushCap) return false;
        if (!TeamSnapshotEqual(a.PlayerTeam, b.PlayerTeam)) return false;
        if (!TeamSnapshotEqual(a.EnemyTeam, b.EnemyTeam)) return false;

        int ucA = a.Units?.Count ?? 0;
        int ucB = b.Units?.Count ?? 0;
        if (ucA != ucB) return false;
        for (int i = 0; i < ucA; i++)
        {
            var ua = a.Units[i];
            var ub = b.Units[i];
            if (ua.IsPlayer != ub.IsPlayer || ua.SlotIndex != ub.SlotIndex || ua.UnitId != ub.UnitId
                || ua.CtPos != ub.CtPos || ua.Hp != ub.Hp || ua.BattleAtk != ub.BattleAtk
                || ua.BaseExRate != ub.BaseExRate || ua.IsCharge != ub.IsCharge
                || ua.IsStun != ub.IsStun || ua.StunWt != ub.StunWt || ua.StunCount != ub.StunCount
                || ua.IsDead != ub.IsDead)
            {
                return false;
            }
            int bcA = ua.Buffs?.Count ?? 0;
            int bcB = ub.Buffs?.Count ?? 0;
            if (bcA != bcB) return false;
            for (int j = 0; j < bcA; j++)
            {
                var ba = ua.Buffs[j];
                var bb = ub.Buffs[j];
                if (ba.SkillType != bb.SkillType || ba.Value1 != bb.Value1 || ba.EffectiveValue != bb.EffectiveValue || ba.RemainingCt != bb.RemainingCt)
                    return false;
            }
        }
        return true;
    }

    private static bool TeamSnapshotEqual(TeamSnapshot a, TeamSnapshot b)
    {
        if (ReferenceEquals(a, b)) return true;
        if (a == null || b == null) return false;
        return a.Hp == b.Hp && a.MaxHp == b.MaxHp && a.BarrierHp == b.BarrierHp
            && a.ExGauge == b.ExGauge && a.MaxExGauge == b.MaxExGauge
            && a.RushCount == b.RushCount
            && a.WeakIsWarning == b.WeakIsWarning && a.WeakGaugeValue == b.WeakGaugeValue;
    }

    public void RecordExDelta(ExDeltaRecord rec)
    {
        if (rec == null) return;
        lock (_lock)
        {
            if (!_inBattle) return;
            rec.Seq = ++_exDeltaSeq;
            if (rec.IsPlayer)
            {
                if (rec.Delta > 0)
                {
                    _totalExGained += rec.Delta;
                    if (rec.Overflow > 0)
                    {
                        _totalExOverflow += rec.Overflow;
                        _exOverflowCount++;
                    }
                }
                else if (rec.Delta < 0)
                {
                    _totalExSpent += -rec.Delta;
                }
            }
            EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeExDelta(_currentBattleRef, rec));
            if (rec.IsPlayer && rec.Overflow > 0)
            {
                _version++;
            }
        }
    }

    public void RecordActionCommit(ActionCommitRecord action)
    {
        if (action == null) return;
        lock (_lock)
        {
            if (!_inBattle) return;
            action.Seq = ++_actionSeq;
            _actions.Add(action);

            if (action.CommandKind == "Charge") _chargeCount++;
            else if (action.CommandKind == "Unison") _unisonCount++;
            else if (action.CommandKind == "Sister") _sisterSkillCount++;

            if (action.ActorSlots != null && action.ActorSlots.Count >= 2 && action.CommandKind == "Attack")
                _unisonCount++;

            if (action.IsPlayer && (action.ActorUnitId != 0 || !string.IsNullOrEmpty(action.ActorName)))
            {
                var st = GetOrCreateUnitStatsLocked(true, action.LeaderSlot, action.ActorUnitId, action.ActorName);
                st.ActionCount++;
                if (action.CommandKind == "Charge") st.ChargeCount++;
                else if (action.ExSkillIndex == 1) st.Ex1Count++;
                else if (action.ExSkillIndex == 2) st.Ex2Count++;
            }

            EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeActionCommit(_currentBattleRef, action));
            _version++;
        }
    }

    public void RecordSampledReturnCt(int unitSlot, int sampledBaseCt, int finalReturnCt)
    {
        lock (_lock)
        {
            if (!_inBattle || _actions.Count == 0) return;
            ActionCommitRecord last = null;
            for (int i = _actions.Count - 1; i >= 0; i--)
            {
                if (_actions[i].IsPlayer) { last = _actions[i]; break; }
            }
            if (last == null) return;
            last.SampledBaseCt.Add(sampledBaseCt);
            last.ReturnCt.Add(finalReturnCt);
            // Emit updated action record with sampled baseCT for deterministic offline replay
            EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeActionCommit(_currentBattleRef, last));
            _version++;
        }
    }

    public void RecordDamageSegment(DamageSegmentRecord seg)
    {
        if (seg == null) return;
        lock (_lock)
        {
            if (!_inBattle) return;
            seg.Seq = ++_segmentSeq;
            ReconcilePolicy.EvaluateSegment(seg);
            _segments.Add(seg);

            if (seg.AttackerIsPlayer)
            {
                if (seg.Damage > _maxSingleHit) _maxSingleHit = seg.Damage;
                if (seg.Ct == _currentTurnCt)
                {
                    _currentTurnDamage += seg.Damage;
                }
                else
                {
                    _currentTurnCt = seg.Ct;
                    _currentTurnDamage = seg.Damage;
                }
                if (_currentTurnDamage > _maxTurnDamage) _maxTurnDamage = _currentTurnDamage;
                if (seg.RushCount > _maxRush) _maxRush = seg.RushCount;

                if (seg.TargetBarrierBefore > seg.TargetBarrierAfter)
                {
                    _enemyBarrierAbsorbed += (seg.TargetBarrierBefore - seg.TargetBarrierAfter);
                }
                if (seg.TargetTeamHpBefore > 0 && seg.Damage > seg.TargetTeamHpBefore)
                {
                    long ok = seg.Damage - seg.TargetTeamHpBefore;
                    if (ok > _overkillDamage) _overkillDamage = ok;
                }
            }

            var st = GetOrCreateUnitStatsLocked(seg.AttackerIsPlayer, seg.AttackerSlot, seg.AttackerUnitId, seg.AttackerName);
            st.TotalDamage += seg.Damage;
            st.HitCount++;
            if (seg.IsCritical) st.CritCount++;
            if (seg.Damage > st.MaxHit) st.MaxHit = seg.Damage;

            EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeDamageSegment(_currentBattleRef, seg));
            _version++;
        }
    }

    public void RecordApiSync(string endpoint, string rawJson)
    {
        if (string.IsNullOrEmpty(rawJson)) return;
        lock (_lock)
        {
            string bref = _inBattle ? _currentBattleRef : "global_api_sync";
            EmitLocked(bref, Output.JsonlSerializer.SerializeApiSync(endpoint, rawJson, _inBattle ? _currentBattleRef : ""));
        }
    }

    public BattleSummaryInfo EndBattle(string result, long officialMaxTurnDmg = 0, long officialOverkill = 0, int officialMaxRush = 0, int officialRumbleWins = 0)
    {
        lock (_lock)
        {
            if (!_inBattle) return _lastSummary;
            return FinalizeLocked(result, officialMaxTurnDmg, officialOverkill, officialMaxRush, officialRumbleWins);
        }
    }

    public (string BattleRef, string StageName, bool InBattle, TickSnapshot Snap, List<UnitAggregateStats> Stats, List<DamageSegmentRecord> Recent, BattleSummaryInfo Summary, List<string> Degraded)
        GetUiSnapshot()
    {
        lock (_lock)
        {
            var stats = _unitStats.Values.ToList();
            int start = Math.Max(0, _segments.Count - MaxRecentSegments);
            var recent = _segments.GetRange(start, _segments.Count - start);
            var summary = _inBattle ? BuildCurrentSummaryLocked("IN_PROGRESS", 0, 0, 0, 0) : _lastSummary;
            return (_currentBattleRef, _stageName, _inBattle, _latestTick, stats, recent, summary, new List<string>(_degradedHooks));
        }
    }

    private BattleSummaryInfo FinalizeLocked(string result, long officialMaxTurnDmg, long officialOverkill, int officialMaxRush, int officialRumbleWins = 0)
    {
        var summary = BuildCurrentSummaryLocked(result, officialMaxTurnDmg, officialOverkill, officialMaxRush, officialRumbleWins);
        EmitLocked(_currentBattleRef, Output.JsonlSerializer.SerializeBattleSummary(summary));
        _lastSummary = summary;
        _inBattle = false;
        _version++;
        return summary;
    }

    private BattleSummaryInfo BuildCurrentSummaryLocked(string result, long officialMaxTurnDmg, long officialOverkill, int officialMaxRush, int officialRumbleWins)
    {
        var rec = ReconcilePolicy.Summarize(
            _segments,
            _enemyInitialHp,
            _enemyLastHp,
            _enemyTotalHealed,
            _enemyBarrierAbsorbed,
            _playerInitialHp,
            _playerLastHp,
            _playerTotalHealed);

        int endCt = _latestTick?.Ct ?? 0;
        int maxCt = _latestTick?.MaxCt ?? (_startInfo?.TimeLimitCt ?? 180);
        long maxTurn = Math.Max(_maxTurnDamage, officialMaxTurnDmg);
        long overkill = Math.Max(_overkillDamage, officialOverkill);
        int maxRush = Math.Max(_maxRush, officialMaxRush);
        int rumbleWins = Math.Max(_rumbleWinCount, officialRumbleWins);

        long scoreBaseMaxDmg = Math.Max(_maxSingleHit, maxTurn);
        return new BattleSummaryInfo
        {
            BattleRef = _currentBattleRef,
            Result = result,
            EndCt = endCt,
            MaxCt = maxCt,
            RemainingCt = Math.Max(0, maxCt - endCt),
            Wave = _latestTick?.Wave ?? 1,
            MaxRush = maxRush,
            MaxTurnDamage = maxTurn,
            MaxSingleHitDamage = _maxSingleHit,
            OverkillDamage = overkill,
            TotalPlayerDamage = rec.TotalLoggedPlayerDamage,
            TotalEnemyDamage = rec.TotalLoggedEnemyDamage,
            TotalWarMaxDamageScore = DamageFormulaPolicy.ComputeTotalWarMaxDamageScore(scoreBaseMaxDmg),
            TotalWarOverkillScore = DamageFormulaPolicy.ComputeTotalWarOverkillScore(overkill),
            ActionCount = _actions.Count,
            UnisonCount = _unisonCount,
            RumbleWinCount = rumbleWins,
            ChargeCount = _chargeCount,
            SisterSkillCount = _sisterSkillCount,
            TotalExGained = _totalExGained,
            TotalExSpent = _totalExSpent,
            TotalExOverflow = _totalExOverflow,
            ExOverflowCount = _exOverflowCount,
            Reconcile = rec,
            DegradedHooks = new List<string>(_degradedHooks),
        };
    }

    private UnitAggregateStats GetOrCreateUnitStatsLocked(bool isPlayer, int slot, int unitId, string name)
    {
        string key = $"{(isPlayer ? "P" : "E")}:{slot}:{unitId}";
        if (!_unitStats.TryGetValue(key, out var st))
        {
            st = new UnitAggregateStats
            {
                IsPlayer = isPlayer,
                SlotIndex = slot,
                UnitId = unitId,
                Name = string.IsNullOrEmpty(name) ? $"Unit#{unitId}" : name,
            };
            _unitStats[key] = st;
        }
        else if (!string.IsNullOrEmpty(name) && st.Name.StartsWith("Unit#"))
        {
            st.Name = name;
        }
        return st;
    }

    private void EmitLocked(string battleRef, string line)
    {
        try { _jsonlSink?.Invoke(battleRef, line); }
        catch { }
    }
}
