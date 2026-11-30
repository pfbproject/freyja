// Freyja - tiny starter for the Microsoft Store package.
// An MSIX app needs a real .exe to start; this one only runs the bundled Python:
//   Freyja.exe        -> pythonw launcher.py open   (Start menu: opens the window)
//   Freyja-serve.exe  -> pythonw launcher.py serve  (at log-in: keeps the server running)
// Same code, compiled twice by build-msix.ps1; the file name picks the command.
using System;
using System.Diagnostics;
using System.IO;

static class FreyjaStub {
    static int Main(string[] args) {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        string me = Path.GetFileNameWithoutExtension(Process.GetCurrentProcess().MainModule.FileName).ToLowerInvariant();
        string cmd = args.Length > 0 ? args[0] : (me.EndsWith("-serve") ? "serve" : "open");
        var p = new ProcessStartInfo {
            FileName = Path.Combine(here, "python", "pythonw.exe"),
            Arguments = "\"" + Path.Combine(here, "freyja", "launcher.py") + "\" " + cmd,
            WorkingDirectory = Path.Combine(here, "freyja"),
            UseShellExecute = false,
            CreateNoWindow = true
        };
        using (var proc = Process.Start(p)) {
            if (cmd == "serve") { proc.WaitForExit(); return proc.ExitCode; }
        }
        return 0;
    }
}
