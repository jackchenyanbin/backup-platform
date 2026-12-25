# -*- coding: utf-8 -*-
"""一次性脚本：把 templates/*.html 中硬编码的 ?v=<数字> 收敛为 {{ asset_version }}。

字节级读写（rb/wb），不触碰文件其余内容；模板内联 JS 含 \\n 等转义序列，
禁用任何会做转义规范化的编辑方式（经验教训，见项目记忆）。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "templates"

# 仅替换 URL 查询串形式的数字版本戳：?v=2026122502 / &v=2026xxxx
PAT = re.compile(rb"([?&])v=\d+")

total_files = 0
total_hits = 0
for f in sorted(TPL.glob("*.html")):
    raw = f.read_bytes()
    new, n = PAT.subn(rb"\1v={{ asset_version }}", raw)
    if n:
        f.write_bytes(new)
        total_files += 1
        total_hits += n
        print(f"{f.name}: {n} 处")
print(f"---- 合计 {total_files} 个文件 / {total_hits} 处替换")
