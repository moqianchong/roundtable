# 给编程智能体的说明

- **要帮用户安装圆桌**：照 [INSTALL_FOR_AI.md](INSTALL_FOR_AI.md) 做。
- **要加一个新的编程智能体**：用户自己加的走插件：`plugins\*.json`（`CliAgent`，字段见 [docs/接入新AI.md](docs/接入新AI.md)）或 `plugins\*.py`，`plugins/` 是本机数据。要内置进圆桌的：在 `agents.py` 写一个 `Agent` 子类（类的文档里列了要实现的接口：检测 / 启动 / 状态 / 取消 / 续接），加进 `ADAPTERS`；设置页的默认模型和开关由 `MODEL_FIELD`、`SETTINGS` 声明，不用改 server.py。
- **要改代码**：先读 [README.md](README.md) 的“各智能体怎么接入”和“文件”两节。改完跑测试：
  `python -B tests\test_agents.py`、`tests\test_orchestrator.py`、`tests\test_server.py`、`tests\test_review_regressions.py`、
  `tests\test_full_version.py`、`tests\test_launch_codex.py`、`tests\test_native_host.py`，以及网页测试
  `python -B tests\test_delete_page.py --headless`（输出的 JSON 里每项 `"passed": true`）。
- 涉及辩论表决时，同时运行 `tests/test_draft_text.py`、`tests/test_debate_ties.py` 和 `tests/test_tie_flow.py`。三个脚本均使用本地测试数据。
- 本地全量验证请按 [CONTRIBUTING.md](CONTRIBUTING.md) 的隔离入口运行。首发源码、安装包或公开清单有改动时，同时验证 `tests/test_prepare_source.py`。发布用的 `MANIFEST.txt` 只在包内生成，本地源码预览按根目录 `PUBLIC_FILES.txt` 取文件。
- `static/index.html` 里 `window.ROUNDTABLE_AUTH = ["X-Roundtable-Token", "__ROUNDTABLE_TOKEN__"];` 这一行必须原样保留在 index.html 里，
  页面别处（包括注释）不要写出同样形式的“请求头名, 引号字符串”——桌面窗口程序靠正则从页面里读令牌。
- 更新、打包和提交时都要保留用户数据边界。个人设置 `config.json`、`sessions*.json`、`data/`、`workspace/`、`worktrees/`、`backups/` 和各家的新旧项目目录均属于本机数据。`app/` 存放本机编译的宿主。发布包的程序清单见 `MANIFEST.txt`。
- 排查和测试使用临时主目录及假凭据，不读取或修改真实登录文件。产品中，用户明确确认 Gemini CLI 的【退出登录】后，才会删除该用户的 `~/.gemini/oauth_creds.json`。该操作不读取文件内容，Antigravity 由用户在其应用内退出。
