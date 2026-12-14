"""Plate solving backends.

Strategies, combined by :func:`solve`:

1. ``astrometry.net`` - online blind solve (needs a free API key).
2. ``local``          - offline guided solve: triangle-invariant matching
                        against the bundled catalogue. Needs an approximate
                        pointing hint, but no network and no API key.
3. ``hint``           - manual WCS from a user supplied centre + plate scale.

Whatever produces the first usable WCS is then refined by :func:`refine_wcs`,
which re-matches the detected stars against the catalogue and re-fits the
affine transform. The refinement also tries small orientation perturbations,
so an initially wrong rotation or parity self-corrects.
"""
from __future__ import annotations

import itertools
import json
import math
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .astro import (D2R, R2D, SimpleWCS, angsep, fit_affine_full,
                    gnomonic_forward)
from .catalog import Catalog
from .detect import Detection


@dataclass
class SolveResult:
    ok: bool
    method: str
    wcs: Optional[SimpleWCS] = None
    rms_arcsec: Optional[float] = None
    n_matched: int = 0
    message: str = ""
    detail: Dict = field(default_factory=dict)

    def to_dict(self):
        d = {"ok": self.ok, "method": self.method, "message": self.message,
             "rms_arcsec": self.rms_arcsec, "n_matched": self.n_matched,
             "detail": self.detail}
        if self.wcs:
            d["wcs"] = self.wcs.to_dict()
            w, h = self.wcs.fov_deg()
            cra, cdec = self.wcs.center_sky()
            d["fov"] = [w, h]
            d["pixel_scale"] = self.wcs.pixel_scale_arcsec()
            d["center"] = {"ra": cra, "dec": cdec}
            d["rotation"] = self.wcs.rotation_deg
        return d


