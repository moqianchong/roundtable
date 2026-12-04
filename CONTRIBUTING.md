# 贡献与测试

圆桌使用 Python 编排各个成员，网页界面在 `static/`，Windows 桌面宿主和安装程序的 C# 源码在 `host/`。接入一种新的编程助手，可以从[插件示例](docs/接入新AI.md)开始。改某种协作模式时，可以先在 `tests/test_orchestrator.py` 查找该模式的用例。

## 准备开发环境

使用 Windows 10 或 11（64 位），在单独的源码目录中打开 PowerShell。完整测试用到 Python 3.10 或以上版本、Git、Node.js、Windows PowerShell、系统 .NET Framework 的 C# 编译器，以及本机的 Edge 或 Chrome。先在虚拟环境里更新 pip，再安装依赖，以便旧版 Python 也能识别依赖提供的安装包。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 验证改动

如果只想先确认辩论稿的多行文本能正确保存，可以从这组使用本地样例的测试开始：

```powershell
.\.venv\Scripts\python.exe -B tests/test_draft_text.py
```

完整验证使用隔离入口。它按 `PUBLIC_FILES.txt` 复制源码并创建临时测试环境。测试用模拟的智能体回答，浏览器检查真实页面，桌面测试使用临时后端。

```powershell
.\.venv\Scripts\python.exe -B tools/run_tests.py
```

报告问题时，请注明 Windows 和 Python 版本、使用的后端、复现步骤，以及预期和实际结果。可用虚构的提示词或最小文件代替真实对话和附件。涉及权限或隐私的问题请使用[安全报告渠道](SECURITY.md)。

提交代码修改时，请说明改动影响哪种模式、如何验证。新的程序文件、测试、文档及需要随源码分发的资源都应加入 `PUBLIC_FILES.txt`。如引入第三方文件，请同时记录来源、版本及适用许可。源码中使用 `config.example.json` 展示设置，本地的 `config.json`、对话记录及工作区留在自己的电脑上。
