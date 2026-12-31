"""Curved surface-conforming geodesic equidistant brachytherapy tubing planner.

Computes exact iso-depth surfaces S_d from the skin signed distance field,
traces a central spine C_0 oriented by the user angle, solves exact mesh
geodesic distances from C_0 via Dijkstra, extracts equidistant iso-contours,
fits smooth cubic B-splines re-projected to exact standoff depth, and computes
bend-radius and skin/OAR distance QA metrics.
"""

from __future__ import annotations

import copy
import uuid
from collections import defaultdict
from typing import Any, Iterable, Mapping, Optional

import numpy as np
import trimesh
from scipy.interpolate import RegularGridInterpolator, splev, splprep
from scipy.ndimage import binary_dilation, distance_transform_edt, gaussian_filter
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree
from skimage.measure import marching_cubes


def _cfg_get(config: Any, key: str, default: Any) -> Any:
    """Read a config value from either a dict or a Pydantic/object instance."""
    if config is None:
        return default
    if isinstance(config, Mapping):
        return config.get(key, default)
    return getattr(config, key, default)


def _combine_oar_masks(
    oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]],
    shape: tuple[int, int, int],
) -> Optional[np.ndarray]:
    if oar_masks_zyx is None:
        return None
    arrays = (
        list(oar_masks_zyx.values())
        if isinstance(oar_masks_zyx, Mapping)
        else list(oar_masks_zyx)
    )
    if not arrays:
        return None
    union = np.zeros(shape, dtype=bool)
    for arr in arrays:
        if arr is not None:
            union |= np.asarray(arr, dtype=bool)
    return union if np.any(union) else None


class _FieldContext:
    """Fast trilinear interpolators for skin SDF, its smooth gradient, and optional OAR EDT."""

    def __init__(
        self,
        skin_sdf_zyx: np.ndarray,
        origin_xyz: np.ndarray,
        spacing_xyz: np.ndarray,
        oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]] = None,
    ) -> None:
        self.sdf = np.asarray(skin_sdf_zyx, dtype=np.float32)
        self.smooth_sdf = gaussian_filter(self.sdf, sigma=1.2).astype(np.float32)
        self.origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
        self.spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)
        nz, ny, nx = self.sdf.shape

        z_axis = self.origin[2] + np.arange(nz, dtype=np.float64) * self.spacing[2]
        y_axis = self.origin[1] + np.arange(ny, dtype=np.float64) * self.spacing[1]
        x_axis = self.origin[0] + np.arange(nx, dtype=np.float64) * self.spacing[0]
        self._axes = (z_axis, y_axis, x_axis)

        self._sdf_interp = RegularGridInterpolator(
            self._axes,
            self.sdf,
            method="linear",
            bounds_error=False,
            fill_value=None,
        )
        self._smooth_sdf_interp = RegularGridInterpolator(
            self._axes,
            self.smooth_sdf,
            method="linear",
            bounds_error=False,
            fill_value=None,
        )

        gz, gy, gx = np.gradient(
            self.smooth_sdf,
            float(self.spacing[2]),
            float(self.spacing[1]),
            float(self.spacing[0]),
        )
        self._gx_interp = RegularGridInterpolator(
            self._axes, gx, method="linear", bounds_error=False, fill_value=0.0
        )
        self._gy_interp = RegularGridInterpolator(
            self._axes, gy, method="linear", bounds_error=False, fill_value=0.0
        )
        self._gz_interp = RegularGridInterpolator(
            self._axes, gz, method="linear", bounds_error=False, fill_value=0.0
        )

        self._oar_interp: Optional[RegularGridInterpolator] = None
        oar_union = _combine_oar_masks(oar_masks_zyx, self.sdf.shape)
        if oar_union is not None:
            sampling_zyx = (
                float(self.spacing[2]),
                float(self.spacing[1]),
                float(self.spacing[0]),
            )
            oar_dist = distance_transform_edt(~oar_union, sampling=sampling_zyx).astype(
                np.float32
            )
            self._oar_interp = RegularGridInterpolator(
                self._axes,
                oar_dist,
                method="linear",
                bounds_error=False,
                fill_value=None,
            )

    def eval_sdf(self, pts_xyz: np.ndarray) -> np.ndarray:
        pts = np.asarray(pts_xyz, dtype=np.float64).reshape(-1, 3)
        zyx = pts[:, [2, 1, 0]]
        return np.asarray(self._sdf_interp(zyx), dtype=np.float64)

    def eval_grad_xyz(self, pts_xyz: np.ndarray) -> np.ndarray:
        pts = np.asarray(pts_xyz, dtype=np.float64).reshape(-1, 3)
        zyx = pts[:, [2, 1, 0]]
        gx = self._gx_interp(zyx)
        gy = self._gy_interp(zyx)
        gz = self._gz_interp(zyx)
        return np.column_stack([gx, gy, gz]).astype(np.float64)

    def eval_oar_dist(self, pts_xyz: np.ndarray) -> Optional[np.ndarray]:
        if self._oar_interp is None:
            return None
        pts = np.asarray(pts_xyz, dtype=np.float64).reshape(-1, 3)
        zyx = pts[:, [2, 1, 0]]
        return np.asarray(self._oar_interp(zyx), dtype=np.float64)

    def eval_smooth_sdf(self, pts_xyz: np.ndarray) -> np.ndarray:
        pts = np.asarray(pts_xyz, dtype=np.float64).reshape(-1, 3)
        zyx = pts[:, [2, 1, 0]]
        return np.asarray(self._smooth_sdf_interp(zyx), dtype=np.float64)

    def project_to_depth(
        self,
        pts_xyz: np.ndarray,
        target_depth_mm: float,
        n_iters: int = 3,
        max_step_mm: float = 4.0,
    ) -> np.ndarray:
        """Newton-project 3D LPS points onto the smooth iso-surface skin_sdf == target_depth_mm."""
        pts = np.asarray(pts_xyz, dtype=np.float64).reshape(-1, 3).copy()
        for _ in range(n_iters):
            d = self.eval_smooth_sdf(pts)
            err = d - float(target_depth_mm)
            grad = self.eval_grad_xyz(pts)
            gnorm2 = np.sum(grad * grad, axis=1)
            valid = gnorm2 > 1e-6
            if not np.any(valid):
                break
            step_scale = np.zeros_like(err)
            step_scale[valid] = err[valid] / gnorm2[valid]
            delta = grad * step_scale[:, None]
            # Clamp per-iteration displacement to keep projection stable near corners
            dnorm = np.linalg.norm(delta, axis=1)
            too_big = dnorm > max_step_mm
            if np.any(too_big):
                delta[too_big] *= (max_step_mm / dnorm[too_big])[:, None]
            pts -= delta
        return pts


