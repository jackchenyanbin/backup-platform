# -*- coding: utf-8 -*-
"""冒烟测试：core/build_info 三种路径 + 模板渲染注入验证。"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

failures = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(detail)) if detail else ""))
    if not cond:
        failures.append(name)


# ---------- 1) 本机 Git 路径 ----------
from core import build_info  # noqa: E402

commit = build_info.get_git_commit()
ver = build_info.get_asset_version()
print("git_commit =", commit)
print("asset_version =", ver)
check("git 提交信息可用", commit["available"] and len(commit["short_hash"]) == 7)
check("版本戳非空且 URL 安全", bool(ver) and all(
    c.isalnum() or c in "._-" for c in ver), ver)
check("提交说明已截断", len(commit["subject"]) <= 72)

# ---------- 2) 环境变量注入路径（模拟容器构建期注入） ----------
env_code = r"""
import os, sys
os.environ["AIDBM_GIT_COMMIT"] = "0abcdef123456789"
os.environ["AIDBM_GIT_BRANCH"] = "release/v9.9"
os.environ["AIDBM_GIT_DATE"] = "2026-12-01"
os.environ["AIDBM_GIT_SUBJECT"] = "build: injected\r\nsubject"
os.environ["AIDBM_ASSET_VERSION"] = "fixed-stamp.1"
sys.path.insert(0, sys.argv[1])
from core import build_info
c = build_info.get_git_commit()
v = build_info.get_asset_version()
assert c["available"] and c["short_hash"] == "0abcdef" and c["branch"] == "release/v9.9", c
assert "\r" not in c["subject"] and "\n" not in c["subject"], c
assert v == "fixed-stamp.1", v
print("ENV_OK", c, v)
"""
p = subprocess.run([sys.executable, "-c", env_code, str(ROOT)],
                   capture_output=True, text=True, cwd=str(ROOT))
check("环境变量注入路径", p.returncode == 0 and "ENV_OK" in p.stdout,
      p.stdout.strip() or p.stderr.strip())

# ---------- 3) 无 Git 回退路径（模拟 PATH 无 git 的非仓库目录） ----------
env_code_nogit = r"""
import os, sys, shutil
sys.path.insert(0, sys.argv[1])
# 让 shutil.which 找不到 git，模拟 git 不可用
shutil.which = lambda *a, **k: None
from core import build_info
c = build_info.get_git_commit()
v = build_info.get_asset_version()
assert c["available"] is False and c["short_hash"] == "", c
assert v.isdigit(), v   # 回退为启动时间戳
print("NOGIT_OK", c, v)
"""
p = subprocess.run([sys.executable, "-c", env_code_nogit, str(ROOT)],
                   capture_output=True, text=True, cwd=str(ROOT))
check("无 Git 优雅回退", p.returncode == 0 and "NOGIT_OK" in p.stdout,
      p.stdout.strip() or p.stderr.strip())

# ---------- 4) 模板渲染注入（context_processor → base/login/workspace） ----------
from app import create_app  # noqa: E402

app = create_app()
with app.test_request_context("/workspace"):
    ctx = {}
    for proc in app.template_context_processors.get(None, []):
        ctx.update(proc())
    check("context 注入 asset_version", bool(ctx.get("asset_version")))
    check("context 注入 git_commit", isinstance(ctx.get("git_commit"), dict))
    for tpl, extra in (("workspace.html", {"page": "workspace"}),
                       ("login.html", {})):
        html = app.jinja_env.get_template(tpl).render(dict(ctx, **extra))
        check(f"{tpl} 无残留 Jinja 变量", "{{" not in html and "{%" not in html)
        check(f"{tpl} 版本戳已渲染",
              f"?v={ctx['asset_version']}" in html and "?v={{" not in html)
        if tpl == "workspace.html":
            check("侧栏构建信息已渲染", "sidebar-build" in html
                  and (commit["short_hash"] in html or "未知提交" in html))
        if tpl == "login.html":
            check("登录页脚已渲染", "form-footer" in html
                  and (commit["short_hash"] in html or "未知提交" in html))

print()
if failures:
    print("失败项:", failures)
    sys.exit(1)
print("ALL SMOKE TESTS PASSED")
