"""SQLite persistence layer (stdlib sqlite3, no ORM)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

from .config import DB_PATH

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    username     TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    pw_hash      TEXT NOT NULL,
    salt         TEXT NOT NULL,
    is_admin     INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    last_login   REAL
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    user_agent TEXT
);

CREATE TABLE IF NOT EXISTS images (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    original     TEXT NOT NULL,
    basename     TEXT NOT NULL,
    width        INTEGER NOT NULL DEFAULT 0,
    height       INTEGER NOT NULL DEFAULT 0,
    bytes        INTEGER NOT NULL DEFAULT 0,
    fmt          TEXT NOT NULL DEFAULT '',
    sha256       TEXT,
    exif_json    TEXT NOT NULL DEFAULT '{}',
    header_json  TEXT NOT NULL DEFAULT '{}',
    context_json TEXT NOT NULL DEFAULT '{}',
    notes        TEXT NOT NULL DEFAULT '',
    uploaded_at  REAL NOT NULL,
    is_public    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_images_user ON images(user_id, uploaded_at DESC);

CREATE TABLE IF NOT EXISTS results (
    image_id     INTEGER PRIMARY KEY,
    ok           INTEGER NOT NULL DEFAULT 0,
    method       TEXT NOT NULL DEFAULT '',
    message      TEXT NOT NULL DEFAULT '',
    wcs_json     TEXT,
    rms_arcsec   REAL,
    n_matched    INTEGER DEFAULT 0,
    fov_json     TEXT,
    stats_json   TEXT,
    report_json  TEXT,
    objects_json TEXT,
    explain_json TEXT,
    annotated    TEXT,
    thumbnail    TEXT,
    elapsed_s    REAL,
    job_id       INTEGER,
    created_at   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    image_id     INTEGER NOT NULL,
    state        TEXT NOT NULL DEFAULT 'queued',
    stage        INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL,
    started      REAL,
    finished     REAL,
    error        TEXT,
    options_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_jobs_image ON jobs(image_id, id DESC);

CREATE TABLE IF NOT EXISTS observations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    image_id     INTEGER,
    title        TEXT NOT NULL DEFAULT '',
    object_name  TEXT NOT NULL DEFAULT '',
    object_label TEXT NOT NULL DEFAULT '',
    observed_at  TEXT NOT NULL,
    location     TEXT DEFAULT '',
    instrument   TEXT DEFAULT '',
    notes        TEXT DEFAULT '',
    rating       INTEGER DEFAULT 0,
    is_public    INTEGER NOT NULL DEFAULT 0,
    plan_id      INTEGER,
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_obs_user ON observations(user_id, observed_at DESC);

CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    data_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_profiles_user ON profiles(user_id, kind);
CREATE TABLE IF NOT EXISTS user_preferences (
    user_id INTEGER PRIMARY KEY,
    site_id INTEGER,
    equipment_id TEXT
);
CREATE TABLE IF NOT EXISTS target_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    target_name TEXT NOT NULL,
    target_label TEXT NOT NULL,
    ra REAL NOT NULL,
    dec REAL NOT NULL,
    size_deg REAL NOT NULL DEFAULT 0,
    planned_for TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'todo',
    notes TEXT NOT NULL DEFAULT '',
    context_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(user_id, target_name, planned_for)
);
CREATE TABLE IF NOT EXISTS survey_cache (
    key TEXT PRIMARY KEY,
    survey TEXT NOT NULL,
    ra REAL NOT NULL,
    dec REAL NOT NULL,
    fov REAL NOT NULL,
    created_at REAL NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA foreign_keys=ON")
            _conn.executescript(SCHEMA)
            columns = {r[1] for r in _conn.execute("PRAGMA table_info(results)")}
            if "job_id" not in columns:
                _conn.execute("ALTER TABLE results ADD COLUMN job_id INTEGER")
            for table, fields in {
                "images": {"context_json": "TEXT NOT NULL DEFAULT '{}'", "notes": "TEXT NOT NULL DEFAULT ''"},
                "observations": {"plan_id": "INTEGER"},
            }.items():
                columns = {r[1] for r in _conn.execute(f"PRAGMA table_info({table})")}
                for name, declaration in fields.items():
                    if name not in columns:
                        _conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
            _conn.commit()
        return _conn


def q(sql: str, params: Iterable = ()) -> List[sqlite3.Row]:
    with _lock:
        cur = connect().execute(sql, tuple(params))
        rows = cur.fetchall()
        cur.close()
        return rows


def one(sql: str, params: Iterable = ()) -> Optional[sqlite3.Row]:
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql: str, params: Iterable = ()) -> int:
    with _lock:
        conn = connect()
        try:
            cur = conn.execute(sql, tuple(params))
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise
        rid = cur.lastrowid
        cur.close()
        return rid


# ------------------------------------------------------------------ helpers
def create_user(username: str, pw_hash: str, salt: str, display_name: str = "",
                is_admin: bool = False) -> int:
    return ex("INSERT INTO users(username, display_name, pw_hash, salt, is_admin, created_at)"
              " VALUES(?,?,?,?,?,?)",
              (username, display_name or username, pw_hash, salt, 1 if is_admin else 0, time.time()))


def user_by_name(username: str):
    return one("SELECT * FROM users WHERE username = ?", (username,))


def user_by_id(uid: int):
    return one("SELECT * FROM users WHERE id = ?", (uid,))


def user_count() -> int:
    r = one("SELECT COUNT(*) AS c FROM users")
    return int(r["c"]) if r else 0


def create_session(token: str, user_id: int, days: int = 30, ua: str = "") -> None:
    now = time.time()
    ex("INSERT OR REPLACE INTO sessions(token, user_id, created_at, expires_at, user_agent)"
       " VALUES(?,?,?,?,?)", (token, user_id, now, now + days * 86400, ua[:200]))


def session_user(token: str):
    if not token:
        return None
    r = one("SELECT * FROM sessions WHERE token = ?", (token,))
    if not r:
        return None
    if r["expires_at"] < time.time():
        ex("DELETE FROM sessions WHERE token = ?", (token,))
        return None
    return user_by_id(int(r["user_id"]))


def drop_session(token: str) -> None:
    ex("DELETE FROM sessions WHERE token = ?", (token,))


def purge_sessions() -> None:
    ex("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))


def add_image(user_id: int, original: str, basename: str, width: int, height: int,
              nbytes: int, fmt: str, sha: str, exif: Dict, header: Dict) -> int:
    return ex("INSERT INTO images(user_id, original, basename, width, height, bytes, fmt,"
              " sha256, exif_json, header_json, uploaded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (user_id, original, basename, width, height, nbytes, fmt, sha,
               json.dumps(exif, ensure_ascii=False), json.dumps(header, ensure_ascii=False),
               time.time()))


def save_result(image_id: int, **kw) -> None:
    fields = ["ok", "method", "message", "wcs_json", "rms_arcsec", "n_matched",
              "fov_json", "stats_json", "report_json", "objects_json", "explain_json",
              "annotated", "thumbnail", "elapsed_s", "job_id"]
    vals: Dict[str, Any] = {k: kw.get(k) for k in fields}
    vals["ok"] = 1 if kw.get("ok") else 0
    for k in ("wcs_json", "fov_json", "stats_json", "report_json", "objects_json",
              "explain_json"):
        v = vals[k]
        vals[k] = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) and v is not None else v
    ex(f"""INSERT OR REPLACE INTO results(image_id, ok, method, message, wcs_json,
            rms_arcsec, n_matched, fov_json, stats_json, report_json, objects_json,
            explain_json, annotated, thumbnail, elapsed_s, job_id, created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
       (image_id, vals["ok"], vals["method"] or "", vals["message"] or "",
        vals["wcs_json"], vals["rms_arcsec"], vals["n_matched"], vals["fov_json"],
        vals["stats_json"], vals["report_json"], vals["objects_json"],
        vals["explain_json"], vals["annotated"], vals["thumbnail"],
        vals["elapsed_s"], vals["job_id"], time.time()))