def _polyline_arc_lengths(pts: np.ndarray) -> np.ndarray:
    """Return cumulative arc length array of length N starting at 0.0."""
    if len(pts) <= 1:
        return np.zeros(len(pts), dtype=np.float64)
    diffs = np.diff(pts, axis=0)
    seg_lens = np.linalg.norm(diffs, axis=1)
    return np.concatenate([[0.0], np.cumsum(seg_lens)])


def _dedup_polyline(pts: np.ndarray, min_dist: float = 1e-3) -> np.ndarray:
    if len(pts) <= 1:
        return pts
    kept = [pts[0]]
    for p in pts[1:]:
        if np.linalg.norm(p - kept[-1]) >= min_dist:
            kept.append(p)
    return np.asarray(kept, dtype=np.float64)


def _resample_polyline_linear(pts: np.ndarray, step_mm: float) -> np.ndarray:
    pts = _dedup_polyline(pts, min_dist=1e-4)
    if len(pts) <= 1:
        return pts
    cum = _polyline_arc_lengths(pts)
    total = float(cum[-1])
    if total < 1e-4:
        return pts
    n_samples = max(4, int(round(total / step_mm)) + 1)
    s_new = np.linspace(0.0, total, n_samples)
    out = np.column_stack(
        [np.interp(s_new, cum, pts[:, d]) for d in range(3)]
    )
    return out


def _fit_smooth_spline(
    pts: np.ndarray,
    sample_step_mm: float = 1.5,
    smoothing_per_pt: float = 0.2,
    interpolate_exact: bool = False,
) -> np.ndarray:
    """Fit a cubic B-spline to 3D points and sample evenly by arc length."""
    pts = _dedup_polyline(pts, min_dist=1e-3)
    if len(pts) < 2:
        return pts
    cum = _polyline_arc_lengths(pts)
    total = float(cum[-1])
    if total < 1e-3:
        return pts
    n_out = max(10, int(round(total / sample_step_mm)) + 1)

    if len(pts) == 2:
        t = np.linspace(0.0, 1.0, n_out)
        return pts[0][None, :] * (1.0 - t)[:, None] + pts[1][None, :] * t[:, None]

    k = min(3, len(pts) - 1)
    u = cum / total
    s_val = 0.0 if interpolate_exact else float(smoothing_per_pt * len(pts))
    try:
        tck, _ = splprep([pts[:, 0], pts[:, 1], pts[:, 2]], u=u, k=k, s=s_val)
        u_eval = np.linspace(0.0, 1.0, n_out)
        sampled = np.column_stack(splev(u_eval, tck)).astype(np.float64)
        return sampled
    except Exception:
        return _resample_polyline_linear(pts, sample_step_mm)


def _extract_control_points(pts: np.ndarray) -> np.ndarray:
    """Select 5-7 evenly spaced control points along arc length including endpoints."""
    cum = _polyline_arc_lengths(pts)
    total = float(cum[-1]) if len(cum) > 0 else 0.0
    if total < 50.0:
        n_ctrl = 5
    elif total < 85.0:
        n_ctrl = 6
    else:
        n_ctrl = 7
    n_ctrl = min(n_ctrl, max(2, len(pts)))
    s_ctrl = np.linspace(0.0, total, n_ctrl)
    ctrl = np.column_stack([np.interp(s_ctrl, cum, pts[:, d]) for d in range(3)])
    ctrl[0] = pts[0]
    ctrl[-1] = pts[-1]
    return ctrl


def _compute_extended_points(pts: np.ndarray, extension_mm: float) -> np.ndarray:
    """Extend a polyline tangentially past both endpoints by extension_mm."""
    if len(pts) < 2 or extension_mm <= 0.0:
        return pts.copy()

    # Use first/last 2 segments (when available) for robust tangent estimation
    k_tan = min(2, len(pts) - 1)
    t_start = pts[k_tan] - pts[0]
    n_start = float(np.linalg.norm(t_start))
    t_start = t_start / n_start if n_start > 1e-8 else np.array([1.0, 0.0, 0.0])

    t_end = pts[-1] - pts[-1 - k_tan]
    n_end = float(np.linalg.norm(t_end))
    t_end = t_end / n_end if n_end > 1e-8 else np.array([1.0, 0.0, 0.0])

    n_ext = max(3, int(round(extension_mm / 3.0)))
    dists = np.linspace(extension_mm, extension_mm / n_ext, n_ext)
    pre = pts[0][None, :] - dists[:, None] * t_start[None, :]

    dists_post = np.linspace(extension_mm / n_ext, extension_mm, n_ext)
    post = pts[-1][None, :] + dists_post[:, None] * t_end[None, :]

    return np.vstack([pre, pts, post])


