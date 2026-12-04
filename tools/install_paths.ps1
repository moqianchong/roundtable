# 逐级检查到卷根，包含安装目录本身及其上级。已有的联接和符号链接不作为安装文件。
function Assert-InstallPath([string]$full) {
    $p = [IO.Path]::GetFullPath($full)
    while ($p) {
        try { $attributes = [IO.File]::GetAttributes($p) }
        catch [IO.FileNotFoundException] { $attributes = 0 }
        catch [IO.DirectoryNotFoundException] { $attributes = 0 }
        if ($attributes -band [IO.FileAttributes]::ReparsePoint) { throw "安装路径包含联接或链接：$p" }
        $p = [IO.Path]::GetDirectoryName($p)
    }
}
function Test-SameInstallPath([string]$a, [string]$b) {
    if (-not $a -or -not $b -or -not [IO.Path]::IsPathRooted($a) -or -not [IO.Path]::IsPathRooted($b)) { return $false }
    try {
        Assert-InstallPath $a
        Assert-InstallPath $b
        return [IO.Path]::GetFullPath($a).TrimEnd('\') -ieq [IO.Path]::GetFullPath($b).TrimEnd('\')
    } catch { return $false }
}
function Test-InstallShortcut($shortcut, [string]$root) {
    foreach ($rel in 'app\圆桌.exe','app\三方会谈.exe') {
        if (Test-SameInstallPath $shortcut.TargetPath (Join-Path $root $rel)) { return $true }
    }
    if (-not $shortcut.TargetPath -or
        [IO.Path]::GetFileName($shortcut.TargetPath) -notin 'pythonw.exe','python.exe' -or
        -not (Test-SameInstallPath $shortcut.WorkingDirectory $root)) { return $false }
    return $shortcut.Arguments -ieq ('"' + (Join-Path $root 'server.py') + '" --app')
}
