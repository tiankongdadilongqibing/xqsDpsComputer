using System;
using System.IO;
using System.Text;
using BepInEx;

namespace TskAnalyzer.Output;

public static class RuntimeLog
{
    private static readonly object LockObj = new object();
    private static readonly StringBuilder Buf = new StringBuilder();
    private static string _path;
    private static DateTime _lastFlush = DateTime.Now;

    public static void Init()
    {
        try
        {
            _path = Path.Combine(Paths.ConfigPath, "tskanalyzer_runtime.log");
            if (File.Exists(_path)) File.Delete(_path);
            Write("=== TskAnalyzer runtime log started ===");
            Flush();
        }
        catch { }
    }

    public static void Write(string line)
    {
        if (string.IsNullOrEmpty(_path)) return;
        try
        {
            lock (LockObj)
            {
                Buf.Append('[').Append(DateTime.Now.ToString("HH:mm:ss.fff")).Append("] ")
                   .Append(line).Append('\n');
                if ((DateTime.Now - _lastFlush).TotalMilliseconds >= 500.0)
                    FlushLocked();
            }
        }
        catch { }
    }

    public static void Warn(string tag, string msg)
    {
        Write($"[WARN][{tag}] {msg}");
    }

    public static void Flush()
    {
        if (string.IsNullOrEmpty(_path)) return;
        try
        {
            lock (LockObj) FlushLocked();
        }
        catch { }
    }

    private static void FlushLocked()
    {
        if (Buf.Length > 0)
        {
            File.AppendAllText(_path, Buf.ToString(), new UTF8Encoding(false));
            Buf.Clear();
        }
        _lastFlush = DateTime.Now;
    }
}
