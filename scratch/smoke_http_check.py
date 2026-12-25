# -*- coding: utf-8 -*-
"""HTTP 冒烟：登录页与工作台页面的统一版本戳 + 构建信息块验证（仅标准库）。"""
import http.cookiejar
import re
import sys
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8080"
fails = []

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(detail)) if detail else ""))
    if not cond:
        fails.append(name)


# ---------- 登录页 ----------
with opener.open(BASE + "/login", timeout=15) as resp:
    check("GET /login 200", resp.status == 200, resp.status)
    html = resp.read().decode("utf-8", errors="replace")
stamps = set(re.findall(r"\?v=([^\"']+)", html))
check("登录页版本戳唯一且非 Jinja 残留", len(stamps) == 1 and "{{" not in html, stamps)
ver = stamps.pop() if stamps else ""
check("版本戳格式（git短hash[-d时间戳]）", bool(re.fullmatch(r"[0-9a-f]{7}(-d\d+)?", ver)), ver)
m = re.search(r'<div class="form-footer">(.*?)</div>', html, re.S)
footer = m.group(1).strip() if m else ""
check("登录页脚含短 hash", ver.split("-")[0] in footer, footer[:120])

# ---------- 登录 → 工作台 ----------
data = urllib.parse.urlencode({"username": "admin", "password": "admin123"}).encode()
with opener.open(BASE + "/login", data=data, timeout=20) as resp:
    body = resp.read().decode("utf-8", errors="replace")
    check("登录成功（未回登录页）", "loginForm" not in body, resp.geturl())

with opener.open(BASE + "/workspace", timeout=15) as resp:
    check("GET /workspace 200", resp.status == 200, resp.status)
    html = resp.read().decode("utf-8", errors="replace")
stamps = set(re.findall(r"\?v=([^\"']+)", html))
check("工作台版本戳唯一且与登录页一致", stamps == {ver}, stamps)
check("无 Jinja 残留", "{{ asset_version }}" not in html and "{% if" not in html)

check("侧栏构建信息块存在", 'id="sidebarBuild"' in html)
i = html.find('id="sidebarBuild"')
block = html[i:i + 900] if i >= 0 else ""
check("构建块显示版本号", re.search(r"v\d+\.\d+\.\d+", block) is not None, block[:260])
check("构建块显示 Git 短 hash", ver.split("-")[0] in block)
mt = re.search(r'id="sidebarBuild"\s+title="([^"]*)"', html)
title = mt.group(1) if mt else ""
check("title 含分支与提交说明", ("main" in title) and len(title) > 10, title[:160])

# 静态资源实际请求一次（带统一版本戳），确认可正常返回
with opener.open(BASE + "/static/js/tabs.js?v=" + ver, timeout=15) as resp:
    check("静态资源带版本戳可访问", resp.status == 200, resp.status)

print()
if fails:
    print("失败项:", fails)
    sys.exit(1)
print("ALL HTTP CHECKS PASSED | asset_version =", ver)
