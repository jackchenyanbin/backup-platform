# -*- coding: utf-8 -*-
"""pgdeploy：PG 单机/主从/HA 部署引擎（在线 + 离线），供 CLI / Web / 桌面共用。"""
from .config import build_config, validate_package, MODES
from .context import DeployContext, DeployCancelled
from .engine import run_deploy, run_teardown, run_bundle, STAGE_WEIGHTS
from .status import query_status, test_connection

__version__ = "3.13.0"