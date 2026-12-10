// Astro Session Downloader.exe: the Microsoft Store package's entry point. Starts the bundled Python's
// tray app (python\pythonw.exe -s -B -m asdwin.tray) from the folder this file is in, passing on any
// arguments, and waits for it, so the package's processes stay together.
//
// It exists because Windows starts a package's startup task (start at login) with no arguments: pointed
// straight at pythonw.exe, that just exits. build_msix.ps1 compiles it with the C# compiler that comes
// with Windows (.NET Framework 4); the Setup.exe install doesn't use it.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;

static class Launcher
{
    [STAThread]
    static int Main(string[] args)
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        string extra = string.Join(" ", args.Select(a => "\"" + a.Replace("\"", "\\\"") + "\""));
        var info = new ProcessStartInfo(Path.Combine(here, "python", "pythonw.exe"), "-s -B -m asdwin.tray " + extra)
        {
            WorkingDirectory = here,
            UseShellExecute = false,
        };
        using (var p = Process.Start(info))
        {
            p.WaitForExit();
            return p.ExitCode;
        }
    }
}