def _compute_curvature_metrics(
    pts: np.ndarray,
    min_bend_radius_threshold: float,
) -> tuple[float, bool, list[int]]:
    """Compute discrete Menger curvature radii along a sampled 3D curve."""
    n = len(pts)
    if n < 3:
        return 999.0, False, []

    radii = np.full(n, 999.0, dtype=np.float64)
    # Use a ~4.5 mm half-chord span (3 samples at ~1.5 mm) so curvature reflects
    # true anatomical catheter bend radius rather than sub-millimeter voxel jitter.
    stride = 3 if n >= 9 else (2 if n >= 7 else 1)

    for i in range(stride, n - stride):
        a_pt, b_pt, c_pt = pts[i - stride], pts[i], pts[i + stride]
        ab = b_pt - a_pt
        bc = c_pt - b_pt
        ac = c_pt - a_pt
        la = float(np.linalg.norm(ab))
        lb = float(np.linalg.norm(bc))
        lc = float(np.linalg.norm(ac))
        denom = la * lb * lc
        if denom < 1e-9:
            continue
        area2 = float(np.linalg.norm(np.cross(ab, ac)))
        kappa = (2.0 * area2) / denom
        if kappa > 1e-4:
            radii[i] = min(999.0, 1.0 / kappa)

    min_r = float(np.min(radii))
    high_idx = [int(i) for i in range(n) if radii[i] < float(min_bend_radius_threshold)]
    return round(min_r, 2), bool(min_r < float(min_bend_radius_threshold)), high_idx


def _build_track_dict(
    *,
    track_id: str,
    channel_number: int,
    points: np.ndarray,
    control_points: np.ndarray,
    ctx: _FieldContext,
    min_bend_radius_threshold: float,
    extension_mm: float,
    locked: bool = False,
) -> dict[str, Any]:
    """Assemble a complete CatheterTrack dict with all QA metrics computed."""
    extended = _compute_extended_points(points, extension_mm)
    active_len = float(_polyline_arc_lengths(points)[-1]) if len(points) > 1 else 0.0
    total_len = float(_polyline_arc_lengths(extended)[-1]) if len(extended) > 1 else 0.0

    min_r, warn, high_idx = _compute_curvature_metrics(points, min_bend_radius_threshold)

    skin_dists = ctx.eval_sdf(points)
    min_skin = round(float(np.min(skin_dists)), 2) if len(skin_dists) > 0 else 0.0
    max_skin = round(float(np.max(skin_dists)), 2) if len(skin_dists) > 0 else 0.0
    mean_skin = round(float(np.mean(skin_dists)), 2) if len(skin_dists) > 0 else 0.0

    oar_dists = ctx.eval_oar_dist(points)
    min_oar = (
        round(float(np.min(oar_dists)), 2)
        if oar_dists is not None and len(oar_dists) > 0
        else None
    )

    return {
        "id": str(track_id),
        "channel_number": int(channel_number),
        "control_points": np.round(control_points, 3).tolist(),
        "points": np.round(points, 3).tolist(),
        "extended_points": np.round(extended, 3).tolist(),
        "active_length_mm": round(active_len, 2),
        "total_length_mm": round(total_len, 2),
        "min_bend_radius_mm": min_r,
        "bend_warning": warn,
        "high_curvature_indices": high_idx,
        "min_skin_dist_mm": min_skin,
        "max_skin_dist_mm": max_skin,
        "mean_skin_dist_mm": mean_skin,
        "min_oar_dist_mm": min_oar,
        "locked": bool(locked),
    }


def _extract_iso_contours(
    verts: np.ndarray,
    faces: np.ndarray,
    scalars: np.ndarray,
    level: float,
) -> tuple[list[np.ndarray], list[list[int]]]:
    """Extract all exact iso-contour polylines where `scalars == level` on a mesh.

    Returns (polylines, contributing_tri_lists) where each polyline is an (M, 3)
    array of ordered LPS points and each tri list holds the triangle indices
    crossed by that polyline.
    """
    vals = np.asarray(scalars, dtype=np.float64) - float(level)
    # Perturb exact zeros slightly so crossings occur unambiguously on edges
    vals = np.where(vals == 0.0, 1e-7, vals)

    f_vals = vals[faces]  # (F, 3)
    all_pos = np.all(f_vals > 0.0, axis=1)
    all_neg = np.all(f_vals < 0.0, axis=1)
    crossing_tris = np.nonzero(~(all_pos | all_neg))[0]
    if len(crossing_tris) == 0:
        return [], []

    # Map each crossed mesh edge (u, v) -> interpolated point, and build adjacency between edge keys
    edge_point: dict[tuple[int, int], np.ndarray] = {}
    edge_adj: dict[tuple[int, int], list[tuple[tuple[int, int], int]]] = defaultdict(list)

    for ti in crossing_tris:
        v0, v1, v2 = int(faces[ti, 0]), int(faces[ti, 1]), int(faces[ti, 2])
        tri_edges = ((v0, v1), (v1, v2), (v2, v0))
        crossed_keys: list[tuple[int, int]] = []
        for a, b in tri_edges:
            va, vb = vals[a], vals[b]
            if (va > 0.0) != (vb > 0.0):
                ek = (a, b) if a < b else (b, a)
                if ek not in edge_point:
                    t = va / (va - vb)
                    edge_point[ek] = verts[a] + t * (verts[b] - verts[a])
                crossed_keys.append(ek)
        if len(crossed_keys) == 2:
            ek0, ek1 = crossed_keys[0], crossed_keys[1]
            edge_adj[ek0].append((ek1, int(ti)))
            edge_adj[ek1].append((ek0, int(ti)))

    if not edge_adj:
        return [], []

    visited: set[tuple[int, int]] = set()
    polylines: list[np.ndarray] = []
    tri_lists: list[list[int]] = []

    def _trace_from(start_key: tuple[int, int]) -> tuple[np.ndarray, list[int]]:
        chain_keys = [start_key]
        chain_tris: list[int] = []
        visited.add(start_key)
        curr = start_key
        while True:
            nxt = None
            nxt_tri = -1
            for nbr, ti in edge_adj[curr]:
                if nbr not in visited:
                    nxt = nbr
                    nxt_tri = ti
                    break
            if nxt is None:
                break
            visited.add(nxt)
            chain_keys.append(nxt)
            chain_tris.append(nxt_tri)
            curr = nxt
        pts = np.asarray([edge_point[k] for k in chain_keys], dtype=np.float64)
        return pts, chain_tris

    # First trace open curves starting from degree-1 boundary endpoints
    endpoints = [k for k, nbrs in edge_adj.items() if len(nbrs) == 1]
    for ep in endpoints:
        if ep not in visited:
            pts, tris = _trace_from(ep)
            if len(pts) >= 2:
                polylines.append(pts)
                tri_lists.append(tris)

    # Then trace any remaining closed loops
    for k in list(edge_adj.keys()):
        if k not in visited:
            pts, tris = _trace_from(k)
            if len(pts) >= 3:
                polylines.append(pts)
                tri_lists.append(tris)

    return polylines, tri_lists


