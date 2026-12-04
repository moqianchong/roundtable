# 默认保留全部数据。-DeleteData 只删除明确属于本安装的设置、会话索引、聊天记录和日志。
param([switch]$Quiet, [switch]$DeleteData, [string]$InstallRoot = $PSScriptRoot)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tools/install_paths.ps1')
$Root = [IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
$zh = (Get-UICulture).Name -like 'zh*'
function T($c, $e) { if ($zh) { $c } else { $e } }
function Ask($msg, $icon = 'Question', $default = 'Button1') {
    if ($Quiet) { return $true }
    return [Windows.Forms.MessageBox]::Show($msg, $title, 'YesNo', $icon, $default) -eq 'Yes'
}
function Tell($msg, $icon = 'Information') {
    if ($Quiet) { Write-Host $msg } else { [void][Windows.Forms.MessageBox]::Show($msg, $title, 'OK', $icon) }
}

function Owned-Path([string]$rel) {
    $parts = $rel.Replace('\','/').Split('/')
    foreach ($part in $parts) {
        if (-not $part -or $part -eq '.' -or $part -eq '..' -or $part -match '[\x00-\x1f<>:"|?*]|[. ]$' -or
            $part -match '^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(\.|$)') { throw "清单路径无效：$rel" }
    }
    $full = [IO.Path]::GetFullPath([IO.Path]::Combine($Root, ($parts -join '\')))
    if (-not $full.StartsWith($Root + '\',[StringComparison]::OrdinalIgnoreCase)) { throw "路径超出安装目录：$rel" }
    Assert-InstallPath $full
    return $full
}

function Read-List([string]$path) {
    Assert-InstallPath $path
    if ([IO.File]::Exists($path)) {
        foreach ($line in [IO.File]::ReadAllLines($path)) {
            if ($line -and -not $line.StartsWith('#')) { $line.Replace('\','/') }
        }
    }
}

# 配置的项目目录可能与程序目录重叠。无法确定归属时保留。
function Is-UserDirectory([string]$path) {
    foreach ($dir in $userDirs) {
        if ($path -ieq $dir -or $path.StartsWith($dir + '\',[StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}
function Remove-InstallIntegration {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($dir in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {
        if (-not $dir) { continue }
        foreach ($name in '圆桌.lnk','三方会谈.lnk') {
            $link = Join-Path $dir $name
            if (-not [IO.File]::Exists($link)) { continue }
            try {
                Assert-InstallPath $link
                if (Test-InstallShortcut ($shell.CreateShortcut($link)) $Root) { [IO.File]::Delete($link) }
            } catch { Write-Warning $_.Exception.Message }
        }
    }
    foreach ($name in 'Roundtable','SanfangHuitan') {
        $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$name"
        $location = (Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue).InstallLocation
        if (Test-SameInstallPath $location $Root) { Remove-Item -LiteralPath $key -Recurse -Force }
    }
}
function Get-InstalledProgramFiles {
    $public = @(Read-List (Join-Path $PSScriptRoot 'PUBLIC_FILES.txt'))
    if (-not $public.Count) { throw '缺少受控程序文件表 PUBLIC_FILES.txt，已停止卸载。' }
    # 新版安装程序可能从临时目录卸载旧版。以目标自己的清单确定它实际拥有的文件。
    $manifest = Owned-Path 'MANIFEST.txt'
    $hasManifest = [IO.File]::Exists($manifest)
    $source = if ($hasManifest) { $manifest } else { Owned-Path 'PUBLIC_FILES.txt' }
    $installed = @(Read-List $source)
    if ($installed -notcontains 'server.py' -or $installed -notcontains 'agents.py') {
        throw '无法从目标安装的 MANIFEST.txt 或 PUBLIC_FILES.txt 确认文件归属。请先恢复原版本的清单。'
    }
    # 两种已发行的旧包还含旧宿主源码或图标，仍须旧安装清单列名方可移除。
    @($public + 'host/SanfangHost.cs' + 'static/gpt.ico') | Where-Object { $installed -contains $_ }
    if ($hasManifest) { 'MANIFEST.txt' }
    # 安装时编译的文件不在包清单中。新旧名称仅归生成它的那版宿主所有。
    if ($installed -contains 'host/RoundtableHost.cs') { 'app/圆桌.exe' }
    if ($installed -contains 'host/SanfangHost.cs') { 'app/三方会谈.exe' }
    if ($installed -contains 'host/RoundtableHost.cs' -or $installed -contains 'host/SanfangHost.cs') {
        'app/Microsoft.Web.WebView2.Core.dll','app/Microsoft.Web.WebView2.WinForms.dll','app/WebView2Loader.dll'
    }
    if ($installed -contains 'tools/open_app.cs') { 'tools/open_app.exe' }
}
function Remove-InstallFiles([bool]$wipe, [string[]]$safe) {
    $userDirs = @()
    foreach ($name in 'workspace','worktrees','plugins','backups','.git','dist',
                         '圆桌claude','圆桌codex','圆桌gemini','圆桌deepseek',
                         '三方会谈claude','三方会谈codex','三方会谈gemini','三方会谈deepseek') {
        $userDirs += Join-Path $Root $name
    }
    $cfg = Owned-Path 'config.json'
    if ([IO.File]::Exists($cfg)) {
        $settings = [IO.File]::ReadAllText($cfg) | ConvertFrom-Json
        $projects = @($settings.workspace)
        if ($settings.agents) { $projects += @($settings.agents.PSObject.Properties | ForEach-Object { $_.Value.project_dir }) }
        foreach ($dir in $projects) {
            if ($dir) { $userDirs += [IO.Path]::GetFullPath([IO.Path]::Combine($Root,$dir)).TrimEnd('\') }
        }
    }
    if ($wipe) {
        $safe += @('config.json','sessions.json','sessions.old.json','data/version.json','data/templates.json','data/server.log')
        $jobs = Owned-Path 'data/jobs'
        if ([IO.Directory]::Exists($jobs)) {
            $safe += @(Get-ChildItem -LiteralPath $jobs -File -Force | Where-Object { $_.Name -match '^[a-f0-9]{32}\.json$' } |
                      ForEach-Object { 'data/jobs/' + $_.Name })
        }
    }
    # 所有删除候选先做完整路径检查；遇到链接时保留该路径并继续处理其他已知程序文件。
    $targets = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $parents = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($rel in $safe) {
        try { $p = Owned-Path $rel } catch { Write-Warning $_.Exception.Message; continue }
        if ((Is-UserDirectory $p) -or -not [IO.File]::Exists($p)) { continue }
        [void]$targets.Add($p)
        $dir = [IO.Path]::GetDirectoryName($p)
        while ($dir -ine $Root) { [void]$parents.Add($dir); $dir = [IO.Path]::GetDirectoryName($dir) }
    }
    foreach ($p in $targets) { Assert-InstallPath $p; [IO.File]::Delete($p) }
    foreach ($dir in @($parents | Sort-Object Length -Descending) + @($Root)) {
        Assert-InstallPath $dir
        if ([IO.Directory]::Exists($dir) -and -not [IO.Directory]::GetFileSystemEntries($dir).Length) {
            [IO.Directory]::Delete($dir, $false)
        }
    }
}
function Invoke-Uninstall {
    Assert-InstallPath $Root
    if ($Root.Length -le 3 -or -not [IO.File]::Exists((Owned-Path 'server.py')) -or -not [IO.File]::Exists((Owned-Path 'agents.py'))) { throw '不是圆桌安装目录' }
    Add-Type -AssemblyName System.Windows.Forms
    $title = T '卸载圆桌' 'Uninstall Roundtable'
    if (-not (Ask (T "要卸载圆桌吗？位置：$Root" "Uninstall Roundtable from $Root?"))) { return }
    $wipe = $DeleteData -or (-not $Quiet -and (Ask (T "也删除本安装的设置、会话索引、聊天记录和日志吗？工作区、项目、上传、备份和本机插件会保留在 $Root。" "Also remove settings, session indexes, chats and logs? Workspaces, projects, uploads, backups and plugins will stay in $Root.") 'Warning' 'Button2'))
    # 和更新器共用同一安装互斥锁，避免两个维护进程相互关闭或移除文件。
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $key = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Root.ToUpperInvariant()))).Replace('-', '') }
    finally { $sha.Dispose() }
    $guard = [Threading.Mutex]::new($false, "Global\Roundtable.Update.$key")
    $ownsGuard = $false
    try {
        try { $ownsGuard = $guard.WaitOne(0) } catch [Threading.AbandonedMutexException] { $ownsGuard = $true }
        if (-not $ownsGuard) { throw '此安装目录正在维护，请稍后重试。' }
        $files = @(Get-InstalledProgramFiles)
        $exes = @($files | Where-Object { $_ -in 'app/圆桌.exe','app/三方会谈.exe' } | ForEach-Object { Owned-Path $_ })
        Remove-StoppedInstall $exes $wipe $files
    } finally {
        if ($ownsGuard) { $guard.ReleaseMutex() }
        $guard.Dispose()
    }
    Tell (T "卸载完成。保留的文件仍在 $Root。" "Uninstalled. Any retained files remain in $Root.")
}
function Remove-StoppedInstall($exes, [bool]$wipe, [string[]]$files) {
    $mine = { Get-Process -Name '圆桌','三方会谈' -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $exes -icontains $_.Path } }
    if (& $mine) {
        foreach ($p in @(& $mine)) { & $p.Path --exit }
        $deadline = (Get-Date).AddSeconds(90)
        while ((& $mine) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
        if (& $mine) { throw '圆桌仍在运行，请先退出后重试。' }
    }
    Set-Location -LiteralPath ([IO.Path]::GetTempPath())
    $data = Owned-Path 'data'
    $lockPath = Owned-Path 'data/jobs.lock'
    $hadData = [IO.Directory]::Exists($data)
    $hadLock = [IO.File]::Exists($lockPath)
    [IO.Directory]::CreateDirectory($data) | Out-Null
    $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'ReadWrite')
    try {
        $lock.Lock(0, 1)
        Remove-InstallFiles $wipe $files
        Remove-InstallIntegration
    } finally {
        $lock.Dispose()
    }
    if (-not $hadLock) { Assert-InstallPath $lockPath; [IO.File]::Delete($lockPath) }
    if (-not $hadData -and -not [IO.Directory]::GetFileSystemEntries($data).Length) { [IO.Directory]::Delete($data, $false) }
    if (-not [IO.Directory]::GetFileSystemEntries($Root).Length) { [IO.Directory]::Delete($Root, $false) }
}
if ($MyInvocation.InvocationName -ne '.') { Invoke-Uninstall }
