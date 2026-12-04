// open_app.exe：打开一个应用（比如 shell:AppsFolder\<应用 ID>）然后立刻退出。
// 给 dock 用：dock 按程序文件判断应用是否已开着；直接写 explorer.exe 的话，
// 只要开着任何文件夹窗口，dock 就以为这个应用已经开着、不再启动它。这个小程序打开完就退出，不会被误认。
using System.Diagnostics;
static class OpenApp
{
    static int Main(string[] args)
    {
        if (args.Length == 0) return 1;
        var target = string.Join(" ", args);
        var psi = new ProcessStartInfo("explorer.exe", "\"" + target + "\"");
        psi.UseShellExecute = false;
        Process.Start(psi);
        return 0;
    }
}
