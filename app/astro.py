"""Spherical geometry and WCS helpers.

Coordinate conventions used throughout AstroLens:

* image pixel coordinates: ``x`` = column (0-based, left -> right),
  ``y`` = row (0-based, top -> bottom) -- i.e. numpy / Pillow order.
* tangent plane coordinates ``(xi, eta)`` in radians, ``xi`` towards
  increasing RA, ``eta`` towards increasing Dec.
* the default affine reproduces the standard "north up, east left" display
  orientation used by every astronomy application.
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

import numpy as np

D2R = math.pi / 180.0
R2D = 180.0 / math.pi


# --------------------------------------------------------------- projections
def gnomonic_forward(ra, dec, ra0: float, dec0: float):
    """Sky (deg) -> tangent plane (radians), gnomonic / TAN projection."""
    ra = np.asarray(ra, dtype=float) * D2R
    dec = np.asarray(dec, dtype=float) * D2R
    a0, d0 = ra0 * D2R, dec0 * D2R
    dra = ra - a0
    cosc = np.sin(dec) * math.sin(d0) + np.cos(dec) * math.cos(d0) * np.cos(dra)
    cosc = np.clip(cosc, -1.0, 1.0)
    xi = np.cos(dec) * np.sin(dra) / cosc
    eta = (np.sin(dec) * math.cos(d0) - np.cos(dec) * math.sin(d0) * np.cos(dra)) / cosc
    return xi, eta


def gnomonic_inverse(xi, eta, ra0: float, dec0: float):
    """Tangent plane (radians) -> sky (deg)."""
    xi = np.asarray(xi, dtype=float)
    eta = np.asarray(eta, dtype=float)
    a0, d0 = ra0 * D2R, dec0 * D2R
    rho = np.hypot(xi, eta)
    c = np.arctan(rho)
    sinc, cosc = np.sin(c), np.cos(c)
    safe = np.where(rho > 0, rho, 1.0)
    dec = np.arcsin(np.clip(cosc * math.sin(d0) + eta * sinc * math.cos(d0) / safe, -1.0, 1.0))
    ra = a0 + np.arctan2(xi * sinc, rho * math.cos(d0) * cosc - eta * math.sin(d0) * sinc)
    ra = np.where(rho > 0, ra, a0)
    dec = np.where(rho > 0, dec, d0)
    return (ra * R2D) % 360.0, dec * R2D


def angsep(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Angular separation in degrees."""
    a1, d1, a2, d2 = ra1 * D2R, dec1 * D2R, ra2 * D2R, dec2 * D2R
    cosd = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(a1 - a2)
    return math.acos(max(-1.0, min(1.0, cosd))) * R2D


