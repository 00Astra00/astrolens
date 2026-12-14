"""Probe which deep-star-catalogue services are reachable from this machine."""
from __future__ import annotations

import ssl
import sys
import urllib.parse
import urllib.request

UA = {"User-Agent": "AstroLens-setup/1.0"}

CANDIDATES = [
    ("vizier-tap-cds", "https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync?request=doQuery&lang=ADQL&format=csv&query=SELECT%20TOP%201%20RA_ICRS%20FROM%20%22I/259/tyc2%22"),
    ("vizier-tap-cds-http", "http://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync?request=doQuery&lang=ADQL&format=csv&query=SELECT%20TOP%201%20RA_ICRS%20FROM%20%22I/259/tyc2%22"),
    ("vizier-tsv", "https://vizier.cds.unistra.fr/viz-bin/asu-tsv?-source=I/259/tyc2&-c=83.8+-5.4&-c.r=0.2&-c.u=deg&-out=RAdeg,DEdeg,VTmag&-out.max=100"),
    ("vizier-tap-u-strasbourg", "https://tapvizier.u-strasbg.fr/TAPVizieR/tap/sync?request=doQuery&lang=ADQL&format=csv&query=SELECT%20TOP%201%20RA_ICRS%20FROM%20%22I/259/tyc2%22"),
    ("heasarc-tap", "https://heasarc.gsfc.nasa.gov/xamin/vo/tap/sync?request=doQuery&lang=ADQL&format=csv&query=SELECT%20TOP%201%20ra%20FROM%20tycho2"),
    ("gaia-archive", "https://gea.esac.esa.int/tap-server/tap/sync?request=doQuery&lang=ADQL&format=csv&query=SELECT%20TOP%201%20ra%20FROM%20gaiadr3.gaia_source"),
    ("db-astro", "https://dc.zah.uni-heidelberg.de/tap/sync?request=doQuery&lang=ADQL&format=csv&query=SELECT%20TOP%201%20ra%20FROM%20gaia.edr3lite"),
    ("github-raw", "https://raw.githubusercontent.com/astronexus/HYG-Database/main/README.md"),
    ("jsdelivr-gh", "https://cdn.jsdelivr.net/gh/astronexus/HYG-Database@main/README.md"),
    ("noirlab", "https://noirlab.edu/public/media/archives/images/large/noao-m57.jpg"),
    ("esahubble", "https://cdn.esahubble.org/archives/images/screen/heic0601a.jpg"),
    ("astrometry-net", "https://nova.astrometry.net/api/"),
]


def main():
    ctx_noverify = ssl.create_default_context()
    ctx_noverify.check_hostname = False
    ctx_noverify.verify_mode = ssl.CERT_NONE

    for label, url in CANDIDATES:
        for name, ctx in (("TLS", None), ("no-verify", ctx_noverify)):
            try:
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=25, context=ctx) as r:
                    body = r.read(180)
                    print(f"OK   {label:26s} [{name:9s}] {r.status} "
                          f"ct={r.headers.get('Content-Type', '')[:30]} "
                          f"body={body[:60]!r}")
                    break
            except Exception as e:  # noqa: BLE001
                msg = str(e)[:90]
                if name == "no-verify":
                    print(f"FAIL {label:26s} [{name:9s}] {msg}")
                else:
                    last = msg
    return 0


if __name__ == "__main__":
    sys.exit(main())
