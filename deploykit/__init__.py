# -*- coding: utf-8 -*-
"""deploykit：多组件部署框架。

组件插件注册制：每个组件一个独立模块，经 registry 注册元数据
（模式/表单 schema/预览/状态/卸载），服务端与前端由元数据驱动。
PG 通过 pg_adapter 委托已验证的 pgdeploy 实现，内部代码零改动。
"""
from . import registry

__all__ = ["registry", "register_all"]


def register_all():
    """注册全部组件（服务端启动时调用一次）。新增组件在此追加。"""
    from . import pg_adapter
    pg_adapter.register()
    from .components import nginx
    nginx.register()
    from .components import redis
    redis.register()
    from .components import minio
    minio.register()
    from .components import mysql
    mysql.register()
    from .components import kafka
    kafka.register()
    from .components import nacos
    nacos.register()
    from .components import jdk
    jdk.register()
    from .components import mongodb
    mongodb.register()
    from .components import elasticsearch
    elasticsearch.register()
    from .components import mariadb
    mariadb.register()
    from .components import opengauss
    opengauss.register()
    from .components import oceanbase
    oceanbase.register()
    from .components import neo4j
    neo4j.register()
    from .components import chroma
    chroma.register()
    from .components import qdrant
    qdrant.register()
    from .components import kubernetes
    kubernetes.register()
    from .components import clickhouse
    clickhouse.register()
    from .components import rocketmq
    rocketmq.register()