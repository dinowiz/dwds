// Starts DWiz Download Studio (DWDS) with the Python runtime bundled in this folder.
// Build with build\build.py (uses the C# compiler that ships with Windows).
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("DWiz Download Studio")]
[assembly: System.Reflection.AssemblyProduct("DWiz Download Studio")]

static class Launcher
{
    [STAThread]
    static int Main(string[] args)
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(dir, "runtime", "pythonw.exe");
        string script = Path.Combine(dir, "studio.pyw");
        if (!File.Exists(python) || !File.Exists(script))
        {
            MessageBox.Show("Some DWDS files are missing. Copy the whole DWDS folder again.",
                            "DWiz Download Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        var start = new ProcessStartInfo(python, "-B " + Quote(script) + " " + string.Join(" ", args.Select(Quote)));
        start.UseShellExecute = false;
        start.WorkingDirectory = dir;
        using (var process = Process.Start(start))
        {
            // Task Scheduler reads the exit code of unattended syncs.
            if (args.Contains("--sync-all"))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        return 0;
    }

    static string Quote(string arg)
    {
        if (arg.Length > 0 && arg.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return arg;
        var sb = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in arg)
        {
            if (c == '\\') { slashes++; continue; }
            sb.Append('\\', c == '"' ? slashes * 2 + 1 : slashes);
            slashes = 0;
            sb.Append(c);
        }
        sb.Append('\\', slashes * 2).Append('"');
        return sb.ToString();
    }
}
