#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桌面壳：后台线程跑合并平台（AIDBM + 组件部署），pywebview 窗口内嵌同一 Web 页面。

数据目录（任务库/日志/离线包/AIDBM 元数据与备份）固定在程序所在目录的 data/ 下，
打包成 exe 后亦可持久保存。
"""
import os
import socket
import sys
import threading
import time


def _data_dir():
    base = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)))
    d = os.path.join(base, "data")
    os.makedirs(d, exist_ok=True)
    return d


# 必须在导入 server.app / store 之前设置（二者在导入期读取该变量）
os.environ.setdefault("PG_DEPLOY_DATA_DIR", _data_dir())

import uvicorn
import webview

from server.app import build_app


def _pick_port():
    for port in (8765, 8766, 8767, 8768):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return 8765


def main():
    port = _pick_port()
    app = build_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    webview.create_window("组件部署 × 备份灾备平台", f"http://127.0.0.1:{port}",
                          width=1320, height=880, min_size=(1024, 700))
    try:
        webview.start()
    except Exception:
        # GUI 无控制台：窗口层异常落盘便于排查（冻结包尤其需要）
        import traceback
        with open(os.path.join(_data_dir(), "webview_error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S\n") + traceback.format_exc() + "\n")
        raise
    server.should_exit = True


if __name__ == "__main__":
    main()