def _point_to_segment_dist(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b - a
    ab2 = float(np.dot(ab, ab))
    if ab2 < 1e-12:
        return float(np.linalg.norm(p - a))
    t = max(0.0, min(1.0, float(np.dot(p - a, ab)) / ab2))
    proj = a + t * ab
    return float(np.linalg.norm(p - proj))


def _extract_iso_depth_surface(
    bolus_mask_zyx: np.ndarray,
    target_mask_zyx: np.ndarray,
    skin_sdf_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    depth_mm: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Extract the iso-depth surface mesh S_d at `skin_sdf == depth_mm` inside bolus.

    Returns (verts_xyz, faces, target_centroid_xyz).
    """
    bolus = np.asarray(bolus_mask_zyx, dtype=bool)
    target = np.asarray(target_mask_zyx, dtype=bool)
    sdf = np.asarray(skin_sdf_zyx, dtype=np.float32)
    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)

    if not np.any(bolus):
        raise ValueError("Bolus mask is empty; generate or import a bolus first.")

    # Target centroid in LPS mm (fallback to bolus centroid if target empty)
    ref_mask = target if np.any(target) else bolus
    rz, ry, rx = np.nonzero(ref_mask)
    target_centroid_xyz = origin + np.array(
        [float(rx.mean()), float(ry.mean()), float(rz.mean())], dtype=np.float64
    ) * spacing

    # Crop to bolus bbox + 3 voxels for fast marching cubes
    bz, by, bx = np.nonzero(bolus)
    nz, ny, nx = bolus.shape
    pad = 3
    z0, z1 = max(0, int(bz.min()) - pad), min(nz, int(bz.max()) + 1 + pad)
    y0, y1 = max(0, int(by.min()) - pad), min(ny, int(by.max()) + 1 + pad)
    x0, x1 = max(0, int(bx.min()) - pad), min(nx, int(bx.max()) + 1 + pad)

    sub_sdf = sdf[z0:z1, y0:y1, x0:x1]
    sub_bolus = bolus[z0:z1, y0:y1, x0:x1]
    sub_origin = origin + np.array([x0, y0, z0], dtype=np.float64) * spacing

    if sub_sdf.min() >= depth_mm or sub_sdf.max() <= depth_mm:
        raise ValueError(
            f"Requested depth {depth_mm:.1f} mm does not intersect the bolus "
            f"(SDF range [{sub_sdf.min():.1f}, {sub_sdf.max():.1f}] mm)."
        )

    spacing_zyx = (float(spacing[2]), float(spacing[1]), float(spacing[0]))
    verts_zyx, faces, _, _ = marching_cubes(
        sub_sdf,
        level=float(depth_mm),
        spacing=spacing_zyx,
    )
    verts_xyz = sub_origin + verts_zyx[:, [2, 1, 0]]

    # Dilate bolus by 1 voxel so tracks reach cleanly to the bolus edge
    dilated_bolus = binary_dilation(sub_bolus, iterations=1)
    tri_centroids_zyx = verts_zyx[faces].mean(axis=1)
    cz = np.clip(np.round(tri_centroids_zyx[:, 0] / spacing[2]).astype(int), 0, sub_bolus.shape[0] - 1)
    cy = np.clip(np.round(tri_centroids_zyx[:, 1] / spacing[1]).astype(int), 0, sub_bolus.shape[1] - 1)
    cx = np.clip(np.round(tri_centroids_zyx[:, 2] / spacing[0]).astype(int), 0, sub_bolus.shape[2] - 1)

    keep = dilated_bolus[cz, cy, cx]
    if not np.any(keep):
        # Fallback: expand dilation slightly if depth sits right near outer/inner boundary
        dilated_bolus2 = binary_dilation(sub_bolus, iterations=2)
        keep = dilated_bolus2[cz, cy, cx]
    if not np.any(keep):
        raise ValueError(
            f"No iso-depth surface found inside bolus at depth {depth_mm:.1f} mm."
        )

    kept_faces = faces[keep]
    # Compact vertex array to referenced vertices
    uniq_v, inv = np.unique(kept_faces.ravel(), return_inverse=True)
    verts_c = verts_xyz[uniq_v]
    faces_c = inv.reshape(-1, 3)

    # Keep the connected component covering/closest to target centroid
    surf_mesh = trimesh.Trimesh(vertices=verts_c, faces=faces_c, process=False)
    components = surf_mesh.split(only_watertight=False)
    if len(components) > 1:
        def _comp_score(comp: trimesh.Trimesh) -> tuple[float, int]:
            min_d = float(np.min(np.linalg.norm(comp.vertices - target_centroid_xyz, axis=1)))
            # Prefer component close to target (within 15 mm of closest) and large
            return (round(min_d / 10.0), -len(comp.faces))
        components.sort(key=_comp_score)
        best = components[0]
        verts_c = np.asarray(best.vertices, dtype=np.float64)
        faces_c = np.asarray(best.faces, dtype=np.int64)

    return verts_c, faces_c, target_centroid_xyz


def _compute_tangent_frame(
    verts: np.ndarray,
    target_centroid_xyz: np.ndarray,
    ctx: _FieldContext,
    angle_deg: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute (surface_centroid, mean_normal, tangent_u, tangent_v)."""
    dists_to_target = np.linalg.norm(verts - target_centroid_xyz, axis=1)
    c_idx = int(np.argmin(dists_to_target))
    surface_centroid = verts[c_idx].copy()

    # Evaluate outward SDF gradient on vertices closest to target
    near_thresh = float(np.percentile(dists_to_target, 35))
    near_mask = dists_to_target <= max(near_thresh, float(dists_to_target[c_idx]) + 15.0)
    grads = ctx.eval_grad_xyz(verts[near_mask])
    gnorms = np.linalg.norm(grads, axis=1)
    valid = gnorms > 1e-4
    if np.any(valid):
        unit_grads = grads[valid] / gnorms[valid][:, None]
        mean_normal = unit_grads.mean(axis=0)
    else:
        mean_normal = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    n_len = float(np.linalg.norm(mean_normal))
    mean_normal = mean_normal / n_len if n_len > 1e-8 else np.array([0.0, 0.0, 1.0])

    # Deterministic orthonormal tangent basis (u0, v0) perpendicular to mean_normal
    ref = (
        np.array([0.0, 0.0, 1.0], dtype=np.float64)
        if abs(float(mean_normal[2])) < 0.9
        else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    )
    u0 = ref - float(np.dot(ref, mean_normal)) * mean_normal
    u0 /= float(np.linalg.norm(u0))
    v0 = np.cross(mean_normal, u0)
    v0 /= float(np.linalg.norm(v0))

    theta = np.deg2rad(float(angle_deg))
    c, s = float(np.cos(theta)), float(np.sin(theta))
    tangent_u = c * u0 + s * v0
    tangent_v = -s * u0 + c * v0
    return surface_centroid, mean_normal, tangent_u, tangent_v


def _compute_signed_geodesic_field(
    verts: np.ndarray,
    faces: np.ndarray,
    surface_centroid: np.ndarray,
    tangent_v: np.ndarray,
) -> np.ndarray:
    """Compute signed geodesic surface distance g(v) on S_d from central spine C_0.

    Cuts mesh graph edges crossing C_0 and solves dual-source Dijkstra from
    exact sub-triangle distances to C_0 so g(v) is smooth and sign-consistent
    even on strongly curved cylinders, domes, and facial ridges.
    """
    n_verts = len(verts)
    f_plane = (verts - surface_centroid) @ tangent_v

    spine_polys, spine_tri_lists = _extract_iso_contours(verts, faces, f_plane, 0.0)
    if not spine_polys:
        return f_plane.astype(np.float64)

    # Pick the spine polyline closest to surface_centroid
    best_idx = 0
    best_d = float("inf")
    for idx, poly in enumerate(spine_polys):
        d = float(np.min(np.linalg.norm(poly - surface_centroid, axis=1)))
        if d < best_d:
            best_d = d
            best_idx = idx

    spine_tris = set(spine_tri_lists[best_idx])
    # Also include triangles adjacent to the endpoints of the best spine
    vals = np.where(f_plane == 0.0, 1e-7, f_plane)

    # Identify crossing edges on the spine triangles and compute exact vertex->segment distances
    cut_edges: set[tuple[int, int]] = set()
    pos_seed_dist: dict[int, float] = {}
    neg_seed_dist: dict[int, float] = {}

    for ti in spine_tris:
        v0, v1, v2 = int(faces[ti, 0]), int(faces[ti, 1]), int(faces[ti, 2])
        tri_v = (v0, v1, v2)
        seg_pts: list[np.ndarray] = []
        for a, b in ((v0, v1), (v1, v2), (v2, v0)):
            va, vb = vals[a], vals[b]
            if (va > 0.0) != (vb > 0.0):
                ek = (a, b) if a < b else (b, a)
                cut_edges.add(ek)
                t = va / (va - vb)
                seg_pts.append(verts[a] + t * (verts[b] - verts[a]))
        if len(seg_pts) == 2:
            pa, pb = seg_pts[0], seg_pts[1]
            for v in tri_v:
                d = max(1e-6, _point_to_segment_dist(verts[v], pa, pb))
                if vals[v] > 0.0:
                    if v not in pos_seed_dist or d < pos_seed_dist[v]:
                        pos_seed_dist[v] = d
                else:
                    if v not in neg_seed_dist or d < neg_seed_dist[v]:
                        neg_seed_dist[v] = d

    if not pos_seed_dist or not neg_seed_dist:
        return f_plane.astype(np.float64)

    # Build sparse undirected mesh edge graph excluding edges cut by C_0
    e0 = faces[:, [0, 1]]
    e1 = faces[:, [1, 2]]
    e2 = faces[:, [2, 0]]
    all_edges = np.vstack([e0, e1, e2])
    u_arr = np.minimum(all_edges[:, 0], all_edges[:, 1])
    v_arr = np.maximum(all_edges[:, 0], all_edges[:, 1])
    edge_pairs = np.unique(np.column_stack([u_arr, v_arr]), axis=0)

    # Filter out cut edges
    if cut_edges:
        keep_mask = np.array(
            [(int(u), int(v)) not in cut_edges for u, v in edge_pairs],
            dtype=bool,
        )
        edge_pairs = edge_pairs[keep_mask]

    lengths = np.linalg.norm(verts[edge_pairs[:, 0]] - verts[edge_pairs[:, 1]], axis=1)

    s_pos = n_verts
    s_neg = n_verts + 1

    rows = [edge_pairs[:, 0], edge_pairs[:, 1]]
    cols = [edge_pairs[:, 1], edge_pairs[:, 0]]
    data = [lengths, lengths]

    if pos_seed_dist:
        pv = np.fromiter(pos_seed_dist.keys(), dtype=np.int64)
        pd = np.fromiter(pos_seed_dist.values(), dtype=np.float64)
        rows.extend([np.full(len(pv), s_pos, dtype=np.int64), pv])
        cols.extend([pv, np.full(len(pv), s_pos, dtype=np.int64)])
        data.extend([pd, pd])

    if neg_seed_dist:
        nv = np.fromiter(neg_seed_dist.keys(), dtype=np.int64)
        nd = np.fromiter(neg_seed_dist.values(), dtype=np.float64)
        rows.extend([np.full(len(nv), s_neg, dtype=np.int64), nv])
        cols.extend([nv, np.full(len(nv), s_neg, dtype=np.int64)])
        data.extend([nd, nd])

    graph = csr_matrix(
        (np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))),
        shape=(n_verts + 2, n_verts + 2),
    )

    dist_both = dijkstra(graph, directed=False, indices=[s_pos, s_neg])
    d_pos = dist_both[0, :n_verts]
    d_neg = dist_both[1, :n_verts]

    g = np.where(d_pos <= d_neg, d_pos, -d_neg)
    # Handle any unreachable isolated vertex cleanly
    bad = ~np.isfinite(g)
    if np.any(bad):
        g[bad] = f_plane[bad]
    return g