def position_angle(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Position angle of point 2 as seen from point 1, degrees east of north."""
    a1, d1, a2, d2 = ra1 * D2R, dec1 * D2R, ra2 * D2R, dec2 * D2R
    dra = a2 - a1
    y = math.sin(dra) * math.cos(d2)
    x = math.cos(d1) * math.sin(d2) - math.sin(d1) * math.cos(d2) * math.cos(dra)
    return (math.atan2(y, x) * R2D) % 360.0


# ------------------------------------------------------------------ affine
def default_affine(scale_rad_per_px: float, rotation_deg: float, flip: bool = False) -> np.ndarray:
    """2x2 matrix mapping (pixel - crpix) to tangent-plane radians.

    ``rotation_deg`` is the position angle (east of north) of the image's
    "up" direction (decreasing y).
    """
    t = rotation_deg * D2R
    c, s = math.cos(t), math.sin(t)
    if not flip:
        # north up, east left
        A = np.array([[-c, -s], [s, -c]], dtype=float)
    else:
        A = np.array([[-c, s], [s, c]], dtype=float)
    return A * scale_rad_per_px


def orientation_from_affine(A: np.ndarray) -> float:
    """Position angle (east of north) of the image's -y (up) direction."""
    up = np.array([-A[0, 1], -A[1, 1]])
    return math.degrees(math.atan2(up[0], up[1])) % 360.0


def fit_affine_full(pixel_xy: np.ndarray, plane_xy: np.ndarray):
    """Fit ``plane = A @ pixel + t`` (6 free parameters). Returns (A, t)."""
    P = np.asarray(pixel_xy, dtype=float)
    Q = np.asarray(plane_xy, dtype=float)
    n = P.shape[0]
    M = np.zeros((2 * n, 6))
    b = np.zeros(2 * n)
    M[0::2, 0:2] = P
    M[0::2, 4] = 1.0
    M[1::2, 2:4] = P
    M[1::2, 5] = 1.0
    b[0::2] = Q[:, 0]
    b[1::2] = Q[:, 1]
    sol, *_ = np.linalg.lstsq(M, b, rcond=None)
    A = np.array([[sol[0], sol[1]], [sol[2], sol[3]]])
    t = np.array([sol[4], sol[5]])
    return A, t


# --------------------------------------------------------------------- WCS
class SimpleWCS:
    """TAN world coordinate solution.

    ``plane = A @ (pixel - crpix)`` then gnomonic-inverse around ``(ra0, dec0)``.
    """

    def __init__(self, ra0: float, dec0: float, scale_arcsec: float, rotation_deg: float,
                 width: int, height: int, flip: bool = False, affine=None,
                 crpix: Tuple[float, float] | None = None):
        self.ra0 = float(ra0)
        self.dec0 = float(dec0)
        self.width = int(width)
        self.height = int(height)
        self.flip = bool(flip)
        self.crpix = tuple(crpix) if crpix else (self.width / 2.0, self.height / 2.0)
        if affine is not None:
            self.affine = np.asarray(affine, dtype=float).reshape(2, 2)
        else:
            self.affine = default_affine(float(scale_arcsec) * D2R / 3600.0,
                                         float(rotation_deg), self.flip)
        self.rotation_deg = orientation_from_affine(self.affine)

    # -- transforms ---------------------------------------------------------
    def pixel_to_plane(self, x, y):
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        dx, dy = x - self.crpix[0], y - self.crpix[1]
        return (self.affine[0, 0] * dx + self.affine[0, 1] * dy,
                self.affine[1, 0] * dx + self.affine[1, 1] * dy)

    def plane_to_pixel(self, xi, eta):
        xi = np.asarray(xi, dtype=float)
        eta = np.asarray(eta, dtype=float)
        inv = np.linalg.inv(self.affine)
        dx = inv[0, 0] * xi + inv[0, 1] * eta
        dy = inv[1, 0] * xi + inv[1, 1] * eta
        return dx + self.crpix[0], dy + self.crpix[1]

    def pixel_to_sky(self, x, y):
        xi, eta = self.pixel_to_plane(x, y)
        return gnomonic_inverse(xi, eta, self.ra0, self.dec0)

    def sky_to_pixel(self, ra, dec):
        xi, eta = gnomonic_forward(ra, dec, self.ra0, self.dec0)
        return self.plane_to_pixel(xi, eta)

    # -- geometry -----------------------------------------------------------
    def footprint(self, border: float = 0.5) -> List[Tuple[float, float]]:
        xs = [-border, self.width - 1 + border, self.width - 1 + border, -border, -border]
        ys = [-border, -border, self.height - 1 + border, self.height - 1 + border, -border]
        ra, dec = self.pixel_to_sky(np.array(xs, dtype=float), np.array(ys, dtype=float))
        return list(zip(np.atleast_1d(ra).tolist(), np.atleast_1d(dec).tolist()))

    def max_radius_deg(self, border: float = 0.5) -> float:
        pts = self.footprint(border)
        return max(angsep(self.ra0, self.dec0, ra, dec) for ra, dec in pts) + 0.02

    def center_sky(self) -> Tuple[float, float]:
        """Sky coordinates of the image centre (the value users care about)."""
        ra, dec = self.pixel_to_sky(self.width / 2.0 - 0.5, self.height / 2.0 - 0.5)
        return float(np.atleast_1d(ra)[0]), float(np.atleast_1d(dec)[0])

    def corner_radius_deg(self) -> float:
        """Angular radius from the image centre to the corners."""
        cra, cdec = self.center_sky()
        pts = self.footprint()
        return max(angsep(cra, cdec, ra, dec) for ra, dec in pts)

    def pixel_scale_arcsec(self) -> float:
        a = self.affine
        sx = math.hypot(a[0, 0], a[1, 0])
        sy = math.hypot(a[0, 1], a[1, 1])
        return ((sx + sy) / 2.0) * R2D * 3600.0

    def fov_deg(self) -> Tuple[float, float]:
        """(width, height) field of view in degrees."""
        a = self.affine
        sx = math.hypot(a[0, 0], a[1, 0]) * self.width * R2D
        sy = math.hypot(a[0, 1], a[1, 1]) * self.height * R2D
        return sx, sy

    def inside(self, ra, dec, margin_px: float = 0.0):
        """Boolean mask of which sky positions fall on the image."""
        x, y = self.sky_to_pixel(ra, dec)
        x = np.atleast_1d(x)
        y = np.atleast_1d(y)
        return ((x >= -margin_px) & (x <= self.width - 1 + margin_px) &
                (y >= -margin_px) & (y <= self.height - 1 + margin_px))

    # -- (de)serialisation --------------------------------------------------
    def to_dict(self) -> Dict:
        cra, cdec = self.center_sky()
        fw, fh = self.fov_deg()
        return {
            "ra0": self.ra0, "dec0": self.dec0,
            "scale_arcsec": self.pixel_scale_arcsec(),
            "rotation_deg": self.rotation_deg,
            "width": self.width, "height": self.height, "flip": self.flip,
            "affine": self.affine.tolist(), "crpix": list(self.crpix),
            "center": {"ra": cra, "dec": cdec},
            "fov": [fw, fh],
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "SimpleWCS":
        return cls(ra0=d["ra0"], dec0=d["dec0"],
                   scale_arcsec=d.get("scale_arcsec", 1.0),
                   rotation_deg=d.get("rotation_deg", 0.0),
                   width=d.get("width", 1), height=d.get("height", 1),
                   flip=d.get("flip", False), affine=d.get("affine"),
                   crpix=tuple(d["crpix"]) if d.get("crpix") else None)


# ------------------------------------------------------------- formatting
def fmt_ra(ra_deg: float) -> str:
    h = (ra_deg % 360.0) / 15.0
    hh = int(h)
    mm = int((h - hh) * 60)
    ss = ((h - hh) * 60 - mm) * 60
    return f"{hh:02d}h{mm:02d}m{ss:04.1f}s"


def fmt_dec(dec_deg: float) -> str:
    sign = "-" if dec_deg < 0 else "+"
    d = abs(dec_deg)
    dd = int(d)
    mm = int((d - dd) * 60)
    ss = ((d - dd) * 60 - mm) * 60
    return f"{sign}{dd:02d}°{mm:02d}'{ss:04.1f}\""


def fmt_size(deg: float) -> str:
    if deg <= 0:
        return "-"
    if deg < 1 / 60.0:
        return f"{deg * 3600:.1f}\""
    if deg < 1.0:
        return f"{deg * 60:.1f}'"
    return f"{deg:.2f}°"


def fmt_dist(ly: float | None) -> str:
    if not ly or ly <= 0:
        return "-"
    if ly < 1e4:
        return f"{ly:,.0f} 光年"
    if ly < 1e8:
        return f"{ly / 1e4:,.1f} 万光年"
    return f"{ly / 1e8:,.2f} 亿光年"
