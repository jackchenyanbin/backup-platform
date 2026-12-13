# -*- coding: utf-8 -*-
"""部署上下文：事件发射、取消控制、线程感知的 stdout 捕获。

引擎内部沿用 print 输出（保持已验证代码不动），由 TaskTee 把部署线程的
stdout 转成结构化 log 事件；阶段进度通过 stage() 钩子在编排器边界发射。
"""
import json
import os
import re
import sys
import threading
import time
from datetime import datetime

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_TASK_LOCAL = threading.local()


class DeployCancelled(Exception):
    """任务被用户取消"""


class DeployContext:
    """一次部署/制作/卸载任务的运行时上下文。

    emit 回调由服务层注入（WebSocket 广播 + JSONL 落盘）；
    CLI 场景可只传 log_dir，事件仅落盘。
    """

    def __init__(self, task_id, mode, emit=None, log_dir="data/logs"):
        self.task_id = task_id
        self.mode = mode
        self.cancel_event = threading.Event()
        self._emit_cb = emit
        self.log_dir = log_dir
        os.makedirs(log_dir, exist_ok=True)
        self.jsonl_path = os.path.join(log_dir, f"{task_id}.jsonl")
        self._lock = threading.Lock()
        self._seq = 0
        self._stage_weights = None  # {key: weight}，由引擎注入
        self.offline = False

    # ---------- 事件 ----------
    def emit(self, etype, **kw):
        with self._lock:
            self._seq += 1
            ev = {"seq": self._seq, "task_id": self.task_id, "type": etype,
                  "ts": datetime.now().strftime("%H:%M:%S"), **kw}
            try:
                with open(self.jsonl_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            except OSError:
                pass
        if self._emit_cb:
            try:
                self._emit_cb(ev)
            except Exception:
                pass

    def log(self, message, level="info"):
        self.emit("log", message=message, level=level)

    def set_stage_weights(self, weights):
        self._stage_weights = weights

    def stage(self, key, label, percent):
        # 按模式阶段表折算百分比；不在表内的阶段（如主从模式下嵌套单机
        # 编排器发出的阶段，含其 done）忽略，避免进度回跳/误报完成
        if self._stage_weights is not None:
            if key in self._stage_weights:
                total = sum(self._stage_weights.values())
                before = 0
                for k, w in self._stage_weights.items():
                    if k == key:
                        break
                    before += w
                percent = round(before / total * 100) if total else 0
            elif key == "done":
                percent = 100
            else:
                return
        self.emit("stage", key=key, label=label, percent=percent)

    def host_status(self, host, status, detail=""):
        self.emit("host_status", host=host, status=status, detail=detail)

    # ---------- 取消 ----------
    def cancel(self):
        self.cancel_event.set()

    @property
    def cancelled(self):
        return self.cancel_event.is_set()

    def check_cancel(self):
        if self.cancel_event.is_set():
            raise DeployCancelled("任务已取消")


def set_current(ctx):
    _TASK_LOCAL.ctx = ctx


def get_current():
    return getattr(_TASK_LOCAL, "ctx", None)


def check_cancel():
    """SSH 命令边界调用：已取消则抛 DeployCancelled 中断部署。"""
    ctx = get_current()
    if ctx is not None:
        ctx.check_cancel()


def stage(key, label, percent):
    """编排器阶段边界钩子：无上下文（纯 CLI）时静默。"""
    ctx = get_current()
    if ctx is not None:
        ctx.stage(key, label, percent)


def offline_enabled():
    ctx = get_current()
    return bool(ctx and getattr(ctx, "offline", False))


class TaskTee:
    """线程感知 stdout 代理：仅捕获当前部署线程的输出转为 log 事件，
    其他线程（状态查询等）照常写真实 stdout。"""

    def __init__(self, real, ctx, thread):
        self.real = real
        self.ctx = ctx
        self.thread = thread
        self._buf = ""

    def write(self, s):
        if threading.current_thread() is not self.thread:
            return self.real.write(s)
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = _ANSI_RE.sub("", line).rstrip()
            if line:
                self.ctx.log(line, level=self._level(line))
        return len(s)

    def flush(self):
        if self._buf.strip():
            self.ctx.log(_ANSI_RE.sub("", self._buf).strip())
            self._buf = ""
        try:
            self.real.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    @staticmethod
    def _level(line):
        if any(k in line for k in ("❌", "[FAIL]", "[ERROR]", "失败", "异常")):
            return "error"
        if any(k in line for k in ("⚠", "[WARN]", "警告")):
            return "warn"
        return "info"


class capture_stdout:
    """with 块内把部署线程的 print 转成事件流。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self._old = None

    def __enter__(self):
        self._old = sys.stdout
        sys.stdout = TaskTee(self._old, self.ctx, threading.current_thread())
        return self

    def __exit__(self, *exc):
        try:
            sys.stdout.flush()
        except Exception:
            pass
        sys.stdout = self._old
        return False