def _extract_single_track_at_geodesic(
    verts: np.ndarray,
    faces: np.ndarray,
    g_field: np.ndarray,
    val: float,
    tangent_u: np.ndarray,
    reverse_direction: bool,
    depth_mm: float,
    ctx: _FieldContext,
    min_bend_radius_mm: float,
    extension_mm: float,
    track_id: str,
    channel_number: int,
) -> Optional[dict[str, Any]]:
    """Extract, smooth, re-project, and QA a single track at geodesic offset `val`."""
    polys, _ = _extract_iso_contours(verts, faces, g_field, val)
    if not polys:
        return None

    # Pick the longest polyline
    best_poly = max(polys, key=lambda p: float(_polyline_arc_lengths(p)[-1]))
    raw_len = float(_polyline_arc_lengths(best_poly)[-1])
    if raw_len < 6.0:
        return None

    # Consistent orientation along tangent_u (or reversed)
    if float(np.dot(best_poly[-1] - best_poly[0], tangent_u)) < 0.0:
        best_poly = best_poly[::-1].copy()
    if reverse_direction:
        best_poly = best_poly[::-1].copy()

    # Smooth spline -> project onto smooth skin_sdf == depth_mm -> final smooth spline
    resampled = _resample_polyline_linear(best_poly, step_mm=1.0)
    pts = _fit_smooth_spline(resampled, sample_step_mm=1.5, smoothing_per_pt=0.35)
    pts = ctx.project_to_depth(pts, target_depth_mm=depth_mm, n_iters=3)
    pts = _fit_smooth_spline(pts, sample_step_mm=1.5, smoothing_per_pt=0.15)

    ctrl = _extract_control_points(pts)
    return _build_track_dict(
        track_id=track_id,
        channel_number=channel_number,
        points=pts,
        control_points=ctrl,
        ctx=ctx,
        min_bend_radius_threshold=min_bend_radius_mm,
        extension_mm=extension_mm,
        locked=False,
    )