def latest_job(image_id: int):
    return one("SELECT * FROM jobs WHERE image_id = ? ORDER BY id DESC LIMIT 1", (image_id,))


def create_job(image_id: int, options: Optional[Dict] = None) -> Dict:
    with _lock:
        current = latest_job(image_id)
        if current and current["state"] in ("queued", "running"):
            return {**dict(current), "created": False}
        jid = ex("INSERT INTO jobs(image_id, created_at, options_json) VALUES(?,?,?)",
                 (image_id, time.time(), json.dumps(options or {}, ensure_ascii=False)))
        return {**dict(one("SELECT * FROM jobs WHERE id = ?", (jid,))), "created": True}


def update_job(job_id: int, **kw) -> None:
    fields = {k: v for k, v in kw.items()
              if k in ("state", "stage", "started", "finished", "error")}
    if fields:
        ex("UPDATE jobs SET " + ", ".join(f"{k} = ?" for k in fields) + " WHERE id = ?",
           (*fields.values(), job_id))


def active_jobs(user_id: int) -> List[sqlite3.Row]:
    return q("""SELECT j.* FROM jobs j JOIN images i ON i.id = j.image_id
                WHERE i.user_id = ? AND j.state IN ('queued', 'running')
                ORDER BY j.id DESC""", (user_id,))


