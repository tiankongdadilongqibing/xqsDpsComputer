using System;
using System.Collections.Concurrent;
using System.IO;
using System.Text;
using System.Threading;

namespace TskAnalyzer.Output;

/// <summary>
/// Non-blocking incremental JSONL writer:
///   - Enqueue() is O(1) lock-free (zero Unity main-thread I/O latency)
///   - Background thread flushes incrementally to BepInEx/plugins/TskAnalyzer/logs/<battle_ref>.jsonl
///   - Survives mid-battle retries (リトライ) and game crashes without losing early timeline data.
/// </summary>
public sealed class AsyncJsonlWriter : IDisposable
{
    private readonly string _logDir;
    private readonly ConcurrentQueue<(string BattleRef, string Line)> _queue = new ConcurrentQueue<(string, string)>();
    private readonly AutoResetEvent _signal = new AutoResetEvent(false);
    private readonly Thread _worker;
    private volatile bool _running = true;

    public string LogDirectory => _logDir;

    public AsyncJsonlWriter(string logDir)
    {
        _logDir = logDir;
        try { Directory.CreateDirectory(_logDir); } catch { }
        _worker = new Thread(WorkerLoop)
        {
            Name = "TskAnalyzer-JsonlWriter",
            IsBackground = true,
        };
        _worker.Start();
    }

    public void Enqueue(string battleRef, string jsonLine)
    {
        if (!_running || string.IsNullOrEmpty(battleRef) || string.IsNullOrEmpty(jsonLine)) return;
        _queue.Enqueue((SanitizeFileName(battleRef), jsonLine));
        try { _signal.Set(); } catch { }
    }

    private void WorkerLoop()
    {
        while (_running || !_queue.IsEmpty)
        {
            try
            {
                DrainQueue();
                if (_running) _signal.WaitOne(250);
            }
            catch
            {
                Thread.Sleep(250);
            }
        }
    }

    private void DrainQueue()
    {
        if (_queue.IsEmpty) return;
        string currentFile = null;
        var batch = new StringBuilder(4096);

        while (_queue.TryDequeue(out var item))
        {
            string file = Path.Combine(_logDir, item.BattleRef + ".jsonl");
            if (currentFile != null && currentFile != file && batch.Length > 0)
            {
                AppendSafe(currentFile, batch.ToString());
                batch.Clear();
            }
            currentFile = file;
            batch.Append(item.Line).Append('\n');
            if (batch.Length >= 32768)
            {
                AppendSafe(currentFile, batch.ToString());
                batch.Clear();
            }
        }

        if (currentFile != null && batch.Length > 0)
        {
            AppendSafe(currentFile, batch.ToString());
        }
    }

    private static void AppendSafe(string path, string text)
    {
        try
        {
            File.AppendAllText(path, text, new UTF8Encoding(false));
        }
        catch { }
    }

    public static string SanitizeFileName(string name)
    {
        if (string.IsNullOrEmpty(name)) return "unknown";
        var sb = new StringBuilder(name.Length);
        for (int i = 0; i < name.Length; i++)
        {
            char c = name[i];
            if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                (c >= '0' && c <= '9') || c == '-' || c == '_')
                sb.Append(c);
            else
                sb.Append('_');
        }
        return sb.ToString();
    }

    public void Dispose()
    {
        _running = false;
        try { _signal.Set(); } catch { }
        try { _worker.Join(1000); } catch { }
        try { DrainQueue(); } catch { }
        try { _signal.Dispose(); } catch { }
    }
}