def generate_surface_tracks(
    bolus_mask_zyx: np.ndarray,
    target_mask_zyx: np.ndarray,
    skin_sdf_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    config: Any,
    oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]] = None,
) -> dict[str, Any]:
    """Generate equidistant surface-conforming brachytherapy catheter tracks."""
    spacing_mm = float(_cfg_get(config, "spacing_mm", 5.0))
    depth_mm = float(_cfg_get(config, "depth_mm", 5.0))
    angle_deg = float(_cfg_get(config, "angle_deg", 0.0))
    lateral_offset_mm = float(_cfg_get(config, "lateral_offset_mm", 0.0))
    coverage_margin_mm = float(_cfg_get(config, "coverage_margin_mm", 5.0))
    min_bend_radius_mm = float(_cfg_get(config, "min_bend_radius_mm", 15.0))
    extension_mm = float(_cfg_get(config, "extension_mm", 18.0))
    reverse_direction = bool(_cfg_get(config, "reverse_direction", False))

    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)
    ctx = _FieldContext(skin_sdf_zyx, origin, spacing, oar_masks_zyx=oar_masks_zyx)

    # Step 1: Extract iso-depth surface S_d inside bolus
    verts, faces, target_centroid_xyz = _extract_iso_depth_surface(
        bolus_mask_zyx=bolus_mask_zyx,
        target_mask_zyx=target_mask_zyx,
        skin_sdf_zyx=skin_sdf_zyx,
        origin_xyz=origin,
        spacing_xyz=spacing,
        depth_mm=depth_mm,
    )

    # Step 2-3: Mean outward normal, tangent frame, and surface centroid
    surface_centroid, mean_normal, tangent_u, tangent_v = _compute_tangent_frame(
        verts=verts,
        target_centroid_xyz=target_centroid_xyz,
        ctx=ctx,
        angle_deg=angle_deg,
    )

    # Step 4-5: Signed geodesic distance g(v) from central spine C_0
    g_field = _compute_signed_geodesic_field(
        verts=verts,
        faces=faces,
        surface_centroid=surface_centroid,
        tangent_v=tangent_v,
    )

    # Step 6: Geodesic range spanned by target projection + coverage_margin_mm
    surf_g_min = float(np.min(g_field))
    surf_g_max = float(np.max(g_field))

    target = np.asarray(target_mask_zyx, dtype=bool)
    if np.any(target):
        tz, ty, tx = np.nonzero(target)
        n_tv = len(tz)
        if n_tv > 4000:
            step = max(1, n_tv // 4000)
            tz, ty, tx = tz[::step], ty[::step], tx[::step]
        target_pts = origin + np.column_stack([tx, ty, tz]).astype(np.float64) * spacing
        tree = cKDTree(verts)
        _, nn_idx = tree.query(target_pts)
        target_g = g_field[nn_idx]
        g_lo = float(np.min(target_g)) - coverage_margin_mm
        g_hi = float(np.max(target_g)) + coverage_margin_mm
    else:
        g_lo = surf_g_min + 2.0
        g_hi = surf_g_max - 2.0

    # Clip to bolus surface extent with small inward margin
    g_lo = max(g_lo, surf_g_min + 1.5)
    g_hi = min(g_hi, surf_g_max - 1.5)

    k_min = int(np.ceil((g_lo - lateral_offset_mm) / spacing_mm))
    k_max = int(np.floor((g_hi - lateral_offset_mm) / spacing_mm))

    if k_min > k_max:
        iso_vals = [float(np.clip(lateral_offset_mm, surf_g_min + 1.5, surf_g_max - 1.5))]
    else:
        iso_vals = [lateral_offset_mm + k * spacing_mm for k in range(k_min, k_max + 1)]

    # Step 7-9: Extract, smooth, project, and QA each track
    tracks: list[dict[str, Any]] = []
    for val in iso_vals:
        ch_num = len(tracks) + 1
        track = _extract_single_track_at_geodesic(
            verts=verts,
            faces=faces,
            g_field=g_field,
            val=val,
            tangent_u=tangent_u,
            reverse_direction=reverse_direction,
            depth_mm=depth_mm,
            ctx=ctx,
            min_bend_radius_mm=min_bend_radius_mm,
            extension_mm=extension_mm,
            track_id=f"track-{ch_num}-{uuid.uuid4().hex[:6]}",
            channel_number=ch_num,
        )
        if track is not None:
            tracks.append(track)

    return {
        "tracks": tracks,
        "mean_normal": np.round(mean_normal, 5).tolist(),
        "tangent_u": np.round(tangent_u, 5).tolist(),
        "tangent_v": np.round(tangent_v, 5).tolist(),
        "surface_centroid": np.round(surface_centroid, 3).tolist(),
    }


def refit_track_from_control_points(
    track: dict[str, Any],
    new_control_points: list[list[float]] | np.ndarray,
    skin_sdf_zyx: np.ndarray,
    bolus_mask_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    target_depth_mm: float,
    snap_to_depth: bool,
    min_bend_radius_mm: float,
    extension_mm: float,
    oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]] = None,
) -> dict[str, Any]:
    """Refit a single catheter track after interactive control-point dragging."""
    ctrl = np.asarray(new_control_points, dtype=np.float64).reshape(-1, 3)
    if len(ctrl) < 2:
        raise ValueError("At least 2 control points are required to refit a track.")

    ctx = _FieldContext(skin_sdf_zyx, origin_xyz, spacing_xyz, oar_masks_zyx=oar_masks_zyx)

    if snap_to_depth:
        ctrl = ctx.project_to_depth(ctrl, target_depth_mm=float(target_depth_mm), n_iters=3)

    pts = _fit_smooth_spline(ctrl, sample_step_mm=1.5, interpolate_exact=True)
    if snap_to_depth:
        pts = ctx.project_to_depth(pts, target_depth_mm=float(target_depth_mm), n_iters=3)

    return _build_track_dict(
        track_id=str(track["id"]),
        channel_number=int(track["channel_number"]),
        points=pts,
        control_points=ctrl,
        ctx=ctx,
        min_bend_radius_threshold=float(min_bend_radius_mm),
        extension_mm=float(extension_mm),
        locked=bool(track.get("locked", False)),
    )


