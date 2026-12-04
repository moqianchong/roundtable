# 在桌面（和开始菜单）创建“圆桌”快捷方式：双击即启动服务并打开页面，关掉页面后服务自动退出。
# 用法：右键“使用 PowerShell 运行”，或在终端里执行  powershell -ExecutionPolicy Bypass -File install_shortcut.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $root 'tools/install_paths.ps1')
Assert-InstallPath $root
$server = Join-Path $root 'server.py'
$icon = Join-Path $root 'static\icon.ico'

$py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $py) {
    $python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
    if ($python) { $cand = Join-Path (Split-Path $python) 'pythonw.exe'; if (Test-Path $cand) { $py = $cand } else { $py = $python } }
}
if (-not $py) { Write-Host '没有找到 Python，请先安装 Python 3。'; exit 1 }
if (-not (Test-Path $icon)) { & $py (Join-Path $root 'make_icon.py') | Out-Null }

# 优先用编译好的 圆桌.exe（独立窗口，dock / 任务栏能正确识别）；没有就先编译，编译不了再退回 pythonw
$exe = Join-Path $root 'app\圆桌.exe'
if (-not (Test-Path $exe)) {
    try { & (Join-Path $root 'host\build.ps1') | Out-Host } catch { Write-Host "编译窗口程序失败，改用 pythonw：$_" }
}
$shell = New-Object -ComObject WScript.Shell
$targets = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) '圆桌.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Programs')) '圆桌.lnk')
)
foreach ($lnk in $targets) {
    Assert-InstallPath $lnk
    $s = $shell.CreateShortcut($lnk)
    if ((Test-Path -LiteralPath $lnk) -and -not (Test-InstallShortcut $s $root)) {
        Write-Host "保留已有的其他快捷方式：$lnk"
        continue
    }
    if (Test-Path $exe) { $s.TargetPath = $exe; $s.Arguments = '' }
    else { $s.TargetPath = $py; $s.Arguments = "`"$server`" --app" }
    $s.WorkingDirectory = $root
    # 图标取自 圆桌.exe 本身：开始屏幕 / 任务栏按“文件路径 + 序号”缓存图标，指向 exe 时换图标后重新编译就会刷新
    if (Test-Path $exe) { $s.IconLocation = "$exe,0" } else { $s.IconLocation = "$icon,0" }
    $s.Description = '圆桌：同时指挥本机的 Claude Code、Codex、Gemini、DeepSeek'
    $s.Save()
    Write-Host "已创建：$lnk"
}
