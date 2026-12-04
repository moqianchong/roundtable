// 圆桌 安装程序（单个 .exe，里面带着整个安装包）。
//
// 双击后：选安装位置 → 解压程序文件 → 打开图形安装窗口（setup_gui.ps1）自动装好运行环境。
// 选的文件夹里已经有圆桌时，改为“更新”：交给 update.ps1，只换程序文件，聊天记录和设置都不动。
// 装好后在“设置 → 应用 → 已安装的应用”里能找到“圆桌”，可以从那里卸载（uninstall.ps1）。
// 不需要管理员权限；不碰任何账号和密码。由 tools\build_setup.ps1 编译（把安装包 zip 作为资源嵌进来）。
using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Win32;

static class RoundtableSetup {
    const string AppName = "圆桌";
    const string RegKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Roundtable";
    // 改名前（三方会谈时期）登记的键：找原来的安装位置时也看它；重新登记后删掉，免得“已安装的应用”里出现两个
    const string LegacyRegKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\SanfangHuitan";
    static bool zh = CultureInfo.CurrentUICulture.Name.StartsWith("zh", StringComparison.OrdinalIgnoreCase);
    static string T(string c, string e) { return zh ? c : e; }

    static Form form; static Label title, sub, info, status; static LinkLabel lang;
    static TextBox dir; static Label langLabel; static RadioButton rZh, rEn; static Button browse, go, cancel; static CheckBox shortcut; static ProgressBar bar;
    static string version = "";
    static Process updateWindow;
    static string updateFolder, updateTarget;

