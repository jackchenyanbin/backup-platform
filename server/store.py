# -*- coding: utf-8 -*-
"""任务历史持久化：SQLite + Fernet 加密参数（含 SSH/PG 密码）。

密钥保存在 data/secret.key（首次启动生成）；历史列表对外只展示脱敏参数，
一键重部署在服务端解密后执行，密码不回传前端。
"""
import json
import os
import sqlite3
import threading
from datetime import datetime

from cryptography.fernet import Fernet

DATA_DIR = os.environ.get("PG_DEPLOY_DATA_DIR", "data")
DB_PATH = os.path.join(DATA_DIR, "pgdeploy.db")
KEY_PATH = os.path.join(DATA_DIR, "secret.key")
_LOCK = threading.Lock()

SECRET_FIELDS = ("ssh_pass", "pg_pass", "replicator_pass")


def _fernet():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(KEY_PATH):
        with open(KEY_PATH, "wb") as f:
            f.write(Fernet.generate_key())
    with open(KEY_PATH, "rb") as f:
        return Fernet(f.read().strip())


def _conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with _LOCK, _conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS tasks(
            id TEXT PRIMARY KEY, kind TEXT, mode TEXT, title TEXT,
            status TEXT, params_enc TEXT, error TEXT, bundle_path TEXT,
            created_at TEXT, finished_at TEXT)""")
        # 多组件扩展：旧库平滑补 component 列（历史任务默认 pg）
        cols = [r[1] for r in c.execute("PRAGMA table_info(tasks)")]
        if "component" not in cols:
            c.execute("ALTER TABLE tasks ADD COLUMN component TEXT DEFAULT 'pg'")
        # 服务重启时把中断的 running 任务标记为失败
        c.execute("UPDATE tasks SET status='failed', error='服务重启，任务中断', "
                  "finished_at=? WHERE status='running'",
                  (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),))


def _mask(params):
    p = json.loads(json.dumps(params))
    for h in p.get("hosts", []):
        if h.get("ssh_pass"):
            h["ssh_pass"] = "******"
    helper = p.get("helper") or {}
    if helper.get("ssh_pass"):
        helper["ssh_pass"] = "******"
    # 各组件密码字段统一脱敏（*_pass / *_password）
    for k in list(p.keys()):
        if (k.endswith("_pass") or k.endswith("_password")) and p[k]:
            p[k] = "******"
    return p


def create_task(task_id, kind, mode, title, params, component="pg"):
    enc = _fernet().encrypt(json.dumps(params, ensure_ascii=False).encode("utf-8"))
    with _LOCK, _conn() as c:
        c.execute("INSERT INTO tasks(id,kind,mode,title,status,params_enc,error,"
                  "bundle_path,created_at,finished_at,component) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (task_id, kind, mode, title, "running", enc.decode(),
                   "", "", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "", component))


def finish_task(task_id, status, error="", bundle_path=""):
    with _LOCK, _conn() as c:
        c.execute("UPDATE tasks SET status=?, error=?, bundle_path=?, finished_at=? WHERE id=?",
                  (status, error[:2000], bundle_path,
                   datetime.now().strftime("%Y-%m-%d %H:%M:%S"), task_id))


def list_tasks(page=1, page_size=20, kind=None):
    """分页查询历史任务：返回 (当页列表, 总数)。"""
    where, args = "", []
    if kind:
        where, args = "WHERE kind=?", [kind]
    with _conn() as c:
        total = c.execute(f"SELECT COUNT(*) FROM tasks {where}", args).fetchone()[0]
        rows = c.execute(
            f"SELECT * FROM tasks {where} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            args + [page_size, (page - 1) * page_size]).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["params"] = _mask(json.loads(_fernet().decrypt(d.pop("params_enc").encode())))
        except Exception:
            d["params"] = {}
        out.append(d)
    return out, total


def get_task(task_id):
    with _conn() as c:
        r = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    try:
        d["params"] = _mask(json.loads(_fernet().decrypt(d.pop("params_enc").encode())))
    except Exception:
        d["params"] = {}
    return d


def get_params(task_id):
    """服务端内部使用：解密完整参数（重部署/状态查询）。"""
    with _conn() as c:
        r = c.execute("SELECT params_enc FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not r:
        return None
    return json.loads(_fernet().decrypt(r["params_enc"].encode()))