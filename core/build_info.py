# -*- coding: utf-8 -*-
"""构建信息统一来源：静态资源版本戳 + 最新 Git 提交信息。

背景（2026-12-26 收敛）：
    此前 templates/*.html 里散落约 65 处硬编码 ``?v=2026xxxx`` 缓存戳，
    每改一个静态文件都要手工在多个页面同步维护版本字符串，漏改即缓存不刷新。
    本模块把「静态资源版本」收敛为单一来源，由 app.py context_processor
    注入模板全局变量 ``asset_version``，模板统一写 ``?v={{ asset_version }}``。

版本来源优先级（get_asset_version）：
    1. 配置项 config.ASSET_VERSION（环境变量 AIDBM_ASSET_VERSION / config.json，
       容器与 PyInstaller 交付由构建流程注入，见 Dockerfile ARG）；
    2. Git 短 hash（工作区 static/templates 有未提交改动时追加 ``-d<启动时间戳>``，
       保证开发期每次重启都强制刷新缓存）；
    3. 进程启动时间戳（非 Git 环境的兜底，每次重启刷新一次）。

Git 提交信息（get_git_commit）：
    供页面展示最新 commit（短 hash / 分支 / 日期 / 说明）。构建期可用环境变量
    AIDBM_GIT_COMMIT / AIDBM_GIT_BRANCH / AIDBM_GIT_DATE / AIDBM_GIT_SUBJECT
    注入（镜像内无 .git 目录，见 .dockerignore）。

回退保证：git 命令不存在 / 非仓库 / 浅克隆异常 / 超时 / 任意读取失败时，
    get_git_commit 返回 available=False（页面显示「未知提交」），
    get_asset_version 回落启动时间戳——绝不抛异常、不阻塞页面渲染。

安全约束：只输出短 hash、分支名、提交日期与提交说明首行（截断 72 字符、
    剔除控制字符）；不输出仓库路径、remote URL、作者邮箱等可能含敏感信息的字段。
"""
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# 进程启动时间戳：非 Git 环境（容器/冻结包）的版本戳兜底
_BOOT_TS = int(time.time())

# Git 命令超时（秒）：提交信息只在进程内读一次，慢盘/网络盘也不拖启动
_GIT_TIMEOUT = 5

_UNKNOWN_COMMIT = {
    "available": False,
    "short_hash": "",
    "branch": "",
    "date": "",
    "subject": "",
}


def _repo_root_candidates():
    """可能的仓库根：源码运行取本文件上两级；冻结/容器再补运行时根目录。"""
    roots = []
    try:
        roots.append(Path(__file__).resolve().parent.parent)
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    seen, out = set(), []
    for r in roots:
        key = str(r)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def _run_git(args, cwd):
    """执行 git 只读命令；任何失败（无 git / 非仓库 / 超时）返回 None。"""
    git_bin = shutil.which("git")
    if not git_bin:
        return None
    try:
        proc = subprocess.run(
            [git_bin] + args, cwd=str(cwd), capture_output=True,
            timeout=_GIT_TIMEOUT, check=False)
    except Exception:  # noqa: BLE001 - OSError/TimeoutExpired 等一律静默回退
        return None
    if proc.returncode != 0:
        return None
    try:
        out = proc.stdout.decode("utf-8", errors="replace").strip()
    except Exception:  # noqa: BLE001
        return None
    return out or None


def _sanitize_subject(text):
    """提交说明只保留可打印单行文本，截断 72 字符（避免标题属性/页面被撑爆）。"""
    text = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", text or "").strip()
    return text[:72]


_git_commit_cache = None
_asset_version_cache = None
_worktree_dirty_cache = None


def _detect_git_commit():
    """从环境变量（构建期注入）或本地 git 命令读取最新提交信息。"""
    # 1) 构建期环境变量优先：镜像/离线包内没有 .git，由 CI 注入
    env_hash = (os.environ.get("AIDBM_GIT_COMMIT") or "").strip()
    if env_hash:
        env_hash = re.sub(r"[^0-9a-fA-F]", "", env_hash)[:12]
    if env_hash:
        return {
            "available": True,
            "short_hash": env_hash[:7],
            "branch": (os.environ.get("AIDBM_GIT_BRANCH") or "").strip()[:64],
            "date": (os.environ.get("AIDBM_GIT_DATE") or "").strip()[:32],
            "subject": _sanitize_subject(os.environ.get("AIDBM_GIT_SUBJECT") or ""),
        }
    # 2) 本地 git 命令（源码运行时可用）
    for root in _repo_root_candidates():
        short = _run_git(["rev-parse", "--short=7", "HEAD"], root)
        if not short or not re.fullmatch(r"[0-9a-f]{7,}", short):
            continue
        branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], root) or ""
        if branch == "HEAD":  # detached（如 CI checkout 到 tag）不展示
            branch = ""
        # 日期 + 说明一次取回（%cs = YYYY-MM-DD，%s = 首行说明）
        meta = _run_git(["log", "-1", "--format=%cs%n%s"], root) or ""
        parts = meta.split("\n", 1)
        return {
            "available": True,
            "short_hash": short,
            "branch": branch[:64],
            "date": (parts[0] if parts else "").strip()[:32],
            "subject": _sanitize_subject(parts[1] if len(parts) > 1 else ""),
        }
    return dict(_UNKNOWN_COMMIT)


def get_git_commit():
    """最新 Git 提交信息（进程内缓存一次）。

    返回 dict：available / short_hash / branch / date / subject。
    git 不可用或非仓库时 available=False，其余字段为空串。
    """
    global _git_commit_cache
    if _git_commit_cache is None:
        try:
            _git_commit_cache = _detect_git_commit()
        except Exception:  # noqa: BLE001 - 双保险：探测层已捕获，这里兜底
            _git_commit_cache = dict(_UNKNOWN_COMMIT)
    return _git_commit_cache


def _worktree_dirty():
    """static/templates 是否有未提交改动（开发期缓存戳是否需要每次重启变化）。"""
    global _worktree_dirty_cache
    if _worktree_dirty_cache is None:
        dirty = False
        for root in _repo_root_candidates():
            out = _run_git(["status", "--porcelain", "--", "static", "templates"], root)
            if out is not None:
                dirty = bool(out.strip())
                break
        _worktree_dirty_cache = dirty
    return _worktree_dirty_cache


def get_asset_version():
    """静态资源统一版本戳（模板里 ``?v={{ asset_version }}`` 的唯一来源）。

    进程内缓存一次；只含 [0-9a-zA-Z._-]，可安全拼进 URL。
    """
    global _asset_version_cache
    if _asset_version_cache is not None:
        return _asset_version_cache
    ver = ""
    try:
        import config
        ver = re.sub(r"[^0-9a-zA-Z._-]", "", str(getattr(config, "ASSET_VERSION", "") or ""))
    except Exception:  # noqa: BLE001
        ver = re.sub(r"[^0-9a-zA-Z._-]", "", os.environ.get("AIDBM_ASSET_VERSION", ""))
    if not ver:
        commit = get_git_commit()
        if commit.get("available") and commit.get("short_hash"):
            ver = commit["short_hash"]
            # 开发期工作区脏：hash 不变但静态文件可能已改，追加启动时间戳强制刷新
            if _worktree_dirty():
                ver = "%s-d%d" % (ver, _BOOT_TS)
        else:
            ver = str(_BOOT_TS)
    _asset_version_cache = ver[:64]
    return _asset_version_cache