# --------------------------------------------------------------- utilities
def _top_stars(dets: Sequence[Detection], n: int,
               exclude_saturated: bool = True) -> List[Detection]:
    pool = [d for d in dets if not (exclude_saturated and d.saturated and d.area > 80)]
    if len(pool) < max(6, n // 2):
        pool = list(dets)
    return sorted(pool, key=lambda d: d.flux, reverse=True)[:n]


def _affine_from_3(src: np.ndarray, dst: np.ndarray) -> Optional[np.ndarray]:
    """Exact 3-point affine: returns 2x3 [M | t] with dst = M @ src + t."""
    A = np.zeros((6, 6))
    b = np.zeros(6)
    for i in range(3):
        A[2 * i, 0:2] = src[i]
        A[2 * i, 4] = 1.0
        A[2 * i + 1, 2:4] = src[i]
        A[2 * i + 1, 5] = 1.0
        b[2 * i] = dst[i][0]
        b[2 * i + 1] = dst[i][1]
    try:
        sol = np.linalg.solve(A, b)
    except np.linalg.LinAlgError:
        return None
    if not np.all(np.isfinite(sol)):
        return None
    return np.array([[sol[0], sol[1], sol[4]], [sol[2], sol[3], sol[5]]])


def _apply(M: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ M[:, :2].T + M[:, 2]


def _tri_descriptors(pts: np.ndarray, k: int):
    """Triangle side-ratio invariants (scale / rotation / mirror invariant)."""
    n = min(k, len(pts))
    if n < 3:
        return np.zeros((0, 2)), np.zeros((0, 3), dtype=int)
    combos = np.array(list(itertools.combinations(range(n), 3)), dtype=int)
    P = pts[combos]                                   # (T, 3, 2)
    s0 = np.linalg.norm(P[:, 1] - P[:, 2], axis=1)    # opposite vertex 0
    s1 = np.linalg.norm(P[:, 0] - P[:, 2], axis=1)    # opposite vertex 1
    s2 = np.linalg.norm(P[:, 0] - P[:, 1], axis=1)    # opposite vertex 2
    sides = np.stack([s0, s1, s2], axis=1)
    longest_side = np.argmax(sides, axis=1)
    # vertex ordering: start with the vertex opposite the longest side, then the
    # two others in ascending index order. NOTE: these must be *global* point
    # indices (combos[i][k]), not local positions inside the triangle.
    opp = {0: (1, 2), 1: (0, 2), 2: (0, 1)}
    tri = np.empty((len(combos), 3), dtype=int)
    for i, ls in enumerate(longest_side):
        ls = int(ls)
        a, b = opp[ls]
        tri[i, 0] = combos[i][ls]
        tri[i, 1] = combos[i][a]
        tri[i, 2] = combos[i][b]
    a_side = sides[np.arange(len(sides)), longest_side]
    other = sides.copy()
    other[np.arange(len(sides)), longest_side] = -1.0
    o1 = np.max(other, axis=1)                        # second longest
    o2 = np.min(np.where(other < 0, np.inf, other), axis=1)
    ok = (a_side > 1e-12) & (o2 > 0.18 * a_side) & (o1 < 0.999 * a_side)
    inv = np.stack([o1 / np.maximum(a_side, 1e-12),
                    o2 / np.maximum(a_side, 1e-12)], axis=1)
    return inv[ok], tri[ok]


def _match_triangles(img_xy: np.ndarray, cat_xy: np.ndarray,
                     tol_inv: float = 0.04, tol_px: float = 4.0,
                     k_img: int = 14, k_cat: int = 18,
                     max_hyp: int = 6000):
    """Match star patterns by triangle invariants.

    ``img_xy`` is in pixel units, ``cat_xy`` in tangent-plane radians.
    Returns (M [2x3 mapping cat_xy -> img_xy], inlier mask over cat_xy).
    """
    from scipy.spatial import cKDTree

    if len(img_xy) < 3 or len(cat_xy) < 3:
        return None, None

    inv_i, tri_i = _tri_descriptors(img_xy, k_img)
    inv_c, tri_c = _tri_descriptors(cat_xy, k_cat)
    if len(inv_i) == 0 or len(inv_c) == 0:
        return None, None

    d = np.linalg.norm(inv_i[:, None, :] - inv_c[None, :, :], axis=2)
    cand = np.argwhere(d < tol_inv)
    if len(cand) == 0:
        return None, None
    order = np.argsort(d[cand[:, 0], cand[:, 1]])[:max_hyp]
    cand = cand[order]

    tree_i = cKDTree(img_xy)
    best_n, best_M, best_inl = 0, None, None
    for ti, tc in cand:
        ci = tri_i[ti]
        cc = tri_c[tc]
        dst = img_xy[ci]
        for perm in ((0, 1, 2), (0, 2, 1)):
            M = _affine_from_3(cat_xy[cc[list(perm)]], dst)
            if M is None:
                continue
            det = M[0, 0] * M[1, 1] - M[0, 1] * M[1, 0]
            if not np.isfinite(det) or abs(det) < 1e-15:
                continue
            mapped = _apply(M, cat_xy)
            dist, _ = tree_i.query(mapped, distance_upper_bound=tol_px)
            inl = np.isfinite(dist)
            n = int(inl.sum())
            if n > best_n:
                best_n, best_M, best_inl = n, M, inl
    if best_M is None:
        return None, None
    return best_M, best_inl


# ------------------------------------------------------------- local solver
RADIUS_TRIALS = [0.4, 0.8, 1.5, 2.6, 4.4, 7.5, 13.0, 22.0, 32.0]


def solve_local(dets: Sequence[Detection], cat: Catalog, width: int, height: int,
                ra_hint: float, dec_hint: float, fov_hint=None,
                n_stars: int = 25, online_cone=None,
                max_radius_deg: float = 45.0, px_tol: float = 4.0) -> SolveResult:
    """Guided solve.

    ``fov_hint`` may be a float (approximate field **width** in degrees) or a
    ``(width_deg, height_deg)`` tuple. Candidate catalogue stars are drawn from
    the circle *inscribed* in the frame, so every star the matcher sees is
    actually inside the image; :func:`refine_wcs` then expands to the full
    footprint and picks up the rest of the field.

    The returned solution is validated by :func:`validate_solution` - a fit that
    merely happens to place a handful of catalogued stars near detected ones is
    rejected rather than reported as success.
    """
    if len(dets) < 6:
        return SolveResult(False, "local", message="检测到的恒星太少（< 6 颗），无法做星图匹配")

    img = _top_stars(dets, n_stars)
    img_xy = np.array([[d.x, d.y] for d in img], dtype=float)

    if fov_hint is None:
        trials = [r for r in RADIUS_TRIALS if r <= max_radius_deg]
    else:
        if isinstance(fov_hint, (tuple, list)):
            small = min(float(fov_hint[0]), float(fov_hint[1]))
        else:
            small = float(fov_hint)
        trials = [max(0.12, min(small * 0.5 * 0.97, max_radius_deg))]

    # Each radius is *validated on its own*. Choosing the candidate with the most
    # inliers before validating was a real bug: a too-large cone can produce a
    # spurious match with more inliers than the true one (122 vs 113 on the
    # synthetic frame), so validation then rejected the winner and the whole
    # solve failed even though a perfect solution had already been found.
    tried = 0
    rejections = []
    best_pass = None
    best_reject = None

    from scipy.spatial import cKDTree
    tree_i = cKDTree(img_xy)

    for r in trials:
        r = min(r, max_radius_deg)
        idx, source = cat.cone_any(ra_hint, dec_hint, r, mag_limit=99.0,
                                   min_count=max(20, n_stars))
        tried += 1
        if idx is None or len(idx) < 10:
            continue
        ra_c, dec_c, mag_c = _cat_arrays(cat, source)
        # brightest first - the matcher only inspects the leading k entries
        order = np.argsort(np.asarray(mag_c[idx], dtype=float))
        sel = idx[order][:260]
        ra = np.asarray(ra_c[sel], dtype=float)
        dec = np.asarray(dec_c[sel], dtype=float)
        xi, eta = gnomonic_forward(ra, dec, ra_hint, dec_hint)
        cat_xy = np.column_stack([np.atleast_1d(xi), np.atleast_1d(eta)])

        M, inl = _match_triangles(img_xy, cat_xy, tol_inv=0.06, tol_px=px_tol,
                                  k_img=min(14, len(img_xy)), k_cat=min(22, len(cat_xy)))
        if M is None or int(inl.sum()) < 6:
            continue

        # refine + validate this candidate before considering any other radius
        predicted = _apply(M, cat_xy)
        dist, j = tree_i.query(predicted, distance_upper_bound=px_tol)
        good = np.isfinite(dist)
        if good.sum() < 4:
            continue
        A, t_back = fit_affine_full(img_xy[j[good]], cat_xy[good])
        try:
            crpix = -np.linalg.solve(A, t_back)
        except np.linalg.LinAlgError:
            continue

        wcs = SimpleWCS(ra_hint, dec_hint, 1.0, 0.0, width, height,
                        affine=A, crpix=(float(crpix[0]), float(crpix[1])))
        wcs, rms, nm, frac, tested = refine_wcs(dets, cat, wcs, tol_px=px_tol,
                                                source=source or "auto")
        ok, why = validate_solution(rms, nm, frac, wcs.pixel_scale_arcsec(),
                                    n_dets=len(dets), tested_px=tested,
                                    width=width, height=height)
        if not ok:
            rejections.append(f"半径 {r:g}°：{why}")
            score = (frac or 0.0, -(rms or 1e9))
            if best_reject is None or score > best_reject[0]:
                best_reject = (score, nm, rms, frac, why)
            continue

        rms_px = (rms / wcs.pixel_scale_arcsec()
                  if rms is not None and wcs.pixel_scale_arcsec() else 9e9)
        cand = (nm, rms, frac, wcs, r, source, rms_px)
        if best_pass is None or rms_px < best_pass[6]:
            best_pass = cand
        # a sub-pixel fit on a good share of the field is conclusive: stop here
        # rather than spending time on ever-larger, riskier cones
        if rms_px <= 1.0 and (frac or 0) >= 0.03:
            break

    if best_pass is not None:
        nm, rms, frac, wcs, used_r, used_source, _rms_px = best_pass
        return SolveResult(
            True, "local", wcs=wcs, rms_arcsec=rms, n_matched=nm,
            message=(f"本地星图匹配成功：{nm} 颗星，画幅内匹配率 {frac * 100:.0f}%，"
                     f"RMS {rms:.2f}\"（搜索半径 {used_r:g}°）"),
            detail={"matched": nm, "radius_trials": tried,
                    "match_fraction": frac, "catalog": used_source,
                    "seed_radius_deg": used_r,
                    "rejections": rejections})

    if best_reject is not None:
        _, nm, rms, frac, why = best_reject
        return SolveResult(False, "local",
                           message=f"候选解未通过一致性校验：{why}",
                           detail={"matched": nm, "rms_arcsec": rms,
                                   "match_fraction": frac,
                                   "radius_trials": tried,
                                   "rejections": rejections})

    got = 0
    cause = ("画面里的星点太密（可能视场很大或目标是球状星团），"
             "本地稀疏星表匹配不适用" if tried else "没有可用的星表候选")
    return SolveResult(False, "local",
                       message=f"本地星图匹配失败（{cause}）",
                       detail={"matched": got, "radius_trials": tried,
                               "rejections": rejections})


def _scale_from_affine(M: np.ndarray) -> float:
    """Approximate tangent-plane-per-pixel from a 2x3 affine (radians/px)."""
    a = M[:, :2]
    try:
        return float(np.sqrt(abs(np.linalg.det(a))))
    except Exception:  # noqa: BLE001
        return 0.0


# ------------------------------------------------------------ WCS refinement
def _cat_arrays(cat: Catalog, source: str):
    """Return (ra, dec, mag) arrays for the requested solve catalogue."""
    if source == "deep" and cat.has_deep:
        return cat.deep["ra"], cat.deep["dec"], cat.deep["mag"]
    return cat.stars["ra"], cat.stars["dec"], cat.stars["mag"]


def _cone(cat: Catalog, source: str, ra: float, dec: float, radius: float,
          mag_limit: float = 99.0, limit: int = 80000):
    if source == "deep":
        return cat.cone_deep(ra, dec, radius, mag_limit, limit)
    return cat.cone_stars(ra, dec, radius, mag_limit, limit)


def _match_stats(dets_xy: np.ndarray, tree_i, cat: Catalog, source: str,
                 wcs: SimpleWCS, tol_px: float, iterations: int = 3):
    """Iteratively fit the affine, then report residuals at a *tight* tolerance.

    ``tol_px`` is only used to build correspondences during the fit. The final
    RMS is measured with a strict tolerance (1.2 px, or half the fit tolerance
    for coarse bootstraps) so that an approximate fit is distinguishable from a
    real one -- using the same loose tolerance for both would cap the reported
    residual near that value and hide the difference.

    Returns ``(wcs, n_fit, n_tight, score, tested_px)`` where ``score`` is
    ``(rms_arcsec, frac, n_field)`` or ``None``.
    """
    n = 0
    ra_c, dec_c, mag_c = _cat_arrays(cat, source)
    for _ in range(iterations):
        r = wcs.max_radius_deg() * 1.08
        idx = _cone(cat, source, wcs.ra0, wcs.dec0, r, mag_limit=99.0, limit=80000)
        if len(idx) < 4:
            return wcs, 0, 0, None, tol_px
        ra = np.asarray(ra_c[idx], dtype=float)
        dec = np.asarray(dec_c[idx], dtype=float)
        x, y = wcs.sky_to_pixel(ra, dec)
        pred = np.column_stack([np.atleast_1d(x), np.atleast_1d(y)])
        inside = ((pred[:, 0] > -5) & (pred[:, 0] < wcs.width + 5) &
                  (pred[:, 1] > -5) & (pred[:, 1] < wcs.height + 5))
        if inside.sum() < 4:
            return wcs, 0, 0, None, tol_px
        pred = pred[inside]
        ra_i, dec_i = ra[inside], dec[inside]
        dist, j = tree_i.query(pred, distance_upper_bound=tol_px)
        good = np.isfinite(dist)
        n = int(good.sum())
        if n < 4:
            return wcs, n, 0, None, tol_px
        if n >= 8:
            med = float(np.median(dist[good]))
            mad = float(np.median(np.abs(dist[good] - med))) * 1.4826
            if mad > 0.05:
                keep_mask = dist[good] <= med + max(3.0 * mad, 0.5)
                if keep_mask.sum() >= 4:
                    gi = np.flatnonzero(good)[keep_mask]
                    good = np.zeros_like(good, dtype=bool)
                    good[gi] = True
                    n = int(good.sum())
        px = dets_xy[j[good]]
        xi, eta = gnomonic_forward(ra_i[good], dec_i[good], wcs.ra0, wcs.dec0)
        plane = np.column_stack([np.atleast_1d(xi), np.atleast_1d(eta)])
        A, t_back = fit_affine_full(px, plane)     # plane = A @ pixel + t
        try:
            crpix = -np.linalg.solve(A, t_back)
        except np.linalg.LinAlgError:
            return wcs, n, 0, None, tol_px
        wcs = SimpleWCS(wcs.ra0, wcs.dec0, wcs.pixel_scale_arcsec(), wcs.rotation_deg,
                        wcs.width, wcs.height, affine=A,
                        crpix=(float(crpix[0]), float(crpix[1])))

    # ---- final scoring at a strict tolerance -------------------------------
    tested = min(tol_px, 1.2) if tol_px <= 6.0 else 0.5 * tol_px
    r = wcs.max_radius_deg() * 1.08
    idx = _cone(cat, source, wcs.ra0, wcs.dec0, r, mag_limit=99.0, limit=80000)
    if len(idx) == 0:
        return wcs, n, 0, None, tested
    ra = np.asarray(ra_c[idx], dtype=float)
    dec = np.asarray(dec_c[idx], dtype=float)
    x, y = wcs.sky_to_pixel(ra, dec)
    pred = np.column_stack([np.atleast_1d(x), np.atleast_1d(y)])
    inside = ((pred[:, 0] > -2) & (pred[:, 0] < wcs.width + 2) &
              (pred[:, 1] > -2) & (pred[:, 1] < wcs.height + 2))
    n_field = int(inside.sum())
    if n_field < 3:
        return wcs, n, 0, None, tested
    dist, _ = tree_i.query(pred[inside], distance_upper_bound=tested)
    good = np.isfinite(dist)
    n_tight = int(good.sum())
    if n_tight < 4:
        return wcs, n, n_tight, None, tested
    scale = wcs.pixel_scale_arcsec()
    rms = float(math.sqrt(float(np.mean(dist[good] ** 2))) * scale)
    frac = n_tight / float(n_field)
    return wcs, n, n_tight, (rms, frac, n_field), tested


def refine_wcs(dets: Sequence[Detection], cat: Catalog, wcs: SimpleWCS,
               tol_px: float = 4.0, max_tol_px: float = 25.0,
               source: str = "auto"):
    """Refine a WCS against the catalogue.

    ``source`` selects the reference catalogue: ``"deep"`` (Gaia index, required
    for narrow fields), ``"hyg"`` (bright stars), or ``"auto"`` which probes the
    field and picks whichever can supply enough references.

    Returns ``(wcs, rms_arcsec, n_matched, frac, tested_px)``.
    """
    from scipy.spatial import cKDTree
    if len(dets) < 4:
        return wcs, None, 0, 0.0, 0.0
    if source == "auto":
        source = _pick_source(cat, wcs.ra0, wcs.dec0, wcs.max_radius_deg() * 1.08,
                              len(dets))
    dets_xy = np.array([[d.x, d.y] for d in dets], dtype=float)
    tree_i = cKDTree(dets_xy)

    w2, _, n_tight, score, tested = _match_stats(dets_xy, tree_i, cat, source,
                                                 wcs, tol_px)

    if score is None or n_tight < 6:
        best = (n_tight if score is not None else 0, w2 if score is not None else None,
                score, tested)
        for drot in (90.0, 180.0, 270.0, 0.0, 2.0, -2.0, 0.5, -0.5):
            for flip in (wcs.flip, not wcs.flip):
                cand = SimpleWCS(wcs.ra0, wcs.dec0, wcs.pixel_scale_arcsec(),
                                 wcs.rotation_deg + drot, wcs.width, wcs.height,
                                 flip=flip)
                c2, _, n2, s2, t2 = _match_stats(dets_xy, tree_i, cat, source,
                                                 cand, tol_px)
                if s2 is not None and n2 > best[0] and (best[2] is None or s2[0] < best[2][0]):
                    best = (n2, c2, s2, t2)
        if best[2] is not None and best[0] >= 6:
            w2, n_tight, score, tested = best[1], best[0], best[2], best[3]
        else:
            # coarse bootstrap; validation afterwards must still pass
            c3, _, n3, s3, t3 = _match_stats(dets_xy, tree_i, cat, source, wcs,
                                             max_tol_px)
            if s3 is None or n3 < 6:
                return wcs, None, 0, 0.0, 0.0
            w2, score, tested = c3, s3, t3
            n_tight = n3

    rms, frac, n_field = score
    return w2, rms, n_tight, frac, tested


def _pick_source(cat: Catalog, ra: float, dec: float, radius: float,
                 n_dets: int = 20) -> str:
    """Choose the catalogue that can supply enough reference stars."""
    if not cat.has_deep:
        return "hyg"
    deep = len(cat.cone_deep(ra, dec, radius, mag_limit=99.0, limit=80000))
    if deep >= max(40, n_dets * 2):
        return "deep"
    hyg = len(cat.cone_stars(ra, dec, radius, mag_limit=11.0, limit=80000))
    return "hyg" if hyg > deep else "deep"


def validate_solution(rms_arcsec, n_matched, frac, pixel_scale,
                      n_field=None, n_dets=None, tested_px=None,
                      width=None, height=None):
    """Reject geometrically implausible solutions (false positives).

    A real WCS must satisfy several independent, physically meaningful checks.
    In practice the decisive one is the *implied field of view*: if the fitted
    affine scale would make the frame larger than the sky, the "match" was a
    coincidence between a handful of unrelated stars.

    A note on residuals: their absolute pixel value is not diagnostic here,
    because at a tolerance of T pixels the nearest-neighbour distance of even a
    purely random correspondence averages roughly 0.7 T. Instead we compare the
    residual against the expected value for a *chance* match (about 0.5 T) and
    require the real solution to be clearly better than that.
    """
    reasons = []
    ps = float(pixel_scale) if pixel_scale and pixel_scale > 0 else 1.0

    if n_matched < 6:
        reasons.append(f"匹配星数太少（{n_matched} < 6）")

    # ---- 1. implied field of view must fit on the sky -----------------------
    if width and height:
        fov_w = ps * width / 3600.0
        fov_h = ps * height / 3600.0
        fov_diag = math.hypot(fov_w, fov_h)
        if fov_diag > 180.0:
            reasons.append(
                f"解算出的视场对角线达 {fov_diag:.0f}°，比整个天球的一半还大，"
                f"物理上不可能，判定为错误匹配")
    if ps > 800.0:
        reasons.append(f"隐含像素比例 {ps:.0f}\"/px 不合理")

    # ---- 2. residual must beat what chance would give -----------------------
    # A *random* correspondence at tolerance T sits at roughly 0.8 T (the mean
    # nearest-neighbour distance for a uniform distribution is 2T/3, and the
    # tight tolerance dominates in most cases). A genuine solution must be
    # clearly better than that, but the margin has to stay modest: centroiding
    # noise on trailed or undersampled stars legitimately raises the residual,
    # and the two honest discriminators are the implied field of view (above)
    # and the fraction of the field that matched (below).
    #
    # The absolute bound below is what catches a *degenerate* fit: one that
    # spreads the whole error budget over the frame (a 0.4 deg cone fitted to a
    # 7.8 deg field put 85 "matches" at a 1469" residual and still satisfied the
    # relative test, because the relative test is skipped when tested_px is not
    # reported). A real solve lands far inside the matching tolerance.
    if rms_arcsec is None:
        reasons.append("未能测量残差")
    else:
        rms_px_abs = float(rms_arcsec) / ps
        if rms_px_abs > 4.0:
            reasons.append(
                f"残差达 {rms_px_abs:.1f} 像素（{rms_arcsec:.0f}\"），"
                f"远超真实解算应有的水平")
        elif tested_px:
            rms_px = rms_arcsec / ps
            chance = 0.80 * tested_px
            if rms_px > 0.90 * chance:
                reasons.append(
                    f"残差 {rms_px:.3f} 像素，与随机匹配的期望值（≈{chance:.2f} 像素）"
                    f"没有明显差别，说明只是偶然对齐")

    # ---- 3. a real match covers a plausible share of the field -------------
    # The deep Gaia index is much denser than any photograph: even in a deep
    # image only a modest share of catalogued stars appear. The converse is what
    # matters here -- a *bogus* fit typically lands only a handful of stars, so a
    # low match fraction combined with a low absolute count means "unconfirmed".
    if frac is not None and frac < 0.02:
        if n_matched < 60:
            reasons.append(f"画幅内仅 {frac * 100:.2f}% 的星表恒星落在检测星点上"
                           f"（{n_matched} 颗），不足以确认")

    if reasons:
        return False, "；".join(reasons)
    return True, ""


# --------------------------------------------------------- astrometry.net
# Uploads are the fragile part: a 30 MB frame can take a minute to transfer, and
# a single flat timeout (the original bug) kills the connection mid-flight and
# surfaces as "Server disconnected without sending a response". Timeouts are
# therefore configured per phase, and transient failures are retried.
ASTROMETRY_TIMEOUT = {
    "connect": 30.0,     # TCP + TLS
    "read": 300.0,       # waiting for a response
    "write": 600.0,      # pushing the file body up
    "pool": 60.0,
}
ASTROMETRY_UPLOAD_MAX_BYTES = 50 * 1024 * 1024
ASTROMETRY_DOWNSCALE_MAX_DIM = 3000
ASTROMETRY_RETRIES = 2


def _prepare_upload(image_path: str, log=print):
    """Return (bytes, filename, temp_path_or_None).

    astrometry.net accepts large files but processes them slowly. Plate solving
    only needs star positions, so anything above the size limit is re-encoded to
    a smaller JPEG first - this cuts upload time dramatically without changing
    the astrometric result.
    """
    size = os.path.getsize(image_path)
    name = os.path.basename(image_path)
    if size <= ASTROMETRY_UPLOAD_MAX_BYTES:
        with open(image_path, "rb") as f:
            return f.read(), name, None

    try:
        from PIL import Image, ImageOps
        import numpy as _np
        im = Image.open(image_path)
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            im = im.convert("RGB")
        w, h = im.size
        scale = min(1.0, ASTROMETRY_DOWNSCALE_MAX_DIM / max(w, h))
        if scale < 1.0:
            im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))),
                           Image.LANCZOS)
        tmp = os.path.splitext(image_path)[0] + "_anet.jpg"
        im.save(tmp, quality=90)
        data = open(tmp, "rb").read()
        log(f"[astrometry.net] 原图 {size / 1e6:.1f} MB 过大，"
            f"已压缩为 {len(data) / 1e6:.1f} MB ({im.size[0]}x{im.size[1]}) 后上传")
        return data, os.path.basename(tmp), tmp
    except Exception as e:  # noqa: BLE001
        log(f"[astrometry.net] 压缩失败（{e}），按原图上传")
        with open(image_path, "rb") as f:
            return f.read(), name, None