def recover_jobs() -> None:
    """Reconcile jobs left behind by a stopped server, retaining saved results."""
    with _lock:
        ex("""UPDATE jobs SET state = 'done', stage = 6, finished = ?
              WHERE state IN ('queued', 'running') AND EXISTS
              (SELECT 1 FROM results r WHERE r.image_id = jobs.image_id AND r.job_id = jobs.id)""",
           (time.time(),))
        ex("""UPDATE jobs SET state = 'error', finished = ?,
              error = '服务重启，处理已中断；原图已保留，请重新处理。'
              WHERE state IN ('queued', 'running')""", (time.time(),))


def image_row(image_id: int, user_id: Optional[int] = None):
    if user_id is None:
        return one("SELECT * FROM images WHERE id = ?", (image_id,))
    return one("SELECT * FROM images WHERE id = ? AND user_id = ?", (image_id, user_id))


def result_row(image_id: int):
    return one("SELECT * FROM results WHERE image_id = ?", (image_id,))


def gallery(user_id: int, limit: int = 200, offset: int = 0,
            search: str = "", status: str = "", instrument: str = "",
            date_from: str = "", date_to: str = "", count_only: bool = False):
    """One row per image with everything the gallery needs to render a card.

    All the result columns are selected here so the gallery never has to issue a
    second query per image (it used to, just to read ``objects_json``).
    """
    where = ["i.user_id = ?"]
    args: list = [user_id]
    if search:
        where.append("(i.basename LIKE ? OR r.objects_json LIKE ? OR i.notes LIKE ?)")
        args += [f"%{search}%"] * 3
    if instrument:
        where.append("COALESCE(json_extract(i.context_json, '$.equipment.label'), "
                     "json_extract(r.stats_json, '$.exif.INSTRUME'), json_extract(r.stats_json, '$.exif.TELESCOP'), '') LIKE ?")
        args.append(f"%{instrument}%")
    if status == "solved":
        where.append("r.ok = 1 AND COALESCE(j.state, 'done') = 'done'")
    elif status == "unsolved":
        where.append("r.ok = 0 AND COALESCE(j.state, 'done') = 'done'")
    elif status == "processing":
        where.append("j.state IN ('queued', 'running')")
    elif status == "error":
        where.append("j.state = 'error'")
    shot_date = ("substr(COALESCE(json_extract(r.stats_json, '$.exif.DATE-OBS'), "
                 "json_extract(r.stats_json, '$.exif.DATE_OBS'), date(i.uploaded_at, 'unixepoch', 'localtime')), 1, 10)")
    for value, op in ((date_from, ">="), (date_to, "<=")):
        if value:
            where.append(f"{shot_date} {op} ?")
            args.append(value)
    source = (" FROM images i LEFT JOIN results r ON r.image_id = i.id "
              "LEFT JOIN jobs j ON j.id = (SELECT MAX(j2.id) FROM jobs j2 WHERE j2.image_id = i.id) "
              "WHERE " + " AND ".join(where))
    if count_only:
        return int(one("SELECT COUNT(*) AS n" + source, args)["n"])
    return q("""SELECT i.*, r.ok, r.method, r.fov_json, r.annotated, r.thumbnail,
                       r.report_json, r.stats_json, r.objects_json,
                       r.rms_arcsec, r.n_matched, r.job_id AS result_job_id
             """ + source + " ORDER BY i.uploaded_at DESC, i.id DESC LIMIT ? OFFSET ?",
             (*args, limit, offset))


def delete_image(image_id: int, user_id: int) -> bool:
    row = image_row(image_id, user_id)
    if not row:
        return False
    ex("DELETE FROM results WHERE image_id = ?", (image_id,))
    ex("DELETE FROM jobs WHERE image_id = ?", (image_id,))
    ex("DELETE FROM observations WHERE image_id = ? AND user_id = ?", (image_id, user_id))
    ex("DELETE FROM images WHERE id = ?", (image_id,))
    return True


def captured_object_names(user_id: int) -> List[str]:
    """Every deep-sky object the user has already photographed (names + labels)."""
    rows = q("""SELECT objects_json FROM results r JOIN images i ON i.id = r.image_id
                WHERE i.user_id = ?""", (user_id,))
    names: List[str] = []
    for r in rows:
        try:
            objs = json.loads(r["objects_json"] or "[]")
        except Exception:  # noqa: BLE001
            continue
        for o in objs:
            if o.get("kind") != "dso":
                continue
            for key in ("name", "label"):
                v = (o.get(key) or "").strip()
                if v:
                    names.append(v.upper())
            if o.get("messier"):
                try:
                    names.append("M%d" % int(str(o["messier"]).strip()))
                except ValueError:
                    pass
    return names


def add_observation(user_id: int, **kw) -> int:
    return write_observation(user_id, kw)


def write_observation(user_id: int, values: Dict, oid: Optional[int] = None,
                      complete_plan: bool = False) -> int:
    fields = {k: values.get(k, "") for k in
              ("title", "object_name", "object_label", "observed_at", "location", "instrument", "notes")}
    fields.update(image_id=values.get("image_id"), plan_id=values.get("plan_id"),
                  rating=int(values.get("rating") or 0), is_public=1 if values.get("is_public") else 0)
    with _lock:
        conn = connect()
        with conn:
            if oid is None:
                fields.update(user_id=user_id, created_at=time.time())
                cursor = conn.execute("INSERT INTO observations(" + ",".join(fields) + ") VALUES(" +
                                      ",".join("?" for _ in fields) + ")", tuple(fields.values()))
                oid = cursor.lastrowid
            else:
                conn.execute("UPDATE observations SET " + ",".join(f"{k} = ?" for k in fields) +
                             " WHERE id = ? AND user_id = ?", (*fields.values(), oid, user_id))
            if complete_plan:
                updated = conn.execute("UPDATE target_plans SET status = 'done', updated_at = ? WHERE id = ? AND user_id = ?",
                                       (time.time(), fields["plan_id"], user_id))
                if updated.rowcount != 1:
                    raise ValueError("关联计划不存在，日志未保存")
    return oid


def list_observations(user_id: int, limit: int = 300) -> List[sqlite3.Row]:
    return q("""SELECT o.*, r.thumbnail AS thumbnail, i.basename AS basename
                FROM observations o
                LEFT JOIN images i ON i.id = o.image_id
                LEFT JOIN results r ON r.image_id = o.image_id
                WHERE o.user_id = ? ORDER BY o.observed_at DESC, o.id DESC LIMIT ?""",
             (user_id, limit))


def delete_observation(oid: int, user_id: int) -> bool:
    r = one("SELECT id FROM observations WHERE id = ? AND user_id = ?", (oid, user_id))
    if not r:
        return False
    ex("DELETE FROM observations WHERE id = ?", (oid,))
    return True
