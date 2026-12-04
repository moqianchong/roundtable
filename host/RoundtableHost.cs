// 圆桌.exe：圆桌的桌面窗口（WebView2）。
// 为什么不用 pythonw 直接开窗口：dock、任务栏这类工具按程序文件识别应用；窗口跑在 pythonw.exe 里时，
// 别的同样用 pythonw 启动的东西（比如某个启动器）会被当成“圆桌已经开着”。用自己的 exe 就不会混。
// 做的事：只允许开一个；没有服务就在后台启动 server.py（pythonw，没有黑窗口）。
// 点 × 只是隐藏到托盘（和其他 Code 应用一样），服务和任务继续跑；双击托盘图标或再点桌面图标调出窗口。
// 托盘菜单“退出圆桌”才真正关闭：有任务在跑先问，再通知服务关闭（服务会取消正在跑的任务、结束各家的子进程）。
// 编译：host\build.ps1（用系统自带的 .NET Framework csc）。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("shell32.dll")] static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string id);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

    // 高分屏：按每个显示器的缩放清晰显示（PerMonitorV2）；旧系统退回整体 DPI 感知
    static void EnableDpiAwareness()
    {
        try { if (SetProcessDpiAwarenessContext((IntPtr)(-4))) return; } catch { }
        try { SetProcessDPIAware(); } catch { }
    }

    public const string Title = "圆桌";
    public static string Root;
    public static int Port = 8765;
    public static string Url { get { return "http://127.0.0.1:" + Port + "/"; } }
    public static Process Server;   // 由本窗口启动的服务进程（别人启动的服务不归我们关）
    public const string ShowEventName = "Roundtable.Host.Show";  // 再次启动时通知已开着的那个把窗口调出来
    public const string ExitEventName = "Roundtable.Host.Exit";  // 圆桌.exe --exit：通知已开着的那个退出

    [STAThread]
    static void Main()
    {
        var args = Environment.GetCommandLineArgs();
        bool wantExit = Array.IndexOf(args, "--exit") > 0;
        bool created;
        var mutex = new Mutex(true, "Roundtable.Host", out created);
        if (!created)
        {
            if (wantExit)
            {
                // 圆桌.exe --exit：让已开着的那个退出（和托盘菜单“退出圆桌”一样，有任务在跑会先问）
                EventWaitHandle ev;
                if (EventWaitHandle.TryOpenExisting(ExitEventName, out ev)) ev.Set();
            }
            else FocusExisting();
            return;
        }
        if (wantExit) return;   // 没有开着的，什么都不用做
        var showEvent = new EventWaitHandle(false, EventResetMode.AutoReset, ShowEventName);
        var exitEvent = new EventWaitHandle(false, EventResetMode.AutoReset, ExitEventName);
        try { SetCurrentProcessExplicitAppUserModelID("Roundtable.Desktop"); } catch { }
        Root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        Port = ReadPort();
        EnableDpiAwareness();   // 必须在创建任何窗口之前
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (!ServerUp() && !StartServer()) return;
        Application.Run(new MainForm(showEvent, exitEvent));
        GC.KeepAlive(mutex);
    }

    static void FocusExisting()
    {
        // 已开着的那个可能隐藏在托盘里（没有可见窗口），用命名事件通知它自己把窗口调出来
        try
        {
            EventWaitHandle ev;
            if (EventWaitHandle.TryOpenExisting(ShowEventName, out ev)) { ev.Set(); return; }
        }
        catch { }
        var me = Process.GetCurrentProcess();
        foreach (var p in Process.GetProcessesByName(me.ProcessName))
        {
            if (p.Id == me.Id || p.MainWindowHandle == IntPtr.Zero) continue;
            if (IsIconic(p.MainWindowHandle)) ShowWindow(p.MainWindowHandle, 9);
            SetForegroundWindow(p.MainWindowHandle);
            return;
        }
    }

    // 界面语言（config.json 的 language，设置里能改）：托盘菜单和提示框跟着走。每次用时读，改了不用重启
    public static bool En
    {
        get
        {
            try
            {
                var text = File.ReadAllText(Path.Combine(Root, "config.json"), Encoding.UTF8);
                return Regex.IsMatch(text, "\"language\"\\s*:\\s*\"en\"");
            }
            catch { return false; }
        }
    }
    public static string T(string zh, string en) { return En ? en : zh; }

    static int ReadPort()
    {
        try
        {
            var text = File.ReadAllText(Path.Combine(Root, "config.json"), Encoding.UTF8);
            var m = Regex.Match(text, "\"port\"\\s*:\\s*(\\d+)");
            if (m.Success) return int.Parse(m.Groups[1].Value);
        }
        catch { }
        return 8765;
    }

    public static string Get(string path, string token, int timeoutMs)
    {
        var req = (HttpWebRequest)WebRequest.Create(Url.TrimEnd('/') + path);
        req.Timeout = timeoutMs;
        req.Proxy = null;
        if (token != null) req.Headers["X-Roundtable-Token"] = token;
        using (var resp = (HttpWebResponse)req.GetResponse())
        using (var r = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
            return r.ReadToEnd();
    }

    public static void Post(string path, string token, int timeoutMs)
    {
        var req = (HttpWebRequest)WebRequest.Create(Url.TrimEnd('/') + path);
        req.Method = "POST";
        req.Timeout = timeoutMs;
        req.Proxy = null;
        req.ContentType = "application/json";
        req.Headers["X-Roundtable-Token"] = token;
        var body = Encoding.UTF8.GetBytes("{}");
        req.ContentLength = body.Length;
        using (var s = req.GetRequestStream()) s.Write(body, 0, body.Length);
        using (req.GetResponse()) { }
    }

    public static bool ServerUp()
    {
        try { return Get("/", null, 2000).Contains("<title>圆桌</title>"); }
        catch { return false; }
    }

    public static string Token()
    {
        var m = Regex.Match(Get("/", null, 3000), "\"X-Roundtable-Token\", \"([^\"]+)\"");
        return m.Success ? m.Groups[1].Value : null;
    }

    public static int RunningJobs()
    {
        try
        {
            var token = Token();
            if (token == null) return 0;
            var parser = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
            var response = parser.DeserializeObject(Get("/api/jobs", token, 3000)) as IDictionary<string, object>;
            object rows;
            if (response == null || !response.TryGetValue("jobs", out rows) || !(rows is object[])) return 0;
            int count = 0;
            foreach (var row in (object[])rows)
            {
                var job = row as IDictionary<string, object>;
                object state;
                if (job != null && job.TryGetValue("state", out state) && (state as string) == "running") count++;
            }
            return count;
        }
        catch { return 0; }
    }

    static string FindPython()
    {
        foreach (var dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
        {
            try
            {
                var d = dir.Trim().Trim('"');
                if (d.Length == 0) continue;
                var w = Path.Combine(d, "pythonw.exe");
                if (File.Exists(w) && !d.ToLowerInvariant().Contains("windowsapps")) return w;
            }
            catch { }
        }
        var pyw = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "pyw.exe");
        return File.Exists(pyw) ? pyw : null;
    }

    static bool StartServer()
    {
        var py = FindPython();
        if (py == null)
        {
            MessageBox.Show(T("没有找到 Python（pythonw.exe），圆桌的服务没法启动。", "Python (pythonw.exe) was not found, so the Roundtable service can't start."), Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return false;
        }
        // --parent-pid：服务跟着本窗口程序走，窗口程序意外没了服务也自己退出；窗口藏在托盘里时不会被当成“网页已关”
        var psi = new ProcessStartInfo(py, "\"" + Path.Combine(Root, "server.py") + "\" --app --no-browser --parent-pid "
                                           + Process.GetCurrentProcess().Id);
        psi.WorkingDirectory = Root;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.RedirectStandardError = true;
        psi.StandardErrorEncoding = Encoding.UTF8;
        psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        psi.EnvironmentVariables["ROUNDTABLE_HOST_REPORTS_STARTUP"] = "1";
        Server = new Process { StartInfo = psi };
        var stderrEnd = new TaskCompletionSource<bool>();
        var sync = new object();
        string diagnostic = "";
        Server.ErrorDataReceived += (s, e) =>
        {
            if (e.Data == null) { stderrEnd.TrySetResult(true); return; }
            lock (sync)
            {
                if (diagnostic == null) return;  // 服务就绪后仍排空管道，不保留输出
                string text = diagnostic + e.Data + "\n";
                diagnostic = text.Substring(Math.Max(0, text.Length - 1600));
            }
        };
        try
        {
            Server.Start();
            Server.BeginErrorReadLine();
        }
        catch (System.ComponentModel.Win32Exception ex)
        {
            MessageBox.Show(T("无法启动圆桌服务：", "Couldn't start the Roundtable service: ") + ex.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return false;
        }
        var until = DateTime.Now.AddSeconds(40);
        while (DateTime.Now < until)
        {
            if (ServerUp())
            {
                lock (sync) diagnostic = null;
                return true;
            }
            if (Server.HasExited) break;
            Thread.Sleep(300);
        }
        string message = T("圆桌的服务没有按时启动。", "The Roundtable service didn't start in time.");
        if (Server.HasExited)
        {
            if (Server.ExitCode == 0) return false;  // 另一个实例已接管
            stderrEnd.Task.Wait(1000);  // 子进程退出后，等待读取末尾的错误消息
            message = T("圆桌的服务启动失败（退出码 ", "The Roundtable service failed to start (exit code ") + Server.ExitCode + T("）。", ").");
            lock (sync)
                if (!String.IsNullOrWhiteSpace(diagnostic)) message += "\n\n" + diagnostic.Trim();
        }
        MessageBox.Show(message + T("\n\n服务日志位置：data\\server.log", "\n\nService log: data\\server.log"), Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
        return false;
    }

    public static void StopServer()
    {
        if (Server == null || Server.HasExited) return;
        try { var t = Token(); if (t != null) Post("/api/shutdown", t, 5000); } catch { }
        // 服务会先取消正在跑的任务（最多约 10 秒）再退出；超时还在就直接结束
        if (!Server.WaitForExit(20000))
        {
            try { Server.Kill(); } catch { }
        }
    }
}

class MainForm : Form
{
    readonly WebView2 web = new WebView2();
    readonly NotifyIcon tray = new NotifyIcon();
    bool exiting;        // 用户从托盘选了“退出”
    bool hintShown;      // “还在后台运行”的提示只弹一次

    public MainForm(EventWaitHandle showEvent, EventWaitHandle exitEvent)
    {
        Text = Program.Title;
        AutoScaleMode = AutoScaleMode.Dpi;
        HandleCreated += (s, e) => SetDarkTitleBar(darkTitle);
        InitBounds();
        var ico = Path.Combine(Program.Root, "static", "icon.ico");
        if (File.Exists(ico)) Icon = new Icon(ico);
        web.Dock = DockStyle.Fill;
        Controls.Add(web);
        Load += OnLoad;
        FormClosing += OnClosing;
        ResizeEnd += (s, e) => SaveBounds();

        // 托盘图标：双击调出窗口；菜单里“退出”才真正关闭
        tray.Icon = Icon;
        tray.Text = Program.Title;
        var menu = new ContextMenuStrip();
        var open = new ToolStripMenuItem(Program.T("打开圆桌", "Open Roundtable"), null, (s, e) => ShowMain());
        open.Font = new Font(open.Font, FontStyle.Bold);
        menu.Items.Add(open);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(new ToolStripMenuItem(Program.T("退出圆桌", "Quit Roundtable"), null, (s, e) => ExitApp()));
        tray.ContextMenuStrip = menu;
        tray.DoubleClick += (s, e) => ShowMain();
        tray.Visible = true;

        // 再次双击桌面图标：已开着的这个收到通知，把窗口调出来
        var t = new Thread(() =>
        {
            while (true)
            {
                showEvent.WaitOne();
                try { BeginInvoke((Action)ShowMain); } catch { return; }
            }
        });
        t.IsBackground = true;
        t.Start();
        var tx = new Thread(() =>
        {
            while (true)
            {
                exitEvent.WaitOne();
                try { BeginInvoke((Action)ExitApp); } catch { return; }
            }
        });
        tx.IsBackground = true;
        tx.Start();
    }

    // ---------- 窗口大小：按屏幕自适应，并记住上次的位置和大小（data\window.json） ----------
    string BoundsFile { get { return Path.Combine(Program.Root, "data", "window.json"); } }

    float Scale()
    {
        try { using (var g = CreateGraphics()) return Math.Max(1f, g.DpiX / 96f); } catch { return 1f; }
    }

    void InitBounds()
    {
        float sc = Scale();
        MinimumSize = new Size((int)(680 * sc), (int)(500 * sc));
        try
        {
            var text = File.ReadAllText(BoundsFile, Encoding.UTF8);
            Func<string, int> num = k => { var m = Regex.Match(text, "\"" + k + "\"\\s*:\\s*(-?\\d+)"); return m.Success ? int.Parse(m.Groups[1].Value) : int.MinValue; };
            int x = num("x"), y = num("y"), w = num("w"), h = num("h");
            bool max = Regex.IsMatch(text, "\"max\"\\s*:\\s*true");
            var rect = new Rectangle(x, y, w, h);
            // 只在还能看见（和某个屏幕的工作区有足够重叠）时恢复，屏幕换了就按默认来
            bool visible = false;
            int captionMiddle = y + SystemInformation.FrameBorderSize.Height + SystemInformation.CaptionHeight / 2;
            foreach (var s in Screen.AllScreens)
            {
                var i = Rectangle.Intersect(s.WorkingArea, rect);
                if (i.Width >= 200 && i.Height >= 150 && captionMiddle >= s.WorkingArea.Top &&
                    captionMiddle < s.WorkingArea.Bottom) { visible = true; break; }
            }
            if (x != int.MinValue && w > 0 && h > 0 && visible)
            {
                StartPosition = FormStartPosition.Manual;
                Bounds = rect;
                if (max) WindowState = FormWindowState.Maximized;
                return;
            }
        }
        catch { }
        // 第一次打开：按光标所在屏幕的工作区算一个合适的大小，居中
        var wa = Screen.FromPoint(Cursor.Position).WorkingArea;
        int width = Math.Min((int)(1360 * sc), (int)(wa.Width * 0.85));
        int height = Math.Min((int)(900 * sc), (int)(wa.Height * 0.88));
        StartPosition = FormStartPosition.Manual;
        Bounds = new Rectangle(wa.Left + (wa.Width - width) / 2, wa.Top + (wa.Height - height) / 2, width, height);
    }

    void SaveBounds()
    {
        try
        {
            var r = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            if (r.Width <= 0 || r.Height <= 0) return;
            Directory.CreateDirectory(Path.GetDirectoryName(BoundsFile));
            File.WriteAllText(BoundsFile, "{\"x\": " + r.X + ", \"y\": " + r.Y + ", \"w\": " + r.Width + ", \"h\": " + r.Height +
                              ", \"max\": " + (WindowState == FormWindowState.Maximized ? "true" : "false") + "}", Encoding.UTF8);
        }
        catch { }
    }

    // ---------- 深色标题栏：跟着页面主题走 ----------
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);
    bool darkTitle = SystemUsesDarkTheme();

    static bool SystemUsesDarkTheme()
    {
        try
        {
            const string key = @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize";
            return Object.Equals(Registry.GetValue(key, "AppsUseLightTheme", 1), 0);
        }
        catch (System.Security.SecurityException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (IOException) { return false; }
    }

    void SetDarkTitleBar(bool dark)
    {
        darkTitle = dark;
        if (!IsHandleCreated) return;
        try
        {
            int v = dark ? 1 : 0;
            if (DwmSetWindowAttribute(Handle, 20, ref v, 4) != 0) DwmSetWindowAttribute(Handle, 19, ref v, 4);   // 旧版 Windows 10 用 19
            // 让标题栏立即重绘
            if (Visible && WindowState == FormWindowState.Normal) { int w = Width; Width = w + 1; Width = w; }
        }
        catch { }
    }

    void ShowMain()
    {
        Show();
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate();
        BringToFront();
    }

    void ExitApp()
    {
        exiting = true;
        Close();
    }

    async void OnLoad(object sender, EventArgs e)
    {
        try
        {
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Program.Root, "data", "webview2"));
            await web.EnsureCoreWebView2Async(env);
            web.CoreWebView2.Settings.AreDevToolsEnabled = false;
            // 回复里的网址：用系统浏览器打开，不把圆桌本身跳走
            web.CoreWebView2.NewWindowRequested += (s, a) => { a.Handled = true; OpenExternal(a.Uri); };
            web.CoreWebView2.NavigationStarting += (s, a) =>
            {
                if (!a.Uri.StartsWith(Program.Url) && !a.Uri.StartsWith("about:") && !a.Uri.StartsWith("data:"))
                {
                    a.Cancel = true;
                    OpenExternal(a.Uri);
                }
            };
            // 拖进窗口的文件夹：网页拿不到本机路径，由网页把文件夹对象交过来，这里取出真实路径再交回网页
            web.CoreWebView2.WebMessageReceived += OnWebMessage;
            web.Source = new Uri(Program.Url);
        }
        catch (Exception ex)
        {
            MessageBox.Show(Program.T("窗口组件（WebView2）加载失败：", "The window component (WebView2) failed to load: ") + ex.Message + Program.T("\n改用浏览器打开圆桌。", "\nOpening Roundtable in the browser instead."),
                            Program.Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            OpenExternal(Program.Url);
        }
    }

    void OnWebMessage(object sender, CoreWebView2WebMessageReceivedEventArgs a)
    {
        try
        {
            if (!a.Source.StartsWith(Program.Url)) return;   // 只认圆桌自己的页面
            string msg = null;
            try { msg = a.TryGetWebMessageAsString(); } catch { }
            if (msg == "theme:dark" || msg == "theme:light")
            {
                bool dark = msg == "theme:dark";
                if (dark != darkTitle || !IsHandleCreated) SetDarkTitleBar(dark);
                return;
            }
            if (msg != "roundtable-drop-folders" || a.AdditionalObjects == null) return;
            var parts = new System.Collections.Generic.List<string>();
            foreach (var o in a.AdditionalObjects)
            {
                var f = o as CoreWebView2File;
                if (f != null && !string.IsNullOrEmpty(f.Path)) parts.Add(JsonString(f.Path));
            }
            if (parts.Count > 0)
                web.CoreWebView2.ExecuteScriptAsync("window.__roundtableAddPaths([" + string.Join(",", parts.ToArray()) + "])");
        }
        catch { }
    }

    static string JsonString(string s)
    {
        var sb = new StringBuilder("\"");
        foreach (var c in s)
        {
            if (c == '"' || c == '\\') sb.Append('\\').Append(c);
            else if (c < 0x20 || c == (char)0x2028 || c == (char)0x2029) sb.Append("\\u").Append(((int)c).ToString("x4"));
            else sb.Append(c);
        }
        return sb.Append('"').ToString();
    }

    static void OpenExternal(string url)
    {
        try { if (url.StartsWith("http://") || url.StartsWith("https://")) Process.Start(url); } catch { }
    }

    void OnClosing(object sender, FormClosingEventArgs e)
    {
        // 点 ×（以及 Alt+F4、任务栏“关闭窗口”、别的程序发来的关闭消息）：只隐藏到托盘，服务和任务继续跑。
        // WinForms 把直接发送的 WM_CLOSE 报为 TaskManagerClosing。显式退出与系统关机会继续走关闭流程。
        bool hideOnly = !exiting && (e.CloseReason == CloseReason.UserClosing || e.CloseReason == CloseReason.None ||
                                     e.CloseReason == CloseReason.TaskManagerClosing);
        SaveBounds();
        if (hideOnly)
        {
            e.Cancel = true;
            Hide();
            if (!hintShown)
            {
                hintShown = true;
                tray.ShowBalloonTip(3000, Program.Title, Program.T("圆桌还在后台运行。双击托盘图标打开；右键托盘图标可以退出。", "Roundtable is still running in the background. Double-click the tray icon to open it; right-click it to quit."), ToolTipIcon.Info);
            }
            return;
        }
        if (exiting)
        {
            int n = Program.RunningJobs();
            if (n > 0)
            {
                var r = MessageBox.Show(Program.T("还有 " + n + " 个任务在跑。现在退出会取消它们（各家的子进程会一起结束）。\n\n确定退出吗？选“否”可以等它们跑完再退。", n + " task(s) are still running. Quitting now cancels them (the agents' processes end too).\n\nQuit anyway? Choose No to wait for them to finish."),
                                        Program.Title, MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
                if (r != DialogResult.Yes) { e.Cancel = true; exiting = false; return; }
            }
        }
        Hide();
        tray.Visible = false;
        Program.StopServer();
    }
}