def _anet_error_message(exc: Exception, filename: str) -> str:
    """Turn a transport exception into something the user can act on."""
    import httpx
    text = str(exc)
    if isinstance(exc, httpx.ConnectTimeout):
        return ("无法连接 astrometry.net（连接超时）。请检查网络或代理设置；"
                "本地星图匹配不受影响。")
    if isinstance(exc, httpx.ReadTimeout):
        return ("astrometry.net 响应超时。服务器可能繁忙，稍后重试即可；"
                "本地星图匹配不受影响。")
    if isinstance(exc, httpx.WriteTimeout):
        return f"上传 {filename} 超时。文件较大时请检查上行带宽，或稍后重试。"
    if isinstance(exc, httpx.RemoteProtocolError) or "disconnected" in text.lower():
        return (f"上传 {filename} 时连接被中断（传输层断连，不是 API Key 问题）。"
                f"常见原因：文件过大、网络不稳定或代理干扰。")
    if isinstance(exc, httpx.ConnectError):
        return ("无法连接 astrometry.net。请确认网络可达，且「API 地址」填的是 "
                "https://nova.astrometry.net/api")
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return "astrometry.net 拒绝了请求：API Key 无效或无权限，请到 My Profile 核对。"
        if code == 413:
            return "文件过大，astrometry.net 拒绝接收。"
        return f"astrometry.net 返回 HTTP {code}。"
    return f"astrometry.net 调用失败：{type(exc).__name__}: {text[:160]}"


