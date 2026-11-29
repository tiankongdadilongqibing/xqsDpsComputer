using System;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using TskAnalyzer.Model;

namespace TskAnalyzer.Output;

/// <summary>
/// Strictly optional, non-blocking, read-only local HTTP client (127.0.0.1:28972/advise)
/// for WP-3 Live Advisor integration.
///   - Disabled by default (CfgEnableLiveAdvisor = false -> zero threads, zero sockets).
///   - Zero Unity/IL2CPP dependencies and zero reflection serialization (uses hand-rolled JsonlSerializer + TcpClient).
///   - Latest-snapshot-wins background worker with 500ms hard timeout; silent drop if server is down.
///   - Never sends inputs or modifies game state.
/// </summary>
public sealed class LocalAdvisorClient : IDisposable
{
    public const int DefaultPort = 28972;
    public const int DefaultTimeoutMs = 500;

    private readonly bool _enabled;
    private readonly int _port;
    private readonly int _timeoutMs;
    private readonly Action<string> _onHintReceived;
    private readonly object _lock = new object();
    private readonly AutoResetEvent _signal = new AutoResetEvent(false);

    private Thread _worker;
    private volatile bool _disposed;
    private string _pendingBody;
    private string _lastQueryKey = "";
    private int _requestsAttempted;

    public bool IsEnabled => _enabled;
    public int RequestsAttempted => _requestsAttempted;

    public LocalAdvisorClient(bool enabled, int port, Action<string> onHintReceived, int timeoutMs = DefaultTimeoutMs)
    {
        _enabled = enabled;
        _port = port > 0 ? port : DefaultPort;
        _timeoutMs = timeoutMs > 50 ? timeoutMs : DefaultTimeoutMs;
        _onHintReceived = onHintReceived;

        if (_enabled)
        {
            _worker = new Thread(WorkerLoop)
            {
                IsBackground = true,
                Name = "TskAnalyzer-LiveAdvisor",
            };
            _worker.Start();
        }
    }

    /// <summary>
    /// Enqueue a pure POCO TickSnapshot for asynchronous read-only advice if enabled and state key changed.
    /// Returns false immediately without allocating threads/sockets when disabled.
    /// </summary>
    public bool TryRequestAdvice(string battleRef, TickSnapshot snap)
    {
        if (!_enabled || _disposed || snap == null) return false;

        string key = BuildQueryKey(battleRef, snap);
        string body = JsonlSerializer.SerializeTickSnapshot(battleRef ?? "", snap);

        lock (_lock)
        {
            if (key == _lastQueryKey) return false;
            _lastQueryKey = key;
            _pendingBody = body;
        }
        _signal.Set();
        return true;
    }

    public void ResetSession()
    {
        lock (_lock)
        {
            _lastQueryKey = "";
            _pendingBody = null;
        }
    }

    private static string BuildQueryKey(string battleRef, TickSnapshot snap)
    {
        int arrivedMask = 0;
        if (snap.Units != null)
        {
            for (int i = 0; i < snap.Units.Count; i++)
            {
                var u = snap.Units[i];
                if (u.IsPlayer && !u.IsDead && !u.IsStun && (u.CtPos <= 0 || u.IsArrive) && u.SlotIndex >= 0 && u.SlotIndex < 16)
                {
                    arrivedMask |= (1 << u.SlotIndex);
                }
            }
        }
        return $"{battleRef}:{snap.Wave}:{snap.Ct}:{snap.PlayerTeam.ExGauge}:{snap.PlayerTeam.RushCount}:{arrivedMask}";
    }

    private void WorkerLoop()
    {
        while (!_disposed)
        {
            _signal.WaitOne(250);
            if (_disposed) break;

            string body = null;
            lock (_lock)
            {
                if (_pendingBody != null)
                {
                    body = _pendingBody;
                    _pendingBody = null;
                }
            }
            if (string.IsNullOrEmpty(body)) continue;

            Interlocked.Increment(ref _requestsAttempted);
            string hint = PostAdviseRaw(body, _port, _timeoutMs);
            if (!string.IsNullOrEmpty(hint))
            {
                try { _onHintReceived?.Invoke(hint); }
                catch { }
            }
        }
    }

    /// <summary>
    /// Lightweight loopback-only HTTP/1.0 POST using TcpClient with strict timeout.
    /// Silently returns null on timeout, connection refused, or malformed response.
    /// </summary>
    public static string PostAdviseRaw(string jsonBody, int port, int timeoutMs = DefaultTimeoutMs)
    {
        try
        {
            using var client = new TcpClient();
            var ar = client.BeginConnect("127.0.0.1", port, null, null);
            if (!ar.AsyncWaitHandle.WaitOne(timeoutMs))
            {
                try { client.Close(); } catch { }
                return null;
            }
            client.EndConnect(ar);
            client.ReceiveTimeout = timeoutMs;
            client.SendTimeout = timeoutMs;

            byte[] payload = Encoding.UTF8.GetBytes(jsonBody);
            string header = $"POST /advise HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {payload.Length}\r\nConnection: close\r\n\r\n";
            byte[] headerBytes = Encoding.ASCII.GetBytes(header);

            using var stream = client.GetStream();
            stream.Write(headerBytes, 0, headerBytes.Length);
            stream.Write(payload, 0, payload.Length);
            stream.Flush();

            using var ms = new MemoryStream();
            var buf = new byte[2048];
            int read;
            while ((read = stream.Read(buf, 0, buf.Length)) > 0)
            {
                ms.Write(buf, 0, read);
                if (ms.Length > 65536) break;
            }

            string rawResp = Encoding.UTF8.GetString(ms.ToArray());
            int sep = rawResp.IndexOf("\r\n\r\n", StringComparison.Ordinal);
            if (sep < 0) return null;
            string respBody = rawResp.Substring(sep + 4);
            return ExtractHintLine(respBody);
        }
        catch
        {
            // Silent drop when sidecar is offline or times out
            return null;
        }
    }

    /// <summary>
    /// Zero-reflection extraction of "hint_line":"..." from the advisor JSON response.
    /// </summary>
    public static string ExtractHintLine(string json)
    {
        if (string.IsNullOrEmpty(json)) return null;
        const string marker = "\"hint_line\"";
        int keyIdx = json.IndexOf(marker, StringComparison.Ordinal);
        if (keyIdx < 0) return null;
        int colon = json.IndexOf(':', keyIdx + marker.Length);
        if (colon < 0) return null;
        int openQ = json.IndexOf('"', colon + 1);
        if (openQ < 0) return null;

        var sb = new StringBuilder();
        bool esc = false;
        for (int i = openQ + 1; i < json.Length; i++)
        {
            char c = json[i];
            if (esc)
            {
                switch (c)
                {
                    case '"': sb.Append('"'); break;
                    case '\\': sb.Append('\\'); break;
                    case 'n': sb.Append(' '); break;
                    case 'r': break;
                    case 't': sb.Append(' '); break;
                    case 'u':
                        if (i + 4 < json.Length && int.TryParse(json.Substring(i + 1, 4), System.Globalization.NumberStyles.HexNumber, null, out int code))
                        {
                            sb.Append((char)code);
                            i += 4;
                        }
                        break;
                    default: sb.Append(c); break;
                }
                esc = false;
                continue;
            }
            if (c == '\\') { esc = true; continue; }
            if (c == '"') break;
            sb.Append(c);
        }
        string result = sb.ToString().Trim();
        return string.IsNullOrEmpty(result) ? null : result;
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        try { _signal.Set(); } catch { }
        try { _worker?.Join(300); } catch { }
        try { _signal.Dispose(); } catch { }
    }
}