    // 命令行（给 AI 代装 / 测试）：--dir 安装位置  --no-shortcut 不放桌面图标  --auto 不用点直接开始  --lang zh|en
    [STAThread]
    static void Main(string[] argv) {
        string argDir = null; bool argNoShortcut = false, argAuto = false;
        for (int i = 0; i < argv.Length; i++) {
            string a = argv[i].ToLowerInvariant();
            if (a == "--dir" && i + 1 < argv.Length) argDir = argv[++i];
            else if (a == "--no-shortcut") argNoShortcut = true;
            else if (a == "--auto") argAuto = true;
            else if (a == "--lang" && i + 1 < argv.Length) zh = argv[++i].ToLowerInvariant().StartsWith("zh");
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try { version = ReadVersion(); } catch { }
        form = new Form();
        form.Font = new Font("Microsoft YaHei UI", 9f);
        form.AutoScaleMode = AutoScaleMode.Dpi;
        form.ClientSize = new Size(600, 430);
        form.FormBorderStyle = FormBorderStyle.FixedDialog; form.MaximizeBox = false;
        form.StartPosition = FormStartPosition.CenterScreen;
        try { form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

        var head = new Panel(); head.SetBounds(0, 0, 600, 76); head.BackColor = Color.White; form.Controls.Add(head);
        title = new Label(); title.Font = new Font("Microsoft YaHei UI", 14f, FontStyle.Bold); title.SetBounds(20, 10, 470, 32); head.Controls.Add(title);
        sub = new Label(); sub.ForeColor = Color.DimGray; sub.SetBounds(22, 44, 560, 30); head.Controls.Add(sub);
        lang = new LinkLabel(); lang.SetBounds(500, 14, 84, 20); lang.TextAlign = ContentAlignment.TopRight; lang.TabStop = false; head.Controls.Add(lang);
        lang.LinkClicked += delegate { zh = !zh; ApplyText(); };   // 下面“界面语言”两个选项跟着变
        var line = new Label(); line.SetBounds(0, 76, 600, 1); line.BackColor = Color.Gainsboro; form.Controls.Add(line);

        info = new Label(); info.SetBounds(24, 94, 556, 130); form.Controls.Add(info);
        var dl = new Label(); dl.Tag = "dirlabel"; dl.SetBounds(24, 232, 556, 20); form.Controls.Add(dl);
        dir = new TextBox(); dir.SetBounds(24, 254, 450, 24); dir.Text = DefaultDir(); form.Controls.Add(dir);
        browse = new Button(); browse.SetBounds(482, 252, 96, 28); form.Controls.Add(browse);
        shortcut = new CheckBox(); shortcut.SetBounds(24, 290, 556, 24); shortcut.Checked = true; form.Controls.Add(shortcut);
        // 界面语言：安装程序、安装窗口和装好后的圆桌都用它（之后在设置里也能改）
        langLabel = new Label(); langLabel.SetBounds(24, 320, 170, 22); form.Controls.Add(langLabel);
        rZh = new RadioButton(); rZh.Text = "中文"; rZh.SetBounds(196, 318, 90, 24); form.Controls.Add(rZh);
        rEn = new RadioButton(); rEn.Text = "English"; rEn.SetBounds(290, 318, 110, 24); form.Controls.Add(rEn);
        rZh.CheckedChanged += delegate { if (rZh.Checked && !zh) { zh = true; ApplyText(); } };
        rEn.CheckedChanged += delegate { if (rEn.Checked && zh) { zh = false; ApplyText(); } };
        status = new Label(); status.SetBounds(24, 348, 556, 20); status.ForeColor = Color.DimGray; form.Controls.Add(status);
        bar = new ProgressBar(); bar.SetBounds(24, 348, 556, 16); bar.Visible = false; form.Controls.Add(bar);
        var bottom = new Label(); bottom.SetBounds(0, 380, 600, 1); bottom.BackColor = Color.Gainsboro; form.Controls.Add(bottom);
        go = new Button(); go.SetBounds(358, 390, 110, 30); form.Controls.Add(go);
        cancel = new Button(); cancel.SetBounds(476, 390, 104, 30); form.Controls.Add(cancel);
        form.AcceptButton = go; form.CancelButton = cancel;

        if (argDir != null) dir.Text = argDir;
        if (argNoShortcut) shortcut.Checked = false;
        form.Shown += delegate { form.ActiveControl = go; };   // 焦点放在“安装”上（落在语言选项上会把它勾上）
        if (argAuto) form.Shown += delegate { Run(); };
        dir.TextChanged += delegate { ApplyText(); };
        browse.Click += delegate {
            var d = new FolderBrowserDialog();
            d.Description = T("选择安装位置（会在这里放程序文件、你的对话记录和工作文件）", "Choose where to install (program files, chats and work files go here)");
            d.SelectedPath = Directory.Exists(dir.Text) ? dir.Text : "";
            if (d.ShowDialog(form) == DialogResult.OK) {
                string p = d.SelectedPath;
                // 选了一个普通文件夹：在里面建“圆桌”子文件夹；选的本身就是圆桌（或空文件夹）就直接用
                if (!IsInstalled(p) && Directory.Exists(p) && Directory.GetFileSystemEntries(p).Length > 0) p = Path.Combine(p, AppName);
                dir.Text = p;
            }
        };
        cancel.Click += delegate { form.Close(); };
        go.Click += delegate { Run(); };
        ApplyText();
        Application.Run(form);
        if (updateWindow != null) {
            try {
                using (updateWindow) {
                    updateWindow.WaitForExit();
                    Environment.ExitCode = updateWindow.ExitCode;
                    if (updateTarget != null && updateWindow.ExitCode == 0 && InstalledVersion(updateTarget) == version)
                        Register(updateTarget);
                }
            } catch (Exception ex) {
                Environment.ExitCode = 1;
                MessageBox.Show(T("检查更新结果或登记卸载信息时出错：", "Could not verify the update or register the uninstaller: ") +
                                ex.Message, AppName, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            } finally { CleanUpdateFolder(); }
        }
    }

    static string DefaultDir() {
        // 已经装过：用原来的位置（这样再双击就是更新）
        try {
            foreach (var key in new[] { RegKey, LegacyRegKey }) {
                using (var k = Registry.CurrentUser.OpenSubKey(key)) {
                    var loc = k == null ? null : k.GetValue("InstallLocation") as string;
                    if (!string.IsNullOrEmpty(loc) && IsInstalled(loc)) return loc;
                }
            }
        } catch { }
        try {
            var d = new DriveInfo("D");
            if (d.IsReady && d.DriveType == DriveType.Fixed) return @"D:\" + AppName;
        } catch { }
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), AppName);
    }

    static bool IsInstalled(string p) {
        try {
            foreach (var file in new[] { "server.py", "agents.py", "install.ps1", "VERSION.json" }) {
                var path = Path.Combine(p, file);
                EnsureNoLinks(path);
                if (!File.Exists(path)) return false;
            }
            return InstalledVersion(p) != "0.0.0";
        } catch { return false; }
    }

    static void EnsureNoLinks(string path) {
        for (string p = Path.GetFullPath(path); p != null; p = Path.GetDirectoryName(p)) {
            try {
                if ((File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException(T("安装位置包含联接或链接：", "Linked installation path: ") + p);
            } catch (FileNotFoundException) { } catch (DirectoryNotFoundException) { }
        }
    }

    static void CheckNewDirectory(string target) {
        EnsureNoLinks(target);
        if (File.Exists(target) || (Directory.Exists(target) && Directory.GetFileSystemEntries(target).Length != 0)
            || String.Equals(Path.GetPathRoot(target), target, StringComparison.OrdinalIgnoreCase))
            throw new IOException(T("请选择专用的空文件夹。", "Choose a dedicated empty folder."));
    }

    static void ApplyText() {
        if (rZh != null) { rZh.Checked = zh; rEn.Checked = !zh; langLabel.Text = "界面语言 / Language："; }
        bool upd = IsInstalled(dir.Text.Trim());
        string have = upd ? InstalledVersion(dir.Text.Trim()) : "";
        form.Text = T("圆桌 安装程序", "Roundtable Setup");
        title.Text = (upd ? T("更新圆桌", "Update Roundtable") : T("安装圆桌", "Install Roundtable")) + (version != "" ? "  " + version : "");
        sub.Text = T("同时指挥本机的 Claude Code、Codex、Gemini、DeepSeek 一起干活。", "Run Claude Code, Codex, Gemini and DeepSeek on this PC together.");
        lang.Text = zh ? "English" : "中文";
        info.Text = upd
            ? T("这个文件夹里已经装了圆桌 " + have + "，将会更新到 " + version + "：\r\n\r\n  • 只替换程序文件，聊天记录、上传的文件、设置都不会动\r\n  • 更新前自动备份到这个文件夹的 backups\\\r\n  • 圆桌正开着的话会先关掉，更新完自动重新打开",
                "Roundtable " + have + " is already installed here and will be updated to " + version + ":\r\n\r\n  • Only program files are replaced; chats, uploaded files and settings stay\r\n  • A backup goes to the backups\\ folder first\r\n  • If Roundtable is open it is closed first and reopened afterwards")
            : T("将要做的事：\r\n\r\n  • 把圆桌放到下面的文件夹（不需要管理员权限）\r\n  • 检查并安装运行环境（Python、WebView2 等），编译桌面窗口\r\n  • 这台电脑上没装的编程智能体直接跳过；以后可以在 设置 → 账号与安装 里一键安装\r\n\r\n不会替你登录、不会读你的账号凭据、不会改系统安全设置。",
                "This will:\r\n\r\n  • Put Roundtable into the folder below (no administrator rights needed)\r\n  • Check and install the runtime (Python, WebView2, …) and build the desktop window\r\n  • Skip coding agents that are not on this PC; install them later from Settings → Accounts\r\n\r\nIt will not sign in for you, read your credentials or change security settings.");
        foreach (Control c in form.Controls) if ((c.Tag as string) == "dirlabel") c.Text = T("安装位置：", "Install location:");
        browse.Text = T("浏览…", "Browse…");
        shortcut.Text = T("在桌面和开始菜单放“圆桌”图标", "Add a Roundtable icon to the desktop and Start menu");
        shortcut.Visible = !upd;
        go.Text = upd ? T("更新", "Update") : T("安装", "Install");
        cancel.Text = T("取消", "Cancel");
    }

    static string InstalledVersion(string target) {
        try {
            var m = Regex.Match(File.ReadAllText(Path.Combine(target, "VERSION.json"), Encoding.UTF8), "\"version\"\\s*:\\s*\"([^\"]+)\"");
            if (m.Success) return m.Groups[1].Value;
        } catch { }
        return "0.0.0";
    }

    // 比较版本号：a 比 b 新返回 1，一样返回 0，旧返回 -1（只看开头的数字部分，比如 1.5.0）
    public static int CompareVersion(string a, string b) {
        Func<string, Version> parse = s => {
            var m = Regex.Match(s ?? "", "\\d+(\\.\\d+){0,3}");
            Version v;
            if (!m.Success || !Version.TryParse(m.Value.Contains(".") ? m.Value : m.Value + ".0", out v)) return new Version(0, 0);
            return new Version(v.Major, Math.Max(v.Minor, 0), Math.Max(v.Build, 0), Math.Max(v.Revision, 0));
        };
        return Math.Sign(parse(a).CompareTo(parse(b)));
    }

    // 已经装了同样或更新的版本：取消 / 覆盖安装 / 卸载
    static string Choose(string target, string have) {
        string result = "cancel";
        var d = new Form();
        d.Font = form.Font; d.AutoScaleMode = AutoScaleMode.Dpi;
        d.Text = form.Text; d.FormBorderStyle = FormBorderStyle.FixedDialog; d.MaximizeBox = false; d.MinimizeBox = false;
        d.StartPosition = FormStartPosition.CenterParent; d.ClientSize = new Size(520, 210); d.ShowInTaskbar = false;
        var msg = new Label(); msg.SetBounds(20, 18, 480, 120);
        int cmp = CompareVersion(version, have);
        msg.Text = (cmp == 0
            ? T("这台电脑上已经装了同一个版本的圆桌（" + have + "）。", "This version of Roundtable (" + have + ") is already installed.")
            : T("这台电脑上已经装了更新的圆桌（" + have + "），这个安装程序是 " + version + "。", "A newer Roundtable (" + have + ") is already installed; this installer is " + version + "."))
            + "\r\n" + T("位置：", "Location: ") + target + "\r\n\r\n"
            + T("覆盖安装：重新放一遍程序文件（聊天记录、文件、设置都不动，会先备份）。\r\n卸载：从这台电脑上卸载圆桌（会问你要不要保留数据）。",
                "Overwrite: put the program files in again (chats, files and settings stay; a backup is made first).\r\nUninstall: remove Roundtable from this PC (you are asked whether to keep your data).");
        d.Controls.Add(msg);
        var bCancel = new Button(); bCancel.Text = T("取消安装", "Cancel"); bCancel.SetBounds(392, 162, 110, 30);
        var bOver = new Button(); bOver.Text = T("覆盖安装", "Overwrite"); bOver.SetBounds(156, 162, 110, 30);
        var bUn = new Button(); bUn.Text = T("卸载", "Uninstall"); bUn.SetBounds(274, 162, 110, 30);
        bCancel.Click += delegate { result = "cancel"; d.Close(); };
        bOver.Click += delegate { result = "overwrite"; d.Close(); };
        bUn.Click += delegate { result = "uninstall"; d.Close(); };
        d.Controls.Add(bOver); d.Controls.Add(bUn); d.Controls.Add(bCancel);
        d.AcceptButton = bCancel; d.CancelButton = bCancel;
        d.Shown += delegate { bCancel.Focus(); };
        d.ShowDialog(form);
        return result;
    }

    static Stream Payload() {
        var s = typeof(RoundtableSetup).Assembly.GetManifestResourceStream("payload.zip");
        if (s == null) throw new Exception("安装程序里没有安装包（payload.zip）");
        return s;
    }

    static string ReadVersion() {
        using (var z = new ZipArchive(Payload(), ZipArchiveMode.Read)) {
            foreach (var e in z.Entries) {
                if (e.FullName.EndsWith("/VERSION.json") && e.FullName.Split('/').Length == 2) {
                    using (var r = new StreamReader(e.Open(), Encoding.UTF8)) {
                        var m = Regex.Match(r.ReadToEnd(), "\"version\"\\s*:\\s*\"([^\"]+)\"");
                        if (m.Success) return m.Groups[1].Value;
                    }
                }
            }
        }
        return "";
    }

    static string PowerShell() {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe");
    }

    static Process Launch(string args, string cwd) {
        var si = new ProcessStartInfo(PowerShell(), args);
        si.UseShellExecute = false; si.CreateNoWindow = true; si.WorkingDirectory = cwd;
        return Process.Start(si);
    }

    static void CleanUpdateFolder() {
        if (updateFolder == null) return;
        try {
            foreach (string name in new[] { "setup_gui.ps1", "update.ps1", "payload.zip", "uninstall.ps1", "PUBLIC_FILES.txt" })
                File.Delete(Path.Combine(updateFolder, name));
            var toolsDir = Path.Combine(updateFolder, "tools");
            if (Directory.Exists(toolsDir)) {
                File.Delete(Path.Combine(toolsDir, "install_paths.ps1"));
                Directory.Delete(toolsDir, false);
            }
            Directory.Delete(updateFolder, false);
        } catch (IOException) { } catch (UnauthorizedAccessException) { }
        updateFolder = null;
    }

    static void Run() {
        string target = dir.Text.Trim();
        if (target == "") return;
        try { target = Path.GetFullPath(target); } catch { MessageBox.Show(form, T("安装位置不对", "Invalid folder"), form.Text); return; }
        string l = zh ? "zh" : "en";
        go.Enabled = false; browse.Enabled = false; dir.Enabled = false;
        try {
            EnsureNoLinks(target);
            if (IsInstalled(target)) {
                string have = InstalledVersion(target);
                bool force = false;
                if (CompareVersion(version, have) <= 0) {
                    // 安装包不比已装的新：让用户选 取消 / 覆盖安装 / 卸载
                    string pick = Choose(target, have);
                    if (pick == "uninstall") {
                        updateFolder = Path.Combine(Path.GetTempPath(), "roundtable-setup-" + Guid.NewGuid().ToString("N"));
                        Directory.CreateDirectory(updateFolder);
                        Extract(updateFolder, new[] { "uninstall.ps1", "PUBLIC_FILES.txt", "tools/install_paths.ps1" });
                        string un = Path.Combine(updateFolder, "uninstall.ps1");
                        updateWindow = Launch("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + un +
                                              "\" -InstallRoot \"" + Path.Combine(target, ".") + "\"", updateFolder);
                        form.Close();
                        return;
                    }
                    if (pick != "overwrite") { form.Close(); return; }
                    force = true;
                }
                // 从临时目录运行随包的更新器；安装目录的所有改动均经过同一次预检、加锁和回滚流程。
                updateFolder = Path.Combine(Path.GetTempPath(), "roundtable-setup-" + Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(updateFolder);
                string zip = Path.Combine(updateFolder, "payload.zip");
                using (var o = File.Create(zip)) using (var payload = Payload()) payload.CopyTo(o);
                Extract(updateFolder, new[] { "setup_gui.ps1", "update.ps1" });
                updateTarget = target;
                updateWindow = Launch("-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + Path.Combine(updateFolder, "setup_gui.ps1") +
                       "\" -Mode update -Auto -Lang " + l + (force ? " -Force" : "") + " -Zip \"" + zip +
                       "\" -InstallRoot \"" + Path.Combine(target, ".") + "\"", target);
                form.Close();
                return;
            }
            CheckNewDirectory(target);
            Directory.CreateDirectory(target);
            status.Visible = false; bar.Visible = true;
            Extract(target, null);
            Register(target);
            Launch("-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + Path.Combine(target, "setup_gui.ps1") +
                   "\" -Mode install -Auto -Lang " + l + (shortcut.Checked ? "" : " -NoShortcut"), target);
            form.Close();
        } catch (Exception ex) {
            if (updateWindow == null) CleanUpdateFolder();
            bar.Visible = false; status.Visible = true;
            status.ForeColor = Color.Firebrick;
            status.Text = T("出错了：", "Error: ") + ex.Message;
            go.Enabled = true; browse.Enabled = true; dir.Enabled = true;
        }
    }

    // 把安装包解压到 target（去掉压缩包里最外层的“圆桌/”）；only 不为空时只解这几个文件
    static void Extract(string target, string[] only) {
        using (var z = new ZipArchive(Payload(), ZipArchiveMode.Read)) {
            int n = 0, total = z.Entries.Count;
            string root = Path.GetFullPath(target).TrimEnd('\\') + "\\";
            foreach (var e in z.Entries) {
                n++;
                int i = e.FullName.IndexOf('/');
                string rel = i >= 0 ? e.FullName.Substring(i + 1) : e.FullName;
                if (rel == "" || rel.EndsWith("/")) continue;
                if (only != null && Array.IndexOf(only, rel) < 0) continue;
                string dest = Path.GetFullPath(Path.Combine(target, rel.Replace('/', '\\')));
                if (!dest.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("Invalid package path");
                EnsureNoLinks(dest);
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                e.ExtractToFile(dest, false);
                if (only == null && (n % 10 == 0 || n == total)) { bar.Value = Math.Min(100, n * 100 / total); Application.DoEvents(); }
            }
        }
    }

    // 登记到“设置 → 应用 → 已安装的应用”（只写当前用户的注册表，不需要管理员）
    static void Register(string target) {
        var existing = Registry.CurrentUser.OpenSubKey(RegKey, true);
        using (var k = existing ?? Registry.CurrentUser.CreateSubKey(RegKey)) {
            string prior = k.GetValue("InstallLocation") as string;
            if (existing != null) {
                if (String.IsNullOrWhiteSpace(prior)) return;
                EnsureNoLinks(prior);
                if (!String.Equals(Path.GetFullPath(prior).TrimEnd('\\'), Path.GetFullPath(target).TrimEnd('\\'),
                                   StringComparison.OrdinalIgnoreCase)) return;
            }
            k.SetValue("DisplayName", AppName);
            k.SetValue("DisplayVersion", version);
            k.SetValue("Publisher", AppName);
            k.SetValue("InstallLocation", target);
            k.SetValue("DisplayIcon", Path.Combine(target, @"static\icon.ico"));
            k.SetValue("UninstallString", "\"" + PowerShell() + "\" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" +
                       Path.Combine(target, "uninstall.ps1") + "\"");
            k.SetValue("NoModify", 1, RegistryValueKind.DWord);
            k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
        try {
            string old = null;
            using (var k = Registry.CurrentUser.OpenSubKey(LegacyRegKey)) { if (k != null) old = k.GetValue("InstallLocation") as string; }
            if (old != null && string.Equals(Path.GetFullPath(old).TrimEnd('\\'), Path.GetFullPath(target).TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                Registry.CurrentUser.DeleteSubKeyTree(LegacyRegKey, false);
        } catch { }
    }
}