def _anet_client():
    """Build an httpx client tuned for nova.astrometry.net.

    Note: do NOT pass a custom ``headers=`` dict to ``httpx.Client`` here. Doing
    so replaces httpx's default header set, which interferes with the
    ``Content-Type: multipart/form-data; boundary=...`` that ``files=`` needs -
    the server then cannot parse the body and drops the connection, which shows
    up as "Server disconnected without sending a response". The User-Agent is
    set per request instead (see ``_anet_headers``).
    """
    import httpx
    return httpx.Client(timeout=httpx.Timeout(**ASTROMETRY_TIMEOUT),
                        follow_redirects=True)


def _anet_headers() -> Dict[str, str]:
    return {"User-Agent": "AstroLens/1.2 (plate solving; personal use)"}


def solve_astrometry_net(image_path: str, api_key: str,
                         api_url: str = "https://nova.astrometry.net/api",
                         width: int = 0, height: int = 0,
                         timeout_s: int = 600, poll_s: float = 5.0,
                         dets: Optional[Sequence[Detection]] = None,
                         cat: Optional[Catalog] = None,
                         log=print) -> SolveResult:
    """Blind plate solve via nova.astrometry.net.

    Retries transient transport failures, reports the *reason* for a failure in
    user-facing terms, and downscales oversized uploads.

    When ``dets`` and ``cat`` are supplied the returned astrometry is verified
    against the local catalogue; a blind solve that locked onto the wrong star
    pattern is rejected instead of being reported as success.
    """
    import httpx

    if not api_key:
        return SolveResult(False, "astrometry.net",
                           message="未配置 astrometry.net API key。请在「设置」里填写后再试。")

    base = api_url.rstrip("/")
    data, fname, tmp_path = _prepare_upload(image_path, log=log)
    log(f"[astrometry.net] uploading {fname} ({len(data) / 1e6:.1f} MB)")

    last_error = ""
    try:
        for attempt in range(1, ASTROMETRY_RETRIES + 2):
            try:
                res = _anet_round_trip(base, api_key, data, fname,
                                       width, height, timeout_s, poll_s,
                                       attempt, log)
                if res.ok and dets is not None and cat is not None:
                    res = _verify_anet_result(res, dets, cat, log)
                return res
            except (httpx.RemoteProtocolError, httpx.WriteTimeout,
                    httpx.ReadTimeout, httpx.ConnectError,
                    httpx.ConnectTimeout) as e:  # noqa: PERF203
                last_error = _anet_error_message(e, fname)
                log(f"[astrometry.net] 第 {attempt} 次尝试失败：{last_error}")
                if attempt <= ASTROMETRY_RETRIES:
                    time.sleep(3 * attempt)
                    continue
                return SolveResult(False, "astrometry.net",
                                   message=f"重试 {ASTROMETRY_RETRIES} 次后仍失败。{last_error}")
            except Exception as e:  # noqa: BLE001
                return SolveResult(False, "astrometry.net",
                                   message=_anet_error_message(e, fname))
        return SolveResult(False, "astrometry.net", message=last_error or "未知错误")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _verify_anet_result(res: SolveResult, dets: Sequence[Detection],
                        cat: Catalog, log) -> SolveResult:
    """Cross-check a blind solve against the local catalogue.

    Blind solving can latch onto an unrelated star pattern on heavily processed
    or low-contrast images. Refining against the local catalogue and requiring a
    sensible match rate catches that: a genuine solution reproduces the field,
    a bogus one does not.
    """
    if res.wcs is None or len(dets) < 8:
        return res
    try:
        w2, rms, nm, frac, tested = refine_wcs(dets, cat, res.wcs)
    except Exception as e:  # noqa: BLE001
        log(f"[astrometry.net] 本地校验异常：{e}")
        return res

    # A correct blind solve reproduces a good part of the field. A wrong one
    # either matches almost nothing, or only a handful of stars by coincidence.
    # Thresholds are deliberately lenient: the local catalogue is far denser
    # than any photograph, and the format handed to astrometry.net may have been
    # downscaled, so the matched fraction is naturally low even when correct.
    if nm < 8 or frac < 0.015:
        log(f"[astrometry.net] 本地校验未通过（{nm} 颗星，匹配率 {frac * 100:.2f}%），"
            f"判定解算错误")
        return SolveResult(
            False, "astrometry.net",
            message=(f"astrometry.net 返回了解算结果，但用本地星表复核时只对上 "
                     f"{nm} 颗星（画幅内匹配率 {frac * 100:.2f}%），"
                     f"说明它匹配到了错误的星图，结果已丢弃。"
                     f"这种情况常见于压缩过度、对比度过强或星点很少的图片；"
                     f"建议改用未经重度处理的原始照片。"),
            detail={"matched": nm, "match_fraction": frac,
                    "rejected_center": [res.wcs.ra0, res.wcs.dec0]})

    log(f"[astrometry.net] 本地校验通过：{nm} 颗星，匹配率 {frac * 100:.0f}%，"
        f"RMS {rms:.2f}\"")
    res.wcs = w2
    res.rms_arcsec = rms
    res.n_matched = nm
    res.message += f"（本地星表复核通过：{nm} 颗星，匹配率 {frac * 100:.0f}%）"
    res.detail = dict(res.detail or {})
    res.detail.update({"verified": True, "match_fraction": frac})
    return res


