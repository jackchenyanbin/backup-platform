#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Patroni + etcd HA 集群部署 —— CLI 入口（实现位于 pgdeploy.ha_impl）。"""
from pgdeploy import ha_impl


def ha_deploy_entry():
    """兼容旧 main.py 的调用入口。"""
    ha_impl.ha_deploy_entry()


if __name__ == "__main__":
    ha_impl.setup_logging()
    ha_impl.check_system_requirements()
    ha_impl.check_and_install_dependencies()
    ha_impl.ha_deploy_entry()