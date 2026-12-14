"""How many catalogue stars are actually available at different fields?"""
from __future__ import annotations

import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.catalog import catalog  # noqa: E402

TARGETS = [
    ("M42", 83.819, -5.390), ("M57", 283.396, 33.029), ("M51", 202.470, 47.195),
    ("M31", 10.685, 41.269), ("M45", 56.869, 24.105), ("M13", 250.423, 36.461),
    ("M1", 83.633, 22.015), ("NGC 5139", 201.691, -47.480),
    ("NGC 7293", 337.411, -20.837), ("NGC 2237", 97.728, 5.049),
]
RADII = [0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0]


def main():
    catalog.load()
    mags_all = np.asarray(catalog.stars["mag"], dtype=float)
    print("HYG catalogue magnitude histogram")
    for lo in range(-2, 12):
        n = int(((mags_all >= lo) & (mags_all < lo + 1)).sum())
        print(f"  mag {lo:3d}..{lo + 1:<3d} : {n:7d}")
    print(f"  total (<=11.5): {len(mags_all)}")
    print(f"  mag<=8: {int((mags_all <= 8).sum())}   "
          f"mag<=10: {int((mags_all <= 10).sum())}")

    print("\nStars available in a cone of radius R around each target")
    header = "target      " + "".join(f"{r:>9}°" for r in RADII)
    print(header)
    for name, ra, dec in TARGETS:
        row = f"{name:12s}"
        for r in RADII:
            idx = catalog.cone_stars(ra, dec, r, mag_limit=99.0, limit=200000)
            row += f"{len(idx):>10d}"
        print(row)

    print("\nSame, but only stars brighter than magnitude 11 (what a typical")
    print("photo actually shows):")
    print(header)
    for name, ra, dec in TARGETS:
        row = f"{name:12s}"
        for r in RADII:
            idx = catalog.cone_stars(ra, dec, r, mag_limit=11.0, limit=200000)
            row += f"{len(idx):>10d}"
        print(row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