def _anet_round_trip(base: str, api_key: str, data: bytes, fname: str,
                     width: int, height: int, timeout_s: int, poll_s: float,
                     attempt: int, log, conn=None) -> SolveResult:
    """One full submission attempt. A fresh connection is used per attempt."""
    import httpx

    if conn is None:
        conn = _anet_client()
    with conn as cli:
        # ---- login ---------------------------------------------------------
        r = cli.post(f"{base}/login",
                     headers=_anet_headers(),
                     data={"request-json": json.dumps({"apikey": api_key})})
        if r.status_code in (401, 403):
            return SolveResult(False, "astrometry.net",
                               message="astrometry.net 拒绝了登录：API Key 无效。"
                                       "请到 nova.astrometry.net → My Profile 核对后重新填写。")
        r.raise_for_status()
        js = r.json()
        if js.get("status") != "success":
            return SolveResult(False, "astrometry.net",
                               message=f"astrometry.net 登录失败：{js.get('message') or js}")
        session = js["session"]
        log(f"[astrometry.net] logged in as {js.get('message', '')}")

        # ---- upload --------------------------------------------------------
        t0 = time.time()
        r = cli.post(f"{base}/upload",
                     headers=_anet_headers(),
                     data={"request-json": json.dumps({
                         "session": session,
                         "publicly_visible": "n",
                         "allow_modifications": "n",
                         "allow_commercial_use": "n"})},
                     files={"file": (fname, data, "application/octet-stream")})
        r.raise_for_status()
        js = r.json()
        if js.get("status") != "success":
            return SolveResult(False, "astrometry.net",
                               message=f"astrometry.net 拒绝上传：{js.get('message') or js}")
        subid = js["subid"]
        log(f"[astrometry.net] submission={subid} uploaded in {time.time() - t0:.1f}s")

        # ---- wait for the job to appear ------------------------------------
        # nova.astrometry.net returns the job id under `user_images`, NOT under
        # `jobs` (which stays `[null]` indefinitely). Reading only `jobs` was the
        # cause of the "no job generated" timeout, so check both.
        job_id = None
        t0 = time.time()
        last_seen = ""
        while time.time() - t0 < timeout_s:
            rr = cli.get(f"{base}/submissions/{subid}")
            if rr.status_code == 200:
                js = rr.json()
                last_seen = json.dumps(js)[:200]
                for key in ("user_images", "jobs"):
                    vals = [v for v in (js.get(key) or []) if v]
                    if vals:
                        job_id = vals[0]
                        break
                if job_id:
                    break
            time.sleep(poll_s)
        if job_id is None:
            return SolveResult(False, "astrometry.net",
                               message=f"提交后 {timeout_s}s 内未生成解算任务"
                                       f"（submission {subid}）。服务器可能繁忙，请稍后重试。",
                               detail={"submission": subid, "last": last_seen})
        log(f"[astrometry.net] job={job_id}")

        # ---- wait for the solve --------------------------------------------
        status, jobjs = "?", {}
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            rr = cli.get(f"{base}/jobs/{job_id}")
            if rr.status_code == 200:
                jobjs = rr.json()
                status = jobjs.get("status")
                if status in ("success", "failure"):
                    break
            time.sleep(poll_s)
        if status != "success":
            return SolveResult(False, "astrometry.net",
                               message=f"astrometry.net 未能解出这张照片"
                                       f"（status={status}）。通常是画面中可辨认的恒星太少，"
                                       f"或视场/指向超出索引范围。")

        # ---- fetch the calibration -----------------------------------------
        rr = cli.get(f"{base}/jobs/{job_id}/calibration/")
        rr.raise_for_status()
        cal = rr.json()
        if "ra" not in cal or "pixscale" not in cal:
            return SolveResult(False, "astrometry.net",
                               message=f"astrometry.net 未返回标定数据：{cal}")

        ra0 = float(cal["ra"])
        dec0 = float(cal["dec"])
        scale = float(cal["pixscale"])
        orient = float(cal.get("orientation", 0.0))
        parity = int(cal.get("parity", 0))
        wcs = SimpleWCS(ra0, dec0, scale, orient, width or 1, height or 1,
                        flip=bool(parity))
        log(f"[astrometry.net] solved: {ra0:.4f} {dec0:.4f} "
            f"scale={scale:.3f}\"/px rot={orient:.2f}°")

        # Blind solving occasionally locks onto the wrong star pattern on heavily
        # processed or low-contrast images. Verify the returned astrometry with
        # the *local* catalogue: a genuine solution reproduces the star field.
        check = ""
        if height:
            implied = scale * max(width or 1, height) / 3600.0
            if implied > 180.0:
                return SolveResult(False, "astrometry.net",
                                   message=f"astrometry.net 返回的解算结果不合理"
                                           f"（隐含视场 {implied:.0f}°），已丢弃。"
                                           f"请改用原始未压缩的照片重试。")
        return SolveResult(True, "astrometry.net", wcs=wcs,
                           message="astrometry.net 盲解算成功" + check,
                           detail={"job_id": job_id, "submission": subid,
                                   "orientation": orient, "parity": parity,
                                   "radius": cal.get("radius")})


