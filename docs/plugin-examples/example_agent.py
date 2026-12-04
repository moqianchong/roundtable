"""Python 插件样例：命令行插件（.json）表达不了的时候用这个。

复制到圆桌文件夹的 plugins\\ 里（文件名随意，别以 _ 开头），重启圆桌就会加载。
圆桌会找文件里定义的 Agent 子类（设置了 key 的），检查后登记；出错会显示在 设置 → 接入新 AI 里，不影响圆桌启动。

最省事的写法是继承 CliAgent：参数照 JSON 那套写在 SPEC 里，只改需要特殊处理的部分（比如这里自己解析输出）。
要完全自己来，就继承 Agent，至少实现 find()（找到程序返回路径，找不到返回 None）和 _ask()（发一条指令、返回回答文字）。
"""
import re

from agents import AgentError, CliAgent


class MyToolAgent(CliAgent):
    key = "mytool"                 # 唯一的英文小写名字（会出现在 config.json 的 agents.mytool 里）
    label = "My Tool"              # 设置页和消息里显示的名字
    short = "MyTool"               # 右上角和参会条上的短名字
    color = "#0ea5e9"              # 颜色 #rrggbb
    SPEC = {
        "exe": ["mytool.exe", "mytool"],
        "install_hint": "从 https://example.com 下载安装",
        "args": ["chat", "--no-color"],          # 指令从 stdin 发进去
        "models": ["default"],
        "output": "text",
    }

    def parse_output(self, out):
        # 例子：这个工具在回答前后打印了 ==== 分隔线，只取中间那段
        m = re.search(r"====\s*\n(.*?)\n====", out or "", re.S)
        if not m:
            raise AgentError("My Tool 的输出格式和预期的不一样")
        return m.group(1), None                 # (回答文字, 会话 ID；不支持续接就给 None)
