"""弹出系统的选择窗口，把选中的路径以 JSON 打印出来（由 server.py 在子进程里调用）。

用法：python pick_path.py file|folder|zip
      python pick_path.py save <原文件名>      （另存为：选保存位置）
"""
import json
import os
import sys
import tkinter as tk
from tkinter import filedialog

kind = sys.argv[1] if len(sys.argv) > 1 else "file"
root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)  # 让窗口出现在浏览器前面
if kind == "folder":
    p = filedialog.askdirectory(title="选择要交给智能体的文件夹", mustexist=True)
    paths = [p] if p else []
elif kind == "save":
    name = sys.argv[2] if len(sys.argv) > 2 else ""
    ext = os.path.splitext(name)[1]
    p = filedialog.asksaveasfilename(title="另存为", initialfile=name, defaultextension=ext,
                                     filetypes=[(f"{ext} 文件", "*" + ext), ("所有文件", "*.*")] if ext else [("所有文件", "*.*")],
                                     initialdir=os.path.join(os.path.expanduser("~"), "Desktop"))
    paths = [p] if p else []
elif kind == "zip":
    p = filedialog.askopenfilename(title="选择新的圆桌安装包", filetypes=[("安装包", "*.zip")],
                                   initialdir=os.path.join(os.path.expanduser("~"), "Downloads"))
    paths = [p] if p else []
else:
    paths = list(filedialog.askopenfilenames(title="选择要交给智能体的文件（可多选）"))
root.destroy()
# 中文 Windows 下管道默认是 GBK，直接写 UTF-8 字节，避免中文路径乱码
sys.stdout.buffer.write(json.dumps([p.replace("/", "\\") for p in paths], ensure_ascii=False).encode("utf-8"))
sys.stdout.flush()
