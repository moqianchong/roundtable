# 把安装包 zip 编译成一个安装程序 .exe（双击安装 / 更新，见 host\Setup.cs）。发布新版时用。
# 用法：powershell -ExecutionPolicy Bypass -File tools\build_setup.ps1 -Zip dist\圆桌-安装包.zip [-Out dist\圆桌-安装程序.exe]
param([Parameter(Mandatory = $true)][string]$Zip, [string]$Out = '')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Zip = (Resolve-Path -LiteralPath $Zip).Path
if (-not $Out) { $Out = Join-Path (Split-Path -Parent $Zip) '圆桌-安装程序.exe' }
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /target:winexe /platform:anycpu /optimize+ /codepage:65001 `
    "/out:$Out" "/win32icon:$(Join-Path $root 'static\icon.ico')" "/win32manifest:$(Join-Path $root 'host\app.manifest')" `
    "/resource:$Zip,payload.zip" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll `
    (Join-Path $root 'host\Setup.cs')
if ($LASTEXITCODE -ne 0) { throw "编译安装程序失败（$LASTEXITCODE）" }
$exe = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Out).Path))
$embedded = $exe.GetManifestResourceStream('payload.zip')
if (-not $embedded) { throw '生成的 EXE 缺少 payload.zip' }
$sha = [Security.Cryptography.SHA256]::Create()
$inputZip = [IO.File]::OpenRead($Zip)
try {
    $embeddedHash = [BitConverter]::ToString($sha.ComputeHash($embedded)).Replace('-', '')
    $inputHash = [BitConverter]::ToString($sha.ComputeHash($inputZip)).Replace('-', '')
    if ($embeddedHash -ne $inputHash) { throw 'EXE 内嵌的安装包与输入 ZIP 不一致' }
} finally { $inputZip.Dispose(); $sha.Dispose(); $embedded.Dispose() }
Write-Host "已生成：$Out"
