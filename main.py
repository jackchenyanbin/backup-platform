#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PG 集群搭建工具 —— CLI 入口。

核心实现已引擎化至 pgdeploy 包（单机/主从/HA、在线/离线、进度/取消），
本文件仅保留原交互式菜单入口，行为与旧版一致。

其他入口：
  python server/app.py   Web 界面（默认 http://127.0.0.1:8765）
  python desktop.py      桌面窗口（内嵌同一 Web 页面）
"""
from pgdeploy import pg_impl

if __name__ == "__main__":
    pg_impl.setup_logging()
    pg_impl.check_system_requirements()
    pg_impl.check_and_install_dependencies()
    pg_impl.main()