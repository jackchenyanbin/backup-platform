# -*- coding: utf-8 -*-
"""一次性脚本：i18n.js EN 字典追加构建信息词条（字节级插入，防转义破坏）。

锚点：`var EN = {` 之后插入（词典头部，纯追加不动其余内容）。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
F = ROOT / "static" / "js" / "i18n.js"

ANCHOR = b"var EN = {"
ENTRIES_TEXT = (
    "\n    // ---- 构建信息（侧栏/登录页版本与 Git 提交，2026-12-26）----\n"
    '    "未知提交": "Unknown commit",\n'
    '    "Git 提交信息不可用（非 Git 环境或 git 命令不可用）": '
    '"Git commit info unavailable (not a Git checkout or git command unavailable)",\n'
)
ENTRIES = ENTRIES_TEXT.encode("utf-8")

raw = F.read_bytes()
assert raw.count(ANCHOR) == 1, "锚点不唯一，终止"
assert ENTRIES.strip() not in raw, "词条疑似已存在，终止"
idx = raw.index(ANCHOR) + len(ANCHOR)
# 适配目标文件换行风格
if b"\r\n" in raw[:2000]:
    ENTRIES = ENTRIES.replace(b"\n", b"\r\n")
new = raw[:idx] + ENTRIES + raw[idx:]
F.write_bytes(new)
print("i18n.js: 已在 EN 字典头部追加 2 条构建信息词条（+%d 字节）" % (len(new) - len(raw)))
