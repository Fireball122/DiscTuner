using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

/// DiscTuner.exe: starts the bundled Python without a console window.
static class Launcher
{
    [STAThread]
    static int Main()
    {
        string home = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(home, "runtime", "python", "pythonw.exe");
        if (!File.Exists(python))
        {
            MessageBox.Show(
                "Some of DiscTuner's files are missing. If you opened it from inside the zip, extract the whole folder first.",
                "DiscTuner", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        Process.Start(new ProcessStartInfo(python, "\"" + Path.Combine(home, "disctuner.pyw") + "\"")
        {
            UseShellExecute = false,
            WorkingDirectory = home,
        });
        return 0;
    }
}