def shift_single_track(
    track: dict[str, Any],
    lateral_mm: float,
    depth_mm: float,
    tangent_v: np.ndarray | list[float],
    skin_sdf_zyx: np.ndarray,
    bolus_mask_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    min_bend_radius_mm: float,
    extension_mm: float,
    oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]] = None,
) -> dict[str, Any]:
    """Shift one track laterally along the curved surface and/or radially in depth."""
    ctrl = np.asarray(track["control_points"], dtype=np.float64).reshape(-1, 3)
    tv = np.asarray(tangent_v, dtype=np.float64).reshape(3)
    tv_norm = float(np.linalg.norm(tv))
    if tv_norm > 1e-8:
        tv = tv / tv_norm

    ctx = _FieldContext(skin_sdf_zyx, origin_xyz, spacing_xyz, oar_masks_zyx=oar_masks_zyx)
    curr_depths = ctx.eval_sdf(ctrl)
    target_depth = max(1.0, float(np.mean(curr_depths)) + float(depth_mm))

    grads = ctx.eval_grad_xyz(ctrl)
    new_ctrl = ctrl.copy()
    for i in range(len(ctrl)):
        g = grads[i]
        gn = float(np.linalg.norm(g))
        if gn > 1e-6:
            n_loc = g / gn
            v_loc = tv - float(np.dot(tv, n_loc)) * n_loc
            vn = float(np.linalg.norm(v_loc))
            v_loc = v_loc / vn if vn > 1e-6 else tv
        else:
            v_loc = tv
        new_ctrl[i] = ctrl[i] + float(lateral_mm) * v_loc

    # Re-project shifted control points to the target standoff depth
    new_ctrl = ctx.project_to_depth(new_ctrl, target_depth_mm=target_depth, n_iters=4)
    pts = _fit_smooth_spline(new_ctrl, sample_step_mm=1.5, interpolate_exact=True)
    pts = ctx.project_to_depth(pts, target_depth_mm=target_depth, n_iters=3)

    return _build_track_dict(
        track_id=str(track["id"]),
        channel_number=int(track["channel_number"]),
        points=pts,
        control_points=new_ctrl,
        ctx=ctx,
        min_bend_radius_threshold=float(min_bend_radius_mm),
        extension_mm=float(extension_mm),
        locked=bool(track.get("locked", False)),
    )


