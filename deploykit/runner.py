# -*- coding: utf-8 -*-
"""新组件通用任务编排：阶段权重/离线准备/事件流/日志清理。

结构与 pgdeploy.engine 对齐（PG 仍走原引擎，本模块服务新组件），
复用 pgdeploy.context 的事件发射与 stdout 捕获。
"""
import traceback

from pgdeploy import context
from . import common


def run_deploy(spec, mode, config, ctx):
    """执行一次新组件部署任务（任务线程内调用）。"""
    mspec = spec["modes"][mode]
    ctx.set_stage_weights(mspec["stage_weights"])
    context.set_current(ctx)
    off = bool(config.get("_OFFLINE"))
    ctx.offline = off
    hosts = config.get("hosts") or []
    for h in hosts:
        ctx.host_status(h, "pending")
    try:
        with context.capture_stdout(ctx):
            if off:
                ctx.emit("stage", key="offline", label="离线环境准备", percent=0)
                prep = spec.get("offline_prepare")
                if prep and not prep(config, ctx):
                    ctx.emit("done", success=False, error="离线环境准备失败")
                    return False
            ok = mspec["deploy"](config)
            if ok and not ctx.cancelled:
                _install_log_cleanup(spec, config, ctx, hosts)
        if ctx.cancelled:
            ctx.emit("done", success=False, cancelled=True)
            return False
        # 多机部署时组件可写 _HOST_RESULTS 逐机标注；缺省按整体结果
        results = config.get("_HOST_RESULTS") or {}
        for h in hosts:
            ctx.host_status(h, results.get(h, "ok" if ok else "failed"))
        ctx.emit("done", success=bool(ok))
        return bool(ok)
    except context.DeployCancelled:
        ctx.emit("done", success=False, cancelled=True)
        return False
    except Exception as e:
        ctx.log(traceback.format_exc(), level="error")
        ctx.emit("done", success=False, error=str(e))
        return False
    finally:
        context.set_current(None)


def _install_log_cleanup(spec, config, ctx, hosts):
    """部署成功后逐机安装日志清理（保留 30 天 / 上限 5GB）；失败仅告警。"""
    log_dirs_fn = spec.get("log_dirs")
    if not log_dirs_fn:
        return
    dirs = log_dirs_fn(config)
    script_dir = spec.get("script_dir", lambda c: "/opt/scripts")(config)
    comp = spec["key"]
    for h in hosts:
        ssh = common.ssh_for(config, h)
        if ssh is None:
            ctx.log(f"⚠️ {h} 日志清理安装失败：SSH 连接失败", level="warn")
            continue
        ok, msg = common.setup_log_cleanup(ssh, comp, dirs, script_dir)
        ssh.close()
        if ok:
            print(f"✅ {h} 日志清理已启用（{comp}-log-clean.timer）")
        else:
            ctx.log(f"⚠️ {h} 日志清理安装失败，请手动检查 {comp}-log-clean.timer: {msg}", level="warn")


def run_teardown(spec, config, ctx):
    """新组件卸载清理（声明式 teardown 规格，支持 callable 按 config 派生）。"""
    ctx.set_stage_weights({"clean": 90, "check": 10})
    context.set_current(ctx)
    try:
        td = spec["teardown"]
        if callable(td):
            td = td(config)
        with context.capture_stdout(ctx):
            ok = common.teardown_hosts(config, ctx, td)
        ctx.emit("done", success=bool(ok))
        return bool(ok)
    except context.DeployCancelled:
        ctx.emit("done", success=False, cancelled=True)
        return False
    except Exception as e:
        ctx.log(traceback.format_exc(), level="error")
        ctx.emit("done", success=False, error=str(e))
        return False
    finally:
        context.set_current(None)