"""Diagnose the astrometry.net connection from this machine."""
from __future__ import annotations

import json
import os
import socket
import ssl
import sys
import urllib.request

import httpx

API = "https://nova.astrometry.net/api"
KEY = None
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

cfg_path = os.path.join(ROOT, "data", "config.json")
if os.path.exists(cfg_path):
    with open(cfg_path, "r", encoding="utf-8") as f:
        KEY = json.load(f).get("astrometry_api_key")
print("key loaded:", (KEY[:4] + "…" + KEY[-4:]) if KEY else None)


def show(title, fn):
    print(f"\n--- {title} ---")
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        print("   FAILED:", type(e).__name__, str(e)[:200])


# 1. DNS
def dns():
    infos = socket.getaddrinfo("nova.astrometry.net", 443)
    for fam, *_rest, addr in infos[:4]:
        print(f"   {fam} -> {addr}")


# 2. plain TCP connect
def tcp():
    s = socket.create_connection(("nova.astrometry.net", 443), timeout=20)
    print("   TCP connected, peer =", s.getpeername())
    s.close()


# 3. TLS handshake
def tls():
    ctx = ssl.create_default_context()
    with socket.create_connection(("nova.astrometry.net", 443), timeout=20) as s:
        with ctx.wrap_socket(s, server_hostname="nova.astrometry.net") as ss:
            print("   TLS ok:", ss.version(), ss.cipher()[0])
            print("   peer cert subject:", ss.getpeercert().get("subject"))


# 4. raw urllib GET
def urllib_get():
    req = urllib.request.Request(API + "/", headers={"User-Agent": "AstroLens/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print("   status", r.status, "len", len(r.read()))


# 5. httpx GET (what the app uses)
def httpx_get():
    with httpx.Client(timeout=30.0) as c:
        r = c.get(API + "/")
        print("   status", r.status_code, "len", len(r.content))


# 6. httpx GET with trust_env=False (bypass system proxy)
def httpx_get_noproxy():
    with httpx.Client(timeout=30.0, trust_env=False) as c:
        r = c.get(API + "/")
        print("   status", r.status_code, "len", len(r.content))


# 7. the actual login POST the app performs
def httpx_login():
    with httpx.Client(timeout=30.0) as c:
        r = c.post(API + "/login",
                   data={"request-json": json.dumps({"apikey": KEY or ""})})
        print("   status", r.status_code, "body:", r.text[:200])


def httpx_login_noproxy():
    with httpx.Client(timeout=30.0, trust_env=False) as c:
        r = c.post(API + "/login",
                   data={"request-json": json.dumps({"apikey": KEY or ""})})
        print("   status", r.status_code, "body:", r.text[:200])


show("DNS resolve", dns)
show("TCP connect :443", tcp)
show("TLS handshake", tls)
show("urllib GET /api/", urllib_get)
show("httpx GET /api/ (default, honours proxy env)", httpx_get)
show("httpx GET /api/ (trust_env=False)", httpx_get_noproxy)
show("httpx POST /api/login  (default)", httpx_login)
show("httpx POST /api/login  (trust_env=False)", httpx_login_noproxy)

print("\n--- proxy env vars ---")
for k, v in os.environ.items():
    if "proxy" in k.lower():
        print(f"   {k} = {v}")