def add_custom_track(
    existing_tracks: list[dict[str, Any]],
    bolus_mask_zyx: np.ndarray,
    target_mask_zyx: np.ndarray,
    skin_sdf_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    config: Any,
    lateral_offset_mm: Optional[float] = None,
    depth_mm: Optional[float] = None,
    oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]] = None,
) -> list[dict[str, Any]]:
    """Add a new surface-conforming catheter track at the requested offset & depth."""
    spacing_mm = float(_cfg_get(config, "spacing_mm", 5.0))
    eff_depth = float(depth_mm if depth_mm is not None else _cfg_get(config, "depth_mm", 5.0))
    angle_deg = float(_cfg_get(config, "angle_deg", 0.0))
    min_bend_radius_mm = float(_cfg_get(config, "min_bend_radius_mm", 15.0))
    extension_mm = float(_cfg_get(config, "extension_mm", 18.0))
    reverse_direction = bool(_cfg_get(config, "reverse_direction", False))

    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)
    ctx = _FieldContext(skin_sdf_zyx, origin, spacing, oar_masks_zyx=oar_masks_zyx)

    verts, faces, target_centroid_xyz = _extract_iso_depth_surface(
        bolus_mask_zyx=bolus_mask_zyx,
        target_mask_zyx=target_mask_zyx,
        skin_sdf_zyx=skin_sdf_zyx,
        origin_xyz=origin,
        spacing_xyz=spacing,
        depth_mm=eff_depth,
    )
    surface_centroid, _, tangent_u, tangent_v = _compute_tangent_frame(
        verts=verts,
        target_centroid_xyz=target_centroid_xyz,
        ctx=ctx,
        angle_deg=angle_deg,
    )
    g_field = _compute_signed_geodesic_field(
        verts=verts,
        faces=faces,
        surface_centroid=surface_centroid,
        tangent_v=tangent_v,
    )

    surf_g_min = float(np.min(g_field))
    surf_g_max = float(np.max(g_field))

    if lateral_offset_mm is None:
        if existing_tracks:
            tree = cKDTree(verts)
            existing_gs: list[float] = []
            for t in existing_tracks:
                pts_t = np.asarray(t["points"], dtype=np.float64)
                mid = pts_t[len(pts_t) // 2]
                _, idx = tree.query(mid)
                existing_gs.append(float(g_field[idx]))
            g_max_ex = max(existing_gs)
            g_min_ex = min(existing_gs)
            if g_max_ex + spacing_mm <= surf_g_max - 1.5:
                target_val = g_max_ex + spacing_mm
            elif g_min_ex - spacing_mm >= surf_g_min + 1.5:
                target_val = g_min_ex - spacing_mm
            else:
                # Pick midpoint of largest gap between existing tracks
                sorted_g = sorted(existing_gs)
                if len(sorted_g) >= 2:
                    gaps = [sorted_g[i + 1] - sorted_g[i] for i in range(len(sorted_g) - 1)]
                    best_gap = int(np.argmax(gaps))
                    target_val = 0.5 * (sorted_g[best_gap] + sorted_g[best_gap + 1])
                else:
                    target_val = float(np.clip(g_max_ex + 0.5 * spacing_mm, surf_g_min + 2.0, surf_g_max - 2.0))
        else:
            target_val = 0.0
    else:
        target_val = float(lateral_offset_mm)

    clamped_val = float(np.clip(target_val, surf_g_min + 1.5, surf_g_max - 1.5))

    new_tracks = [copy.deepcopy(t) for t in existing_tracks]
    next_ch = len(new_tracks) + 1
    new_id = f"track-{next_ch}-{uuid.uuid4().hex[:6]}"

    added = _extract_single_track_at_geodesic(
        verts=verts,
        faces=faces,
        g_field=g_field,
        val=clamped_val,
        tangent_u=tangent_u,
        reverse_direction=reverse_direction,
        depth_mm=eff_depth,
        ctx=ctx,
        min_bend_radius_mm=min_bend_radius_mm,
        extension_mm=extension_mm,
        track_id=new_id,
        channel_number=next_ch,
    )

    if added is None and existing_tracks:
        # Fallback: shift last existing track slightly
        base = copy.deepcopy(existing_tracks[-1])
        base["id"] = new_id
        base["channel_number"] = next_ch
        added = shift_single_track(
            track=base,
            lateral_mm=spacing_mm * 0.5,
            depth_mm=eff_depth - float(base.get("mean_skin_dist_mm", eff_depth)),
            tangent_v=tangent_v,
            skin_sdf_zyx=skin_sdf_zyx,
            bolus_mask_zyx=bolus_mask_zyx,
            origin_xyz=origin,
            spacing_xyz=spacing,
            min_bend_radius_mm=min_bend_radius_mm,
            extension_mm=extension_mm,
            oar_masks_zyx=oar_masks_zyx,
        )

    if added is not None:
        new_tracks.append(added)

    # Renumber channels cleanly 1..N
    for i, t in enumerate(new_tracks, start=1):
        t["channel_number"] = i

    return new_tracks


def reverse_tracks_direction(tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flip entry/exit direction of every catheter track while preserving QA metrics."""
    out: list[dict[str, Any]] = []
    for t in tracks:
        tc = copy.deepcopy(t)
        n_pts = len(tc.get("points", []))
        tc["control_points"] = list(reversed(tc.get("control_points", [])))
        tc["points"] = list(reversed(tc.get("points", [])))
        tc["extended_points"] = list(reversed(tc.get("extended_points", [])))
        tc["high_curvature_indices"] = sorted(
            [n_pts - 1 - int(idx) for idx in tc.get("high_curvature_indices", []) if 0 <= int(idx) < n_pts]
        )
        out.append(tc)
    return out
