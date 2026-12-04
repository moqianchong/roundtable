# 编译 圆桌.exe（桌面窗口）。需要：.NET Framework 4.x 自带的 csc、已安装的 pywebview（借用它带的 WebView2 组件）。
# 用法：powershell -ExecutionPolicy Bypass -File host\build.ps1
param([string]$Python = 'python')   # 用哪个 Python（install.ps1 会传进来；默认用 PATH 里的）
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
. (Join-Path $root 'tools/install_paths.ps1')
foreach ($rel in 'app/圆桌.exe','app/Microsoft.Web.WebView2.Core.dll','app/Microsoft.Web.WebView2.WinForms.dll',
                 'app/WebView2Loader.dll','tools/open_app.exe') {
    Assert-InstallPath (Join-Path $root $rel)
}
$app = Join-Path $root 'app'
New-Item -ItemType Directory -Force $app | Out-Null

# Python 和 Windows PowerShell 的管道编码可能不同，JSON 转义能保留中文安装路径。
$wv = & $Python -c "import json, os, webview; print(json.dumps(os.path.join(os.path.dirname(webview.__file__), 'lib')))" | ConvertFrom-Json
if (-not $wv -or -not (Test-Path -LiteralPath $wv)) { throw '没有找到 pywebview 的 WebView2 组件，请先 python -m pip install pywebview' }
Copy-Item (Join-Path $wv 'Microsoft.Web.WebView2.Core.dll') $app -Force
Copy-Item (Join-Path $wv 'Microsoft.Web.WebView2.WinForms.dll') $app -Force
Copy-Item (Join-Path $wv 'runtimes\win-x64\native\WebView2Loader.dll') $app -Force

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$out = Join-Path $app '圆桌.exe'
& $csc /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 `
    "/out:$out" "/win32icon:$(Join-Path $root 'static\icon.ico')" "/win32manifest:$(Join-Path $root 'host\app.manifest')" `
    "/r:$(Join-Path $app 'Microsoft.Web.WebView2.Core.dll')" `
    "/r:$(Join-Path $app 'Microsoft.Web.WebView2.WinForms.dll')" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll `
    (Join-Path $root 'host\RoundtableHost.cs')
if ($LASTEXITCODE -ne 0) { throw "编译失败（$LASTEXITCODE）" }
Write-Host "已生成：$out"

# dock 用的小启动器：打开一个应用后立刻退出（见 tools\open_app.cs）
$open = Join-Path $root 'tools\open_app.exe'
& $csc /nologo /target:winexe /codepage:65001 "/out:$open" (Join-Path $root 'tools\open_app.cs')
if ($LASTEXITCODE -ne 0) { throw "编译 open_app 失败（$LASTEXITCODE）" }
Write-Host "已生成：$open"
