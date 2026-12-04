using System;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

// Replace only the blocking dialog at compile time to inspect its text and answer it.
static class TestDialogs
{
    public static string Text;
    public static DialogResult Answer = DialogResult.OK;

    public static DialogResult Show(string message, string title, MessageBoxButtons buttons, MessageBoxIcon icon)
    {
        Text = message;
        return Answer;
    }
}

class TestForm : MainForm
{
    public TestForm() : base(new AutoResetEvent(false), new AutoResetEvent(false)) { }
    protected override void OnLoad(EventArgs e) { }  // The website isn't needed to exercise the native window.
    public bool CanEndWindowsSession()
    {
        var e = new FormClosingEventArgs(CloseReason.WindowsShutDown, false);
        OnFormClosing(e);
        return !e.Cancel;
    }
}

static class NativeHostChecks
{
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, int msg, IntPtr wp, IntPtr lp);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr window, int attr, out int value, int length);
    [DllImport("advapi32.dll")] static extern int RegOverridePredefKey(IntPtr key, IntPtr replacement);

    static void Check(bool success, string message)
    {
        if (!success) throw new Exception(message);
    }

    static void TestTheme()
    {
        // Change HKCU only for this process. No system theme setting is changed.
        string sandbox = @"Software\RoundtableHostTests-" + Guid.NewGuid().ToString("N");
        var hkcu = new IntPtr(unchecked((int)0x80000001));
        using (var key = Registry.CurrentUser.CreateSubKey(sandbox))
        {
            try
            {
                using (var settings = key.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"))
                    settings.SetValue("AppsUseLightTheme", 0);
                Check(RegOverridePredefKey(hkcu, key.Handle.DangerousGetHandle()) == 0, "could not isolate HKCU");
                using (var form = new TestForm())
                {
                    int dark;
                    Check(DwmGetWindowAttribute(form.Handle, 20, out dark, 4) == 0, "could not read DWM theme");
                    Check(dark == 1, "first window handle had a light caption on a dark system");
                }
            }
            finally
            {
                RegOverridePredefKey(hkcu, IntPtr.Zero);
                Registry.CurrentUser.DeleteSubKeyTree(sandbox);
            }
        }
    }

    static void TestBounds(bool offscreen)
    {
        var area = Screen.FromPoint(Cursor.Position).WorkingArea;
        int x = area.Left + 20, y = area.Top + (offscreen ? -250 : 20);
        if (offscreen)
            foreach (var screen in Screen.AllScreens) y = Math.Min(y, screen.WorkingArea.Top - 250);
        Directory.CreateDirectory(Path.Combine(Program.Root, "data"));
        File.WriteAllText(Path.Combine(Program.Root, "data", "window.json"),
            "{\"x\":" + x + ",\"y\":" + y + ",\"w\":800,\"h\":650,\"max\":false}");
        using (var form = new TestForm())
            Check(offscreen ? form.Top >= area.Top : form.Location == new Point(x, y),
                  "restored bounds left the caption inaccessible or discarded a valid position");
    }

    static void TestClose()
    {
        using (var form = new TestForm())
        {
            form.Show();
            SendMessage(form.Handle, 0x10, IntPtr.Zero, IntPtr.Zero);  // WM_CLOSE, e.g. from the taskbar
            Check(!form.IsDisposed && !form.Visible, "direct WM_CLOSE destroyed the main window");
            form.Show();
            SendMessage(form.Handle, 0x112, (IntPtr)0xF060, IntPtr.Zero);  // SC_CLOSE, e.g. Alt+F4
            Check(!form.IsDisposed && !form.Visible, "SC_CLOSE did not hide the main window");
            form.Show();
            TestDialogs.Answer = DialogResult.No;
            var exit = typeof(MainForm).GetMethod("ExitApp", BindingFlags.Instance | BindingFlags.NonPublic);
            exit.Invoke(form, null);
            Check(!form.IsDisposed && TestDialogs.Text.Contains("1 个任务"), "active task was not protected");
            TestDialogs.Answer = DialogResult.Yes;
            exit.Invoke(form, null);
            Check(form.IsDisposed, "confirmed explicit exit did not close the window");
        }
        using (var form = new TestForm())
            Check(form.CanEndWindowsSession(), "Windows shutdown was cancelled");
    }

    static void TestStart(bool abnormal)
    {
        var start = typeof(Program).GetMethod("StartServer", BindingFlags.Static | BindingFlags.NonPublic);
        Check(!(bool)start.Invoke(null, null), "no service became available");
        if (abnormal)
            Check(TestDialogs.Text != null && TestDialogs.Text.Contains("37") && TestDialogs.Text.Contains("启动错误示例"),
                  "no dialog reported the nonzero exit code and its diagnostic");
        else
            Check(TestDialogs.Text == null, "normal startup handoff displayed an error");
    }

    static void TestSetup(string action)
    {
        string target = Path.Combine(Program.Root, "install");
        Directory.CreateDirectory(target);
        foreach (string file in new[] { "server.py", "agents.py", "install.ps1", "setup_gui.ps1", "update.ps1" })
            File.WriteAllText(Path.Combine(target, file), "# original");
        File.WriteAllText(Path.Combine(target, "VERSION.json"), "{\"version\":\"1.0.0\"}");
        var files = Directory.GetFiles(target);
        var mtimes = Array.ConvertAll(files, File.GetLastWriteTimeUtc);
        string sandbox = @"Software\RoundtableSetupTests-" + Guid.NewGuid().ToString("N");
        var hkcu = new IntPtr(unchecked((int)0x80000001));
        const string uninstall = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Roundtable";
        var flags = BindingFlags.Static | BindingFlags.NonPublic;
        var setup = Assembly.LoadFile(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "SetupProbe.exe")).GetType("RoundtableSetup", true);
        using (var key = Registry.CurrentUser.CreateSubKey(sandbox))
        {
            try
            {
                using (var app = key.CreateSubKey(uninstall)) app.SetValue("InstallLocation", target);
                Check(RegOverridePredefKey(hkcu, key.Handle.DangerousGetHandle()) == 0, "setup HKCU not isolated");
                Check((string)setup.GetMethod("DefaultDir", flags).Invoke(null, null) == target,
                      "double-click default did not resolve to the temporary installation");
                // Invoke the same Main as the distributed EXE, with a newer harmless payload and redirected HKCU.
                bool interacted = false;
                EventHandler afterShown = delegate
                {
                    if (interacted || Application.OpenForms.Count == 0) return;
                    var form = Application.OpenForms[0];
                    var go = form.AcceptButton as Button;
                    if (go == null || !form.Visible) return;
                    interacted = true;
                    if (action == "setup_click") {
                        using (var other = key.OpenSubKey(uninstall, true))
                            other.SetValue("InstallLocation", Path.Combine(Program.Root, "second install"));
                    }
                    if ((action == "setup_click" || action == "setup_failure") && go.Text == "Update") go.PerformClick();
                    else form.Close();
                };
                Application.Idle += afterShown;
                try
                {
                    var args = action == "setup_auto" ? new[] { "--lang", "en", "--auto" } : new[] { "--lang", "en" };
                    if (action == "setup_failure") Environment.SetEnvironmentVariable("ROUNDTABLE_SETUP_FIXTURE_FAILURE", "1");
                    setup.GetMethod("Main", flags).Invoke(null, new object[] { args });
                }
                finally { Application.Idle -= afterShown; }
                string marker = Path.Combine(target, "launched.txt");
                if (action == "setup_close")
                {
                    Check(interacted, "ordinary setup started without an Update click");
                    Check(!File.Exists(marker) && Directory.GetFiles(Path.GetTempPath(), "roundtable-setup-*.zip").Length == 0,
                          "closing setup started the updater");
                    Check(Directory.GetFiles(target).Length == files.Length, "closing setup created a target file");
                    for (int i = 0; i < files.Length; i++)
                        Check(File.GetLastWriteTimeUtc(files[i]) == mtimes[i], "closing setup rewrote " + files[i]);
                    using (var app = key.OpenSubKey(uninstall))
                        Check(app.GetValue("DisplayVersion") == null, "closing setup changed uninstall registration");
                }
                else
                {
                    Check(interacted == (action != "setup_auto"), "unexpected setup confirmation path");
                    Check(SpinWait.SpinUntil(() => File.Exists(marker) && new FileInfo(marker).Length > 0, 8000),
                          "inert update launcher was not called");
                    Check(File.ReadAllText(marker) == "update/True", "unexpected update mode");
                    Check(Environment.ExitCode == (action == "setup_failure" ? 4 : 0),
                          "single-file installer lost the updater exit code");
                    Check(File.ReadAllText(Path.Combine(target, "setup_gui.ps1")) == "# original",
                          "bootstrap modified installed scripts before validation");
                    using (var app = key.OpenSubKey(uninstall)) {
                        Check((string)app.GetValue("DisplayVersion") == (action == "setup_auto" ? "2.0.0" : null),
                              "registration did not match the update outcome");
                        if (action == "setup_click")
                            Check((string)app.GetValue("InstallLocation") == Path.Combine(Program.Root, "second install"),
                                  "updated installation took over another installation's registration");
                    }
                }
                Check(Directory.GetDirectories(Path.GetTempPath(), "roundtable-setup-*").Length == 0,
                      "temporary installer bootstrap was left behind");
            }
            finally
            {
                RegOverridePredefKey(hkcu, IntPtr.Zero);
                Registry.CurrentUser.DeleteSubKeyTree(sandbox);
            }
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            Program.Root = args[1];
            Program.Port = int.Parse(args[2]);
            switch (args[0])
            {
                case "close": TestClose(); break;
                case "count_zero": Check(Program.RunningJobs() == 0, "counted a member inside an interrupted conversation"); break;
                case "setup_close": case "setup_click": case "setup_auto": case "setup_failure": TestSetup(args[0]); break;
                case "dark": TestTheme(); break;
                case "offscreen": TestBounds(true); break;
                case "onscreen": TestBounds(false); break;
                case "startup_error": TestStart(true); break;
                case "startup_handoff": TestStart(false); break;
                default: throw new ArgumentException("unknown native test");
            }
            return 0;
        }
        catch (Exception e)
        {
            File.WriteAllText(Path.Combine(args[1], "failure.txt"), e.GetBaseException().Message);
            return 1;
        }
    }
}
