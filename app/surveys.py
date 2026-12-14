"""Whitelisted CDS survey cutouts and bounded, non-evicting local cache."""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import threading
import time

import httpx
from PIL import Image

from . import db
from .config import DATA_DIR

CACHE_DIR = os.path.join(DATA_DIR, "survey_cache")
SURVEYS = {"dss2_color": {"hips":"CDS/P/DSS2/color","label":"DSS2 彩色"},
           "dss2_red": {"hips":"CDS/P/DSS2/red","label":"DSS2 红波段"}}
ENDPOINTS = ("https://alasky.cds.unistra.fr/hips-image-services/hips2fits",
             "https://alaskybis.cds.unistra.fr/hips-image-services/hips2fits")
MAX_BYTES = 4*1024*1024
_lock = threading.Lock()


def _download(params):
    for endpoint in ENDPOINTS:
        try:
            with httpx.Client(timeout=httpx.Timeout(12,connect=5),trust_env=False) as client:
                with client.stream("GET",endpoint,params=params) as response:
                    response.raise_for_status()
                    chunks, total = [], 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > MAX_BYTES:
                            raise ValueError("巡天服务返回的图像过大")
                        chunks.append(chunk)
                    data = b"".join(chunks)
            with Image.open(io.BytesIO(data)) as image:
                if image.format != "JPEG" or image.size != (512,512):
                    raise ValueError("巡天服务未返回预期的图像")
                image.verify()
            return data
        except (httpx.HTTPError,OSError,ValueError):
            continue
    raise ValueError("巡天底图暂不可用，已保留本地星图；可尝试另一波段或稍后重试")


def cutout(survey: str, ra: float, dec: float, fov: float, cache_only: bool = False):
    if survey not in SURVEYS:
        raise ValueError("不支持的巡天底图")
    if not all(math.isfinite(x) for x in (ra,dec,fov)) or not -90 <= dec <= 90 or not 0.05 <= fov <= 30:
        raise ValueError("底图中心或视场无效（支持 0.05°–30°）")
    ra,dec,fov = round(ra%360,6)%360,round(dec,6),round(fov,6)
    with _lock:
        row = db.one("""SELECT * FROM survey_cache WHERE survey = ? AND abs(ra-?) < 0.000001
                      AND abs(dec-?) < 0.000001 AND fov >= ? ORDER BY fov LIMIT 1""", (survey,ra,dec,fov))
        if row and os.path.isfile(os.path.join(CACHE_DIR,row["key"]+".jpg")):
            return _metadata(dict(row),True)
        if cache_only:
            return {"ok":False,"message":"该视图尚无缓存，已保留本地星图"}
        os.makedirs(CACHE_DIR,exist_ok=True)
        files = [f for f in os.scandir(CACHE_DIR) if f.name.endswith(".jpg") and f.is_file()]
        cache_bytes = sum(f.stat().st_size for f in files)
        if len(files) >= 128 or cache_bytes >= 100*1024*1024:
            return {"ok":False,"message":"底图缓存已满，仍可使用已有缓存与本地星图"}
        params = {"hips":SURVEYS[survey]["hips"],"ra":ra,"dec":dec,"fov":fov,
                  "width":512,"height":512,"projection":"STG","coordsys":"icrs",
                  "rotation_angle":0,"inverse_longitude":"false","format":"jpg"}
        extent = 4*math.tan(math.radians(fov)/4)*180/math.pi
        params["wcs"] = json.dumps({"NAXIS1":512,"NAXIS2":512,"WCSAXES":2,
            "CRPIX1":256.5,"CRPIX2":256.5,"CDELT1":-extent/512,"CDELT2":extent/512,
            "CUNIT1":"deg","CUNIT2":"deg","CTYPE1":"RA---STG","CTYPE2":"DEC--STG",
            "CRVAL1":ra,"CRVAL2":dec},sort_keys=True)
        try:
            data = _download(params)
        except ValueError as e:
            return {"ok":False,"message":str(e)}
        if cache_bytes+len(data) > 100*1024*1024:
            return {"ok":False,"message":"底图缓存已满，仍可使用已有缓存与本地星图"}
        key = hashlib.sha256(json.dumps(params,sort_keys=True).encode()).hexdigest()
        path = os.path.join(CACHE_DIR,key+".jpg")
        with open(path+".tmp","wb") as stream:
            stream.write(data)
        os.replace(path+".tmp",path)
        db.ex("INSERT OR REPLACE INTO survey_cache(key,survey,ra,dec,fov,created_at) VALUES(?,?,?,?,?,?)",
              (key,survey,ra,dec,fov,time.time()))
        return _metadata({"key":key,"survey":survey,"ra":ra,"dec":dec,"fov":fov},False)


def _metadata(row, cached):
    return {"ok":True,"key":row["key"],"ra":row["ra"],"dec":row["dec"],"fov":row["fov"],
            "projection":"STG","width":512,"height":512,"cached":cached,
            "url":"/api/surveys/image/"+row["key"],"survey":row["survey"],
            "credit":SURVEYS[row["survey"]]["label"]+" · DSS/STScI/ESO · CDS HiPS2FITS"}
