# 圆桌离线更新。
# 当前只支持显式指定可信本地 ZIP；-Yes 跳过脚本确认；-NoRestart 成功后不启动；-Force 允许降级。
param(
    [string]$Zip = '',
    [switch]$CheckOnly,
    [switch]$Yes,
    [switch]$NoRestart,
    [switch]$Force,
    [string]$InstallRoot = ''
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
if (-not $InstallRoot) { $InstallRoot = $PSScriptRoot }
$Root = (Get-Item -Force -LiteralPath $InstallRoot).FullName
if ($Root -eq [IO.Path]::GetPathRoot($Root) -or -not [IO.Directory]::Exists($Root)) { throw '安装目录无效' }
$Root = $Root.TrimEnd('\','/')
if ($Zip) { $Zip = (Resolve-Path -LiteralPath $Zip).ProviderPath }
Set-Location -LiteralPath $Root
function Say($tag, $msg) { Write-Host ("[{0}] {1}" -f $tag, $msg) }
function Fail($msg) { throw $msg }

$Protected = @('config.json', 'data/', 'workspace/', 'worktrees/', 'backups/', 'app/',
               '圆桌claude/', '圆桌codex/', '圆桌gemini/', '圆桌deepseek/', 'dist/', '.git/',
               '三方会谈claude/', '三方会谈codex/', '三方会谈gemini/', '三方会谈deepseek/', 'plugins/')
function Is-Protected([string]$rel) {
    foreach ($item in $Protected) {
        $name = $item.TrimEnd('/')
        if ($rel -ieq $name -or $rel.StartsWith("$name/", [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return ($rel -match '^(sessions[^/]*\.json)(/|$)|(^|/)__pycache__(/|$)|\.pyc$')
}

function Relative-Name([string]$name) {
    $name = $name.Replace('\','/')
    foreach ($s in $name.Split('/')) {
        if (-not $s -or $s -eq '.' -or $s -eq '..' -or $s -match '[\x00-\x1f<>:"|?*]|[. ]$' -or
            $s -match '^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(\.|$)') {
            throw "文件清单或压缩包中出现无效的相对路径：$name"
        }
    }
    return $name
}

function File-Attributes([string]$path) {
    try { return [IO.File]::GetAttributes($path) }
    catch [IO.FileNotFoundException] { return $null }
    catch [IO.DirectoryNotFoundException] { return $null }
}

# 检查文件及祖先，再用得到的同一绝对路径操作；更新不跟随目录联接和符号链接。
function Checked-Path([string]$base, [string]$name) {
    $path = [IO.Path]::GetFullPath([IO.Path]::Combine($base, (Relative-Name $name)))
    if (-not $path.StartsWith($base.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "文件路径超出更新目录：$name"
    }
    $p = $path
    while ($p) {
        $attr = File-Attributes $p
        if ($null -ne $attr) {
            if (($attr -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw "更新路径包含联接或链接：$p" }
            if ($p -ne $path -and ($attr -band [IO.FileAttributes]::Directory) -eq 0) { throw "预期是目录：$p" }
        }
        $p = [IO.Path]::GetDirectoryName($p)
    }
    return $path
}

function Read-Version([string]$dir) {
    $p = Checked-Path $dir 'VERSION.json'
    if (-not [IO.File]::Exists($p)) { return [pscustomobject]@{version='0.0.0'; repo=''} }
    $v = Get-Content -LiteralPath $p -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not ("$($v.version)" -match '^[vV]?\d+(\.\d+){1,3}([+-][A-Za-z0-9.-]+)?$')) { throw 'VERSION.json 中的版本号无效' }
    return $v
}
function Ver([string]$s) { return [version](($s -replace '^[vV]', '') -replace '[^0-9.].*$', '') }

function Read-Manifest([string]$base, [bool]$infer, [string]$listName = 'MANIFEST.txt') {
    $mf = Checked-Path $base $listName
    if ([IO.Directory]::Exists($mf)) { throw "清单位置是目录：$mf" }
    if ([IO.File]::Exists($mf)) { $lines = [IO.File]::ReadAllLines($mf) }
    elseif ($infer) {
        $lines = Get-ChildItem -LiteralPath $base -Recurse -Force -File | ForEach-Object { $_.FullName.Substring($base.Length + 1) }
    } else { return }
    $seen = @{}
    foreach ($line in $lines) {
        if (-not $line.Trim() -or $line.StartsWith('#')) { continue }
        $rel = Relative-Name $line
        if ($seen.ContainsKey($rel)) { throw "清单路径重复：$rel" }
        $seen[$rel] = $true
        if ($rel -ine 'MANIFEST.txt' -and -not (Is-Protected $rel)) { $rel }
    }
}

function Unpack-Release([string]$package, [string]$out) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $arc = [IO.Compression.ZipFile]::OpenRead($package)
    try {
        $seen = @{}
        foreach ($entry in $arc.Entries) {
            $rel = Relative-Name ($entry.FullName.Replace('\','/').TrimEnd('/'))
            if ($seen.ContainsKey($rel)) { throw "压缩包路径重复：$rel" }
            $seen[$rel] = $true
        }
        [IO.Compression.ZipFileExtensions]::ExtractToDirectory($arc, $out)
    } finally { $arc.Dispose() }
    if ([IO.File]::Exists((Join-Path $out 'server.py'))) { return $out }
    $roots = @(Get-ChildItem -LiteralPath $out -Force -Directory | Where-Object { [IO.File]::Exists((Join-Path $_.FullName 'server.py')) })
    if ($roots.Count -ne 1) { throw '找不到唯一的圆桌程序根目录' }
    return $roots[0].FullName
}

function Copy-DataDirectory([string]$source, [string]$dest, [bool]$top) {
    [IO.Directory]::CreateDirectory($dest) | Out-Null
    foreach ($entry in Get-ChildItem -LiteralPath $source -Force) {
        if ($top -and $entry.Name -in 'webview', 'webview2', 'jobs.lock') { continue }
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "数据备份遇到链接，请先核实该目录：$($entry.FullName)" }
        $to = Join-Path $dest $entry.Name
        if ($entry.PSIsContainer) { Copy-DataDirectory $entry.FullName $to $false }
        else { [IO.File]::Copy($entry.FullName, $to) }
    }
}

# 先在目标同一目录写完整文件，再安装到正式名称。读写失败不会截短旧文件。
function Install-File([string]$from, [string]$name, [switch]$NewOnly) {
    $to = Checked-Path $Root $name
    $dir = [IO.Path]::GetDirectoryName($to)
    [IO.Directory]::CreateDirectory($dir) | Out-Null
    $part = Join-Path $dir ('.roundtable-' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::Copy($from, $part)
        if (-not $NewOnly -and [IO.File]::Exists($to)) { [IO.File]::Replace($part, $to, [NullString]::Value) }
        else { [IO.File]::Move($part, $to) }
    } finally { if ([IO.File]::Exists($part)) { [IO.File]::Delete($part) } }
}

$cur = Read-Version $Root
foreach ($name in 'server.py','agents.py') {
    if (-not [IO.File]::Exists((Checked-Path $Root $name))) { throw "不是已有的圆桌安装目录：$Root" }
}
Say '当前' "版本 $($cur.version)（$Root）"
$tempBase = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
$tmp = Join-Path $tempBase ('roundtable-update-' + [guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($tmp) | Out-Null
$guard = $null
$ownsGuard = $false
$serviceLock = $null
$keepRecovery = $false
try {

    if (-not $Zip) {
        Fail '在线更新尚未启用。请只使用已核实的本地安装包：update.ps1 -Zip 路径'
    } elseif ($CheckOnly) {
        Fail '用本地安装包更新时请移除 -CheckOnly'
    }
    if (-not (Test-Path -LiteralPath $Zip)) { Fail "找不到安装包：$Zip" }


    # 同一安装目录的更新不排队。第二份脚本不能关闭正在由第一份更新的宿主。
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $key = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Root.ToUpperInvariant()))).Replace('-', '') }
    finally { $sha.Dispose() }
    $guard = [Threading.Mutex]::new($false, "Global\Roundtable.Update.$key")
    try { $ownsGuard = $guard.WaitOne(0) } catch [Threading.AbandonedMutexException] { $ownsGuard = $true }
    if (-not $ownsGuard) { throw '此安装目录正在更新，请等当前更新结束' }
    $cur = Read-Version $Root

    # 保护配置在本安装目录内部的自定义工作区和成员项目文件夹。
    $cfgPath = Checked-Path $Root 'config.json'
    if ([IO.File]::Exists($cfgPath)) {
        $cfg = Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $privateDirs = @($cfg.workspace)
        if ($cfg.agents) { $privateDirs += @($cfg.agents.PSObject.Properties | ForEach-Object { $_.Value.project_dir }) }
        foreach ($dir in $privateDirs) {
            if (-not $dir) { continue }
            $full = [IO.Path]::GetFullPath([IO.Path]::Combine($Root, $dir)).TrimEnd('\')
            if ($full.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase)) {
                $Protected += $full.Substring($Root.Length + 1).Replace('\','/') + '/'
            }
        }
    }

    $ex = Join-Path $tmp 'unpacked'
    $src = Unpack-Release $Zip $ex
    $newFiles = @(Read-Manifest $src $true)
    foreach ($name in 'agents.py', 'server.py', 'install.ps1', 'VERSION.json') {
        if ($newFiles -notcontains $name) { throw "安装包或文件清单缺少 $name" }
    }
    $new = Read-Version $src
    Say '新版' "版本 $($new.version)"
    if ((Ver $new.version) -lt (Ver $cur.version) -and -not $Force) { throw "安装包比当前版本旧；确实要降级请加 -Force" }

    $tokens = $parseErrors = $null
    $installAst = [Management.Automation.Language.Parser]::ParseFile((Checked-Path $src 'install.ps1'), [ref]$tokens, [ref]$parseErrors)
    if ($parseErrors.Count) { throw "安装包的 install.ps1 无法解析：$($parseErrors[0].Message)" }
    $phasedInstall = $installAst.ParamBlock -and ($installAst.ParamBlock.Parameters.Name.VariablePath.UserPath -contains 'UpdatePhase')

    $hasInstallManifest = [IO.File]::Exists((Checked-Path $Root 'MANIFEST.txt'))
    $oldFiles = @(Read-Manifest $Root $false)
    $owned = $oldFiles
    if (-not $hasInstallManifest) {
        # 源码安装没有包内清单，用旧源码自己的清单确认哪些现有文件允许替换。
        $owned = @(Read-Manifest $Root $false 'PUBLIC_FILES.txt')
        if (-not $owned.Count) { throw '缺少旧安装的 MANIFEST.txt 或 PUBLIC_FILES.txt，无法确认文件归属。请从原版本恢复其清单，或另选空目录安装。' }
    }
    foreach ($rel in $newFiles) {
        if (-not [IO.File]::Exists((Checked-Path $src $rel))) { throw "清单列出的文件不存在：$rel" }
    }
    $gone = @($oldFiles | Where-Object { $newFiles -notcontains $_ })
    $generated = @('app/圆桌.exe', 'app/三方会谈.exe', 'app/Microsoft.Web.WebView2.Core.dll',
                   'app/Microsoft.Web.WebView2.WinForms.dll', 'app/WebView2Loader.dll', 'tools/open_app.exe')
    # 1.x 和 2.x 构建的宿主名称不同；另一个名称可能属于用户自己的程序。
    $hasCurrentHost = $owned -contains 'host/RoundtableHost.cs'
    $hasLegacyHost = $owned -contains 'host/SanfangHost.cs'
    $ownedGenerated = @(
        if ($hasCurrentHost) { 'app/圆桌.exe' }
        if ($hasLegacyHost) { 'app/三方会谈.exe' }
        if ($hasCurrentHost -or $hasLegacyHost) {
            'app/Microsoft.Web.WebView2.Core.dll','app/Microsoft.Web.WebView2.WinForms.dll','app/WebView2Loader.dll'
        }
        if ($owned -contains 'tools/open_app.cs') { 'tools/open_app.exe' }
    )
    $managed = @(($newFiles + $gone + $generated + @('MANIFEST.txt')) | Sort-Object -Unique)
    foreach ($rel in $managed) {
        $p = Checked-Path $Root $rel
        $attr = File-Attributes $p
        if ($null -ne $attr -and $rel -ne 'MANIFEST.txt' -and $owned -notcontains $rel -and $ownedGenerated -notcontains $rel) {
            throw "新版文件与旧清单以外的现有路径重名：$rel。请先移动或改名该路径，再重试更新。"
        }
        if ($null -ne $attr -and ($attr -band ([IO.FileAttributes]::Directory -bor [IO.FileAttributes]::ReadOnly))) {
            throw "程序文件位置为目录或文件为只读：$p"
        }
    }
    $lockPath = Checked-Path $Root 'data/jobs.lock'
    $backupDir = Checked-Path $Root 'backups'
    if ([IO.Directory]::Exists($lockPath) -or [IO.File]::Exists($backupDir)) { throw '安装目录中的服务锁或备份位置无效' }
    $mf = Checked-Path $src 'MANIFEST.txt'
    if (-not [IO.File]::Exists($mf)) { [IO.File]::WriteAllLines($mf, [string[]]$newFiles, [Text.UTF8Encoding]::new($false)) }

    if (-not $Yes) {
        $answer = Read-Host "把圆桌从 $($cur.version) 更新到 $($new.version)？[Y/n]"
        if ($answer -and $answer -notmatch '^[yY]') { Say '取消' '没有更新'; exit 0 }
    }

    $hostExe = Join-Path $Root 'app\圆桌.exe'
    $exes = @($hostExe, (Join-Path $Root 'app\三方会谈.exe'))
    $mine = { Get-Process -Name '圆桌','三方会谈' -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ($exes -icontains $_.Path) } }
    $running = @(& $mine)
    if ($running.Count) {
        Say '关闭' '请在圆桌确认退出；取消退出将停止更新'
        foreach ($p in $running) { & $p.Path --exit }
        $deadline = (Get-Date).AddSeconds(120)
        while ((& $mine) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
        if (& $mine) { throw '圆桌还在运行，已停止更新' }
    }

    # 使用 server.acquire_data_lock 相同的首字节锁，持有至程序替换、编译或回滚结束。
    # 若原桌面进程刚退出，给它的后端一个有界的释放时间。控制台服务不会被终止。
    $deadline = (Get-Date).AddSeconds($(if ($running.Count) { 5 } else { 0 }))
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($lockPath)) | Out-Null
    do {
        try {
            $serviceLock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'ReadWrite')
            $serviceLock.Lock(0, 1)
            break
        } catch {
            if ($serviceLock) { $serviceLock.Dispose(); $serviceLock = $null }
            if ((Get-Date) -ge $deadline) { throw "无法取得本安装目录的服务锁，已停止更新。请检查权限并退出控制台服务。$($_.Exception.Message)" }
            Start-Sleep -Milliseconds 250
        }
    } while ($true)

    $stage = Join-Path $tmp 'backup'
    [IO.Directory]::CreateDirectory($stage) | Out-Null
    $sessionFiles = @(Get-ChildItem -LiteralPath $Root -Filter 'sessions*.json' -File -Force | ForEach-Object { $_.Name })
    foreach ($f in @('config.json','VERSION.json','MANIFEST.txt') + $sessionFiles) {
        $p = Checked-Path $Root $f
        if ([IO.File]::Exists($p)) { [IO.File]::Copy($p, (Join-Path $stage $f)) }
    }
    Copy-DataDirectory (Checked-Path $Root 'data') (Join-Path $stage 'data') $true
    # 源码安装可能仍有未提交的程序改动，随数据备份保存实际将要替换的原文件。
    $gitMarker = Checked-Path $Root '.git'
    $previous = if ([IO.Directory]::Exists($gitMarker) -or [IO.File]::Exists($gitMarker)) {
        Join-Path $stage 'program-before'
    } else { Join-Path $tmp 'program-before' }
    $existed = @{}
    foreach ($rel in $managed) {
        $path = Checked-Path $Root $rel
        if ([IO.File]::Exists($path)) {
            $copy = Join-Path $previous $rel
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($copy)) | Out-Null
            [IO.File]::Copy($path, $copy)
            $existed[$rel] = $true
        }
    }

    [IO.Directory]::CreateDirectory($backupDir) | Out-Null
    $stamp = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
    $bk = Checked-Path $backupDir "更新前备份-$(Ver $cur.version)-$stamp.zip"
    $backupPart = "$bk.tmp"
    try {
        [IO.Compression.ZipFile]::CreateFromDirectory($stage, $backupPart)
        [IO.File]::Move($backupPart, $bk)
    } finally { if ([IO.File]::Exists($backupPart)) { [IO.File]::Delete($backupPart) } }
    Say '备份' $bk

    $touched = [Collections.Generic.List[string]]::new()
    try {
        foreach ($rel in $newFiles) {
            if ($rel -ieq 'VERSION.json') { continue }
            Install-File (Join-Path $src $rel) $rel -NewOnly:($owned -notcontains $rel)
            $touched.Add($rel)
        }
        foreach ($rel in $gone) {
            if ($existed.ContainsKey($rel)) {
                [IO.File]::Delete((Checked-Path $Root $rel))
                $touched.Add($rel)
            }
        }
        Say '安装' '检查依赖并编译窗口程序'
        foreach ($rel in $generated) { if (-not $touched.Contains($rel)) { $touched.Add($rel) } }
        $installArgs = @('-Yes', '-Agents', 'none', '-NoShortcut', '-SkipPoppler')
        if ($phasedInstall) { $installArgs += @('-UpdatePhase','prepare') }
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'install.ps1') @installArgs | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "安装脚本退出码 $LASTEXITCODE" }

        # 改名升级：只有旧版本会生成这个文件，而且新宿主已就绪，才清理旧产物。
        if ($hasLegacyHost -and $newFiles -contains 'host/RoundtableHost.cs' -and
            $newFiles -notcontains 'host/SanfangHost.cs' -and $existed.ContainsKey('app/三方会谈.exe') -and
            [IO.File]::Exists((Checked-Path $Root 'app/圆桌.exe'))) {
            [IO.File]::Delete((Checked-Path $Root 'app/三方会谈.exe'))
        }

        # 发布版本号与清单是最后一步，两者也参与回滚。
        foreach ($rel in 'MANIFEST.txt','VERSION.json') {
            Install-File (Join-Path $src $rel) $rel -NewOnly:($rel -eq 'MANIFEST.txt' -and -not $hasInstallManifest)
            $touched.Add($rel)
        }
    } catch {
        $originalError = $_.Exception.Message
        $problems = @()
        foreach ($rel in $touched) {
            try {
                if ($existed.ContainsKey($rel)) { Install-File (Join-Path $previous $rel) $rel }
                else {
                    $target = Checked-Path $Root $rel
                    if ($null -ne (File-Attributes $target)) { [IO.File]::Delete($target) }
                }
            } catch { $problems += "$rel ($($_.Exception.Message))" }
        }
        if ($problems.Count) {
            $keepRecovery = $true
            throw "更新失败：$originalError。以下文件未能还原，请保留恢复目录 $tmp。$($problems -join '；')"
        }
        throw "更新失败，程序文件已还原。$originalError"
    }

    if ($phasedInstall) {
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'install.ps1') -UpdatePhase finalize | Out-Host
        if ($LASTEXITCODE -ne 0) { Say '提示' '程序已更新；旧快捷方式或卸载登记迁移未完成' }
    }
    $rk = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Roundtable'
    try { if ((Get-ItemProperty $rk -ErrorAction Stop).InstallLocation -ieq $Root) { Set-ItemProperty $rk DisplayVersion $new.version } } catch {}
    Say 'OK' "已更新到 $($new.version)。更新前的数据备份在：$bk"
    $serviceLock.Dispose()
    $serviceLock = $null
    if (-not $NoRestart -and [IO.File]::Exists($hostExe)) {
        try {
            Start-Process -FilePath 'explorer.exe' -ArgumentList ('"' + $hostExe + '"') -ErrorAction Stop
            Say '启动' '已请求桌面重新打开圆桌'
        } catch { Say '提示' "程序已更新，窗口未能自动打开。请用快捷方式启动圆桌。$($_.Exception.Message)" }
    }
} catch {
    Say 'X' $_.Exception.Message
    exit 1
} finally {
    if ($serviceLock) { $serviceLock.Dispose() }
    if ($ownsGuard) { $guard.ReleaseMutex() }
    if ($guard) { $guard.Dispose() }
    # 只清理本次创建、直接位于系统临时目录下的暂存目录。
    $resolvedTmp = [IO.Path]::GetFullPath($tmp)
    if (-not $keepRecovery -and [IO.Path]::GetDirectoryName($resolvedTmp) -eq $tempBase -and
        [IO.Path]::GetFileName($resolvedTmp) -match '^roundtable-update-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $resolvedTmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
exit 0
