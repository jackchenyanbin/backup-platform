# -*- coding: utf-8 -*-
"""组件注册表：ComponentSpec 的注册/查询/序列化。

ComponentSpec 为 dict，约定字段：
  key/name/badge/desc       组件标识与展示信息
  modes                     {mode: {label, desc, hosts:{min,max}, role, hint,
                            node_name?, add_label?, stage_weights, deploy(config)}}
                            role: single/master_slave/node（决定机器角色与 IP 语义）
  form                      表单 schema 列表，字段见 common.base_config 注释
  build_config(mode, params) -> config
  validate_params(mode, params) -> (ok, msg)
  validate_overrides(mode, overrides) -> (ok, msg)
  validate_package(config) -> (ok, msg)     在线模式安装包校验
  preview(config, mode) -> files            配置预览（与部署同一渲染源）
  status(config) -> dict                    状态查询
  run_deploy(mode, config, ctx) -> bool     任务线程内执行
  run_teardown(config, ctx) -> bool
  run_bundle(params, ctx) -> bool           可选，离线包制作
  conf_rules                {key: {eof, modes?, readonly?, validator?}} override 校验规则
  teardown                  {units, dirs, users, ports, files?, extra_cmd?}
  log_dirs(config) -> [dir]                 日志清理目录（可选）
  script_dir(config) -> dir                 清理脚本存放目录（可选）
  offline_prepare(config, ctx) -> bool      可选，离线环境准备
"""

_SPECS = {}

# 模式元数据中可序列化给前端的字段（其余为服务端 callable）
_MODE_UI_FIELDS = ("label", "desc", "hosts", "role", "hint", "node_name", "add_label")


def register(spec):
    key = spec["key"]
    if key in _SPECS:
        if _SPECS[key] is spec:   # 同一 spec 重复注册（模块重导入）幂等跳过
            return
        raise ValueError(f"组件重复注册: {key}")
    _SPECS[key] = spec


def get(key):
    return _SPECS.get(key)


def all_specs():
    return list(_SPECS.values())


def serialize():
    """/api/meta 用：剥离 callable，仅保留前端需要的元数据。"""
    out = []
    for spec in _SPECS.values():
        modes = {}
        for mk, mv in spec["modes"].items():
            modes[mk] = {k: mv[k] for k in _MODE_UI_FIELDS if k in mv}
        out.append({"key": spec["key"], "name": spec["name"],
                    "badge": spec.get("badge", spec["key"][:2].upper()),
                    "desc": spec.get("desc", ""),
                    "modes": modes, "form": spec.get("form", []),
                    "bundle_form": spec.get("bundle_form", []),
                    "has_bundle": bool(spec.get("run_bundle"))})
    return out