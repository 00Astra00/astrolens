"""Very small account system: pbkdf2 passwords + signed session cookies."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Optional

from fastapi import HTTPException, Request

from . import db
from .config import settings

PBKDF2_ROUNDS = 240_000
COOKIE = "astrolens_session"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fa5-]{2,24}$")


def hash_password(password: str, salt: Optional[str] = None):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             bytes.fromhex(salt), PBKDF2_ROUNDS)
    return dk.hex(), salt


def verify_password(password: str, pw_hash: str, salt: str) -> bool:
    try:
        calc, _ = hash_password(password, salt)
    except Exception:  # noqa: BLE001
        return False
    return hmac.compare_digest(calc, pw_hash)


def check_username(name: str) -> bool:
    return bool(USERNAME_RE.match(name or ""))


def register(username: str, password: str, display_name: str = "",
             invite: str = "") -> int:
    username = (username or "").strip()
    if not check_username(username):
        raise HTTPException(400, "用户名需为 2-24 位中文、字母、数字、下划线或连字符")
    if len(password or "") < 6:
        raise HTTPException(400, "密码至少 6 位")
    if db.user_count() >= int(settings["max_users"]):
        raise HTTPException(403, f"本站已达用户上限（{settings['max_users']} 人），请联系管理员")
    if not settings["allow_open_registration"]:
        if not settings["invite_code"] or invite.strip() != settings["invite_code"]:
            raise HTTPException(403, "注册需要邀请码")
    if db.user_by_name(username):
        raise HTTPException(400, "该用户名已被占用")
    pw_hash, salt = hash_password(password)
    uid = db.create_user(username, pw_hash, salt, display_name or username,
                         is_admin=(db.user_count() == 0))
    return uid


def ensure_admin(username: str, password: str) -> int:
    """Create the first account if the database is empty."""
    if db.user_count() > 0:
        raise HTTPException(400, "已存在用户，无法再次初始化")
    return register(username, password, display_name=username, invite=settings["invite_code"])


def login(username: str, password: str, ua: str = "") -> str:
    row = db.user_by_name((username or "").strip())
    if not row or not verify_password(password, row["pw_hash"], row["salt"]):
        raise HTTPException(401, "用户名或密码不正确")
    token = secrets.token_urlsafe(32)
    db.create_session(token, int(row["id"]), ua=ua)
    db.ex("UPDATE users SET last_login = ? WHERE id = ?", (time.time(), row["id"]))
    return token


def current_user(session_token: Optional[str] = None, request: Optional[Request] = None):
    token = session_token
    if not token and request is not None:
        token = request.cookies.get(COOKIE)
    if not token:
        return None
    return db.session_user(token)


def require_user(request: Request):
    user = current_user(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "请先登录")
    return user


def change_password(user_id: int, old: str, new: str) -> None:
    row = db.user_by_id(user_id)
    if not row or not verify_password(old, row["pw_hash"], row["salt"]):
        raise HTTPException(400, "原密码不正确")
    if len(new or "") < 6:
        raise HTTPException(400, "新密码至少 6 位")
    pw_hash, salt = hash_password(new)
    db.ex("UPDATE users SET pw_hash = ?, salt = ? WHERE id = ?", (pw_hash, salt, user_id))
    db.ex("DELETE FROM sessions WHERE user_id = ?", (user_id,))
