using System.Globalization;
using System.Text;

namespace TskAnalyzer.Output;

/// <summary>
/// Zero-dependency JSON escaping and scalar formatting (directly adapted from DpsMeter JsonText.cs).
/// Avoids System.Text.Json / Newtonsoft IL2CPP reflection pitfalls.
/// </summary>
public static class JsonText
{
    public static string Str(string t)
    {
        if (string.IsNullOrEmpty(t)) return "";
        var sb = new StringBuilder(t.Length + 8);
        for (int i = 0; i < t.Length; i++)
        {
            char c = t[i];
            switch (c)
            {
                case '\\': sb.Append("\\\\"); break;
                case '"': sb.Append("\\\""); break;
                case '\n': sb.Append("\\n"); break;
                case '\r': sb.Append("\\r"); break;
                case '\t': sb.Append("\\t"); break;
                default:
                    if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                    else sb.Append(c);
                    break;
            }
        }
        return sb.ToString();
    }

    public static string Q(string t) => "\"" + Str(t) + "\"";
    public static string Bool(bool v) => v ? "true" : "false";
    public static string Num(double v) => double.IsNaN(v) || double.IsInfinity(v) ? "0" : v.ToString("0.######", CultureInfo.InvariantCulture);
}