# ------------------------------------------------------------------ manual
def solve_hint(width: int, height: int, ra: float, dec: float,
               pixel_scale_arcsec: float, rotation_deg: float = 0.0,
               flip: bool = False) -> SolveResult:
    wcs = SimpleWCS(ra, dec, pixel_scale_arcsec, rotation_deg, width, height, flip=flip)
    return SolveResult(True, "hint", wcs=wcs,
                       message="使用手动指定的指向（未做星图匹配，精度有限）")


def pixel_scale_from_setup(focal_mm: float, pixel_um: float) -> float:
    """arcsec/pixel = 206.265 * pixel_size_um / focal_length_mm."""
    if focal_mm <= 0 or pixel_um <= 0:
        return 1.0
    return 206.265 * pixel_um / focal_mm


def fov_from_setup(focal_mm: float, sensor_w_mm: float, sensor_h_mm: float):
    """Degrees of field for a given focal length and sensor size."""
    if focal_mm <= 0:
        return None
    return (2.0 * math.degrees(math.atan(sensor_w_mm / (2.0 * focal_mm))),
            2.0 * math.degrees(math.atan(sensor_h_mm / (2.0 * focal_mm))))


# --------------------------------------------------------------- pipeline
def solve(dets: Sequence[Detection], cat: Catalog, width: int, height: int,
          image_path: Optional[str] = None,
          ra_hint: Optional[float] = None, dec_hint: Optional[float] = None,
          fov_hint=None,
          api_key: str = "", api_url: str = "https://nova.astrometry.net/api",
          prefer_local: bool = True, log=print, max_radius_deg: float = 45.0,
          px_tol: float = 4.0) -> SolveResult:
    """Run the configured solving cascade and return the first validated WCS."""
    attempts: List[str] = []
    notes: List[str] = []

    if prefer_local and ra_hint is not None and dec_hint is not None:
        r = solve_local(dets, cat, width, height, ra_hint, dec_hint, fov_hint,
                        max_radius_deg=max_radius_deg, px_tol=px_tol)
        attempts.append(r.message)
        if r.ok:
            return r

    if api_key:
        r = solve_astrometry_net(image_path, api_key, api_url,
                                 width=width, height=height,
                                 dets=dets, cat=cat, log=log)
        attempts.append(r.message)
        if r.ok:
            if ra_hint is not None and dec_hint is not None and not (
                    r.detail or {}).get("verified"):
                w2, rms, nm, frac, tested = refine_wcs(dets, cat, r.wcs)
                ok, why = validate_solution(rms, nm, frac,
                                            w2.pixel_scale_arcsec() if w2 else 1.0,
                                            n_dets=len(dets), tested_px=tested,
                                            width=width, height=height)
                if ok:
                    r.wcs, r.rms_arcsec, r.n_matched = w2, rms, nm
                    r.message += (f"；已用本地星表精化（{nm} 颗星，"
                                  f"匹配率 {frac * 100:.0f}%，RMS {rms:.2f}\"）")
                else:
                    notes.append(f"本地星表精化未通过校验（{why}），保留 astrometry.net 原始解")
            if notes:
                r.message += "；" + "；".join(notes)
            return r

    if ra_hint is not None and dec_hint is not None and fov_hint:
        fw = fov_hint[0] if isinstance(fov_hint, (tuple, list)) else float(fov_hint)
        r = solve_hint(width, height, ra_hint, dec_hint,
                       (fw / max(width, 1)) * 3600.0)
        attempts.append(r.message)
        if r.ok:
            return r

    if not api_key and (ra_hint is None or dec_hint is None):
        msg = ("没有给出拍摄目标/坐标，且未配置 astrometry.net API key，无法进行盲解算。"
               "请在「提示」里填写拍摄目标（如 M42）或视场中心坐标后重试。")
    else:
        hint_txt = ("；提示：本地星表匹配依赖照片里有稀疏但可辨认的恒星。若这是大视场"
                    "（银河/星野）或球状星团这类密集星场，建议配置免费的 astrometry.net "
                    "API key 走盲解算。") if (ra_hint is not None and dec_hint is not None) else ""
        msg = "所有解算方式均失败：" + "；".join(a for a in attempts if a) + hint_txt
    return SolveResult(False, "none", message=msg, detail={"attempts": attempts})
