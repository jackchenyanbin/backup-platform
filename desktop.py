#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桌面壳：后台线程跑 FastAPI，pywebview 窗口内嵌同一 Web 页面。

数据目录（任务库/日志/离线包）固定在程序所在目录的 data/ 下，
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

from server.app import app


def _pick_port():
    for port in (8765, 8766, 8767, 8768):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return 8765


def main():
    port = _pick_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    webview.create_window("通用组件部署平台", f"http://127.0.0.1:{port}",
                          width=1320, height=880, min_size=(1024, 700))
    webview.start()
    server.should_exit = True


if __name__ == "__main__":
    main()