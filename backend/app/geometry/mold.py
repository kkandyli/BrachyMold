"""Watertight two-part negative silicone-casting mold & apex-split PLA tubing core generator using Manifold3D.

Builds:
1. Positive bolus with exact catheter lumens (M_positive = M_bolus - T_bolus)
2. Outer conformal mold shell with clamping flange rim
3. Part A (patient-side base) & Part B (outer-side lid) via either:
   - "clamshell": curved iso-depth parting surface at skin_sdf == split_depth_mm
   - "flat": analytical planar split perpendicular to mean_normal
4. Tapered alignment registration pins (Part A) & clearance sockets (Part B)
5. Catheter guide holes piercing both mold halves along extended track paths
6. Apex-split two-piece rigid PLA pull-out tubing cores (Entry & Exit halves) with pull-tabs
7. Top silicone pour spout & 2 opposite perimeter air vents through Part B
8. Binary STL, multi-body 3MF, and ZIP fabrication bundle exporters
"""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any, Mapping, Optional

import manifold3d as m3d
import numpy as np
import trimesh
from scipy.ndimage import binary_closing, distance_transform_edt, generate_binary_structure

from app.geometry.mesh_utils import (
    manifold_to_trimesh,
    mask_to_mesh,
    sdf_to_mesh,
    trimesh_to_manifold,
)


def _cfg_get(config: Any, key: str, default: Any) -> Any:
    if config is None:
        return default
    if isinstance(config, Mapping):
        return config.get(key, default)
    return getattr(config, key, default)


def _rotation_from_z(axis: np.ndarray) -> np.ndarray:
    """Return a 3x3 right-handed rotation matrix mapping [0, 0, 1] to unit `axis`."""
    z = np.asarray(axis, dtype=np.float64).reshape(3)
    zn = float(np.linalg.norm(z))
    if zn < 1e-10:
        return np.eye(3, dtype=np.float64)
    z = z / zn

    if abs(float(z[2])) > 0.999999:
        if z[2] > 0:
            return np.eye(3, dtype=np.float64)
        # 180-deg rotation around X axis
        return np.diag([1.0, -1.0, -1.0])

    ref = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    x = np.cross(ref, z)
    x /= float(np.linalg.norm(x))
    y = np.cross(z, x)
    y /= float(np.linalg.norm(y))
    return np.column_stack([x, y, z])


def _oriented_cylinder(
    p0: np.ndarray,
    p1: np.ndarray,
    radius_low: float,
    radius_high: Optional[float] = None,
    segments: int = 16,
) -> Optional[m3d.Manifold]:
    """Create a watertight Manifold cylinder (or frustum) from p0 to p1."""
    a = np.asarray(p0, dtype=np.float64).reshape(3)
    b = np.asarray(p1, dtype=np.float64).reshape(3)
    vec = b - a
    height = float(np.linalg.norm(vec))
    if height < 1e-4:
        return None
    r_hi = float(radius_low if radius_high is None else radius_high)
    cyl = m3d.Manifold.cylinder(height, float(radius_low), r_hi, int(segments), False)
    rot = _rotation_from_z(vec / height)
    mat = np.zeros((3, 4), dtype=np.float64)
    mat[:, :3] = rot
    mat[:, 3] = a
    return cyl.transform(mat)


def _oriented_box(
    center: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
    axis_z: np.ndarray,
    size_xyz: tuple[float, float, float],
) -> Optional[m3d.Manifold]:
    """Create a watertight Manifold box centered at `center` with orthonormal basis (x, y, z)."""
    sx, sy, sz = (float(size_xyz[0]), float(size_xyz[1]), float(size_xyz[2]))
    if sx < 1e-4 or sy < 1e-4 or sz < 1e-4:
        return None
    box = m3d.Manifold.cube([sx, sy, sz], center=True)
    rot = np.column_stack([axis_x, axis_y, axis_z])
    mat = np.zeros((3, 4), dtype=np.float64)
    mat[:, :3] = rot
    mat[:, 3] = np.asarray(center, dtype=np.float64).reshape(3)
    return box.transform(mat)


def _subsample_polyline(pts: np.ndarray, min_step_mm: float = 1.8) -> np.ndarray:
    """Subsample overly dense or nearly-collinear interior points while preserving exact endpoints."""
    if len(pts) <= 2:
        return pts
    # Step 1: enforce minimum segment spacing
    spaced = [pts[0]]
    for p in pts[1:-1]:
        if float(np.linalg.norm(p - spaced[-1])) >= min_step_mm:
            spaced.append(p)
    if float(np.linalg.norm(pts[-1] - spaced[-1])) < 1e-4 and len(spaced) > 1:
        spaced[-1] = pts[-1]
    else:
        spaced.append(pts[-1])

    if len(spaced) <= 2:
        return np.asarray(spaced, dtype=np.float64)

    # Step 2: drop nearly-collinear interior points (< 0.5 deg) to prevent float32 coplanar slivers
    kept = [spaced[0]]
    cos_thresh = float(np.cos(np.deg2rad(0.5)))
    for i in range(1, len(spaced) - 1):
        v1 = spaced[i] - kept[-1]
        v2 = spaced[i + 1] - spaced[i]
        n1 = float(np.linalg.norm(v1))
        n2 = float(np.linalg.norm(v2))
        if n1 < 1e-6 or n2 < 1e-6:
            continue
        if float(np.dot(v1, v2)) / (n1 * n2) < cos_thresh:
            kept.append(spaced[i])
    kept.append(spaced[-1])
    return np.asarray(kept, dtype=np.float64)


def _build_rod_manifold(
    pts: np.ndarray,
    radius_mm: float,
    segments: int = 16,
    cap_spheres: bool = False,
) -> Optional[m3d.Manifold]:
    """Build a watertight swept cylinder-and-sphere-joint Manifold along a single polyline."""
    if len(pts) < 2 or radius_mm <= 0.0:
        return None
    pts_s = _subsample_polyline(np.asarray(pts, dtype=np.float64).reshape(-1, 3), min_step_mm=1.8)
    if len(pts_s) < 2:
        return None

    unit_sphere = m3d.Manifold.sphere(float(radius_mm) * 1.002, int(segments))
    prims: list[m3d.Manifold] = []
    for i in range(len(pts_s) - 1):
        cyl = _oriented_cylinder(
            pts_s[i], pts_s[i + 1], radius_mm, radius_mm, segments=segments
        )
        if cyl is not None:
            prims.append(cyl)
    start_idx = 0 if cap_spheres else 1
    end_idx = len(pts_s) if cap_spheres else len(pts_s) - 1
    for i in range(start_idx, end_idx):
        prims.append(unit_sphere.translate(pts_s[i].tolist()))

    if not prims:
        return None
    if len(prims) == 1:
        return prims[0]
    return m3d.Manifold.batch_boolean(prims, m3d.OpType.Add)


def _compute_polyline_turning_angles(pts: np.ndarray) -> np.ndarray:
    """Return per-vertex turning angles in radians (length N; endpoints are 0)."""
    n = len(pts)
    angles = np.zeros(n, dtype=np.float64)
    if n < 3:
        return angles
    vecs = np.diff(pts, axis=0)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    valid = (norms[:, 0] > 1e-8)
    unit_v = np.zeros_like(vecs)
    unit_v[valid] = vecs[valid] / norms[valid]
    for i in range(1, n - 1):
        if valid[i - 1] and valid[i]:
            dot = float(np.clip(np.dot(unit_v[i - 1], unit_v[i]), -1.0, 1.0))
            angles[i] = float(np.arccos(dot))
    return angles


def _find_apex_split_index(pts: np.ndarray) -> tuple[int, float, float]:
    """Find optimal apex split index minimizing worst-case half-rod bend angle.

    Returns (split_idx, full_bend_deg, max_half_bend_deg).
    """
    n = len(pts)
    if n <= 2:
        return max(0, n // 2), 0.0, 0.0

    seg_lens = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    cum_s = np.concatenate([[0.0], np.cumsum(seg_lens)])
    total_s = float(cum_s[-1])
    angles = _compute_polyline_turning_angles(pts)
    full_bend_rad = float(np.sum(angles))

    # Restrict split candidates to [20%, 80%] of active arc length so neither half is tiny
    lo_s = 0.20 * total_s
    hi_s = 0.80 * total_s
    candidates = [i for i in range(1, n - 1) if lo_s <= cum_s[i] <= hi_s]
    if not candidates:
        candidates = [n // 2]

    if full_bend_rad < np.deg2rad(5.0):
        # Nearly straight channel: split cleanly at arc-length midpoint
        best_idx = int(min(candidates, key=lambda i: abs(cum_s[i] - 0.5 * total_s)))
        half_deg = round(float(np.rad2deg(0.5 * full_bend_rad)), 1)
        return best_idx, round(float(np.rad2deg(full_bend_rad)), 1), half_deg

    cum_ang = np.cumsum(angles)
    best_idx = candidates[0]
    best_cost = float("inf")
    best_half_rad = full_bend_rad

    for idx in candidates:
        ang_entry = float(cum_ang[idx - 1]) if idx > 0 else 0.0
        ang_exit = float(cum_ang[-1] - cum_ang[idx])
        worst = max(ang_entry, ang_exit)
        # Tie-break gently toward the arc-length midpoint
        tie = 0.02 * abs(cum_s[idx] / max(total_s, 1e-6) - 0.5)
        cost = worst + tie
        if cost < best_cost:
            best_cost = cost
            best_idx = idx
            best_half_rad = worst

    return (
        int(best_idx),
        round(float(np.rad2deg(full_bend_rad)), 1),
        round(float(np.rad2deg(best_half_rad)), 1),
    )


def _ray_exit_distance(
    start_xyz: np.ndarray,
    direction: np.ndarray,
    mask_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    min_dist_mm: float,
    max_scan_mm: float = 60.0,
) -> float:
    """Measure distance along a ray from start_xyz until it leaves mask_zyx."""
    nz, ny, nx = mask_zyx.shape
    u = np.asarray(direction, dtype=np.float64).reshape(3)
    u_len = float(np.linalg.norm(u))
    if u_len < 1e-8:
        return min_dist_mm
    u = u / u_len

    last_inside = 0.0
    step = 0.5
    d = 0.0
    while d <= max_scan_mm:
        p = start_xyz + d * u
        ijk = np.rint((p - origin_xyz) / spacing_xyz).astype(int)
        ix, iy, iz = int(ijk[0]), int(ijk[1]), int(ijk[2])
        if 0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz:
            if bool(mask_zyx[iz, iy, ix]):
                last_inside = d
        d += step
    return max(float(min_dist_mm), float(last_inside + 3.0))


def _build_apex_split_tubing_cores(
    tracks: list[dict[str, Any]],
    outer_mask_zyx: np.ndarray,
    sub_origin: np.ndarray,
    spacing: np.ndarray,
    normal: np.ndarray,
    core_radius_mm: float,
    pull_tab_length_mm: float = 8.0,
    split_clearance_mm: float = 0.06,
    segments: int = 16,
) -> dict[str, Any]:
    """Build watertight Entry-side & Exit-side apex-split PLA pull-out tubing cores.

    Each catheter track is split at its curvature apex into two flat-mating halves
    that pull out from opposite ends of the cured silicone bolus. Each half extends
    cleanly past the outer mold wall and terminates in a slim grip pull-tab aligned
    with `normal` (thickness == core diameter so adjacent channels never collide).
    """
    entry_prims: list[m3d.Manifold] = []
    exit_prims: list[m3d.Manifold] = []
    entry_dirs: list[np.ndarray] = []
    exit_dirs: list[np.ndarray] = []
    guide_polylines: list[np.ndarray] = []
    full_bends: list[float] = []
    half_bends: list[float] = []

    half_gap = 0.5 * max(0.0, float(split_clearance_mm))
    tab_len = max(0.0, float(pull_tab_length_mm))
    # Slightly wider than rod diameter (+0.4 mm) to avoid tangent CSG slivers on float32 STL export
    tab_thickness = max(2.0, 2.0 * float(core_radius_mm) + 0.4)
    tab_height = max(5.5, 2.8 * float(core_radius_mm))

    for track in tracks:
        pts_raw = track.get("points") or []
        ext_raw = track.get("extended_points") or pts_raw
        if len(pts_raw) < 2:
            continue

        pts = np.asarray(pts_raw, dtype=np.float64).reshape(-1, 3)
        ext = np.asarray(ext_raw, dtype=np.float64).reshape(-1, 3)

        # Outward unit tangents at entry (start) and exit (end)
        v_entry = ext[0] - pts[0]
        d_entry_ext = float(np.linalg.norm(v_entry))
        if d_entry_ext < 1e-4:
            k_tan = min(2, len(pts) - 1)
            v_entry = pts[0] - pts[k_tan]
            d_entry_ext = float(np.linalg.norm(v_entry))
        u_entry = v_entry / max(d_entry_ext, 1e-8)

        v_exit = ext[-1] - pts[-1]
        d_exit_ext = float(np.linalg.norm(v_exit))
        if d_exit_ext < 1e-4:
            k_tan = min(2, len(pts) - 1)
            v_exit = pts[-1] - pts[-1 - k_tan]
            d_exit_ext = float(np.linalg.norm(v_exit))
        u_exit = v_exit / max(d_exit_ext, 1e-8)

        # Ensure rod clears outer mold shell + flange before pull-tab begins
        d_entry_clear = _ray_exit_distance(
            pts[0], u_entry, outer_mask_zyx, sub_origin, spacing, min_dist_mm=max(d_entry_ext, 6.0)
        )
        d_exit_clear = _ray_exit_distance(
            pts[-1], u_exit, outer_mask_zyx, sub_origin, spacing, min_dist_mm=max(d_exit_ext, 6.0)
        )

        p_entry_outer = pts[0] + d_entry_clear * u_entry
        p_exit_outer = pts[-1] + d_exit_clear * u_exit
        guide_polylines.append(np.vstack([p_entry_outer[None, :], pts, p_exit_outer[None, :]]))

        split_idx, full_deg, half_deg = _find_apex_split_index(pts)
        full_bends.append(full_deg)
        half_bends.append(half_deg)

        p_apex = pts[split_idx]
        # Local unit tangent at apex (entry -> exit direction)
        p_prev = pts[max(0, split_idx - 1)]
        p_next = pts[min(len(pts) - 1, split_idx + 1)]
        t_apex = p_next - p_prev
        t_norm = float(np.linalg.norm(t_apex))
        t_apex = t_apex / t_norm if t_norm > 1e-8 else -u_entry

        p_apex_entry = p_apex - half_gap * t_apex
        p_apex_exit = p_apex + half_gap * t_apex

        # Entry half: outer tip -> pts[0..split_idx-1] -> p_apex_entry
        entry_pts = np.vstack([p_entry_outer[None, :], pts[:split_idx], p_apex_entry[None, :]])
        # Exit half: p_apex_exit -> pts[split_idx+1..] -> outer tip
        exit_pts = np.vstack([p_apex_exit[None, :], pts[split_idx + 1 :], p_exit_outer[None, :]])

        m_entry = _build_rod_manifold(entry_pts, radius_mm=core_radius_mm, segments=segments, cap_spheres=False)
        m_exit = _build_rod_manifold(exit_pts, radius_mm=core_radius_mm, segments=segments, cap_spheres=False)

        # Attach ergonomic slim pull-tab outside the mold shell
        def _make_pull_tab(tip: np.ndarray, u_out: np.ndarray) -> Optional[m3d.Manifold]:
            if tab_len <= 0.5:
                return None
            # Align tab height with surface normal (perpendicular to channel spacing)
            n_tab = normal - float(np.dot(normal, u_out)) * u_out
            n_len = float(np.linalg.norm(n_tab))
            if n_len < 1e-4:
                ref = np.array([1.0, 0.0, 0.0]) if abs(float(u_out[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
                n_tab = ref - float(np.dot(ref, u_out)) * u_out
                n_len = float(np.linalg.norm(n_tab))
            n_tab = n_tab / max(n_len, 1e-8)
            w_tab = np.cross(u_out, n_tab)
            w_tab /= max(float(np.linalg.norm(w_tab)), 1e-8)

            overlap = 1.5
            tab_center = tip + (0.5 * tab_len - overlap) * u_out
            return _oriented_box(
                center=tab_center,
                axis_x=u_out,
                axis_y=w_tab,
                axis_z=n_tab,
                size_xyz=(tab_len, tab_thickness, tab_height),
            )

        if m_entry is not None:
            tab_e = _make_pull_tab(p_entry_outer, u_entry)
            if tab_e is not None:
                m_entry = m_entry + tab_e
            entry_prims.append(m_entry)
            entry_dirs.append(u_entry)

        if m_exit is not None:
            tab_x = _make_pull_tab(p_exit_outer, u_exit)
            if tab_x is not None:
                m_exit = m_exit + tab_x
            exit_prims.append(m_exit)
            exit_dirs.append(u_exit)

    m_entry_all = (
        m3d.Manifold.batch_boolean(entry_prims, m3d.OpType.Add)
        if len(entry_prims) > 1
        else (entry_prims[0] if entry_prims else None)
    )
    m_exit_all = (
        m3d.Manifold.batch_boolean(exit_prims, m3d.OpType.Add)
        if len(exit_prims) > 1
        else (exit_prims[0] if exit_prims else None)
    )

    def _mean_dir(dirs: list[np.ndarray], fallback: list[float]) -> list[float]:
        if not dirs:
            return fallback
        v = np.mean(dirs, axis=0)
        vn = float(np.linalg.norm(v))
        if vn < 1e-6:
            return fallback
        return np.round(v / vn, 5).tolist()

    return {
        "entry_manifold": m_entry_all,
        "exit_manifold": m_exit_all,
        "entry_explode_direction": _mean_dir(entry_dirs, [-1.0, 0.0, 0.0]),
        "exit_explode_direction": _mean_dir(exit_dirs, [1.0, 0.0, 0.0]),
        "guide_polylines": guide_polylines,
        "max_full_bend_deg": round(max(full_bends), 1) if full_bends else 0.0,
        "max_half_bend_deg": round(max(half_bends), 1) if half_bends else 0.0,
        "mean_half_bend_deg": round(float(np.mean(half_bends)), 1) if half_bends else 0.0,
    }


def _build_tubes_manifold(
    tracks: list[dict[str, Any]],
    radius_mm: float,
    segments: int = 14,
    polylines_override: Optional[list[np.ndarray]] = None,
) -> Optional[m3d.Manifold]:
    """Build a single watertight union Manifold of swept tubes along all tracks."""
    if radius_mm <= 0.0:
        return None

    polys: list[np.ndarray] = []
    if polylines_override is not None:
        polys = [np.asarray(p, dtype=np.float64).reshape(-1, 3) for p in polylines_override if len(p) >= 2]
    else:
        for track in tracks:
            pts_raw = track.get("extended_points") or track.get("points") or []
            if len(pts_raw) >= 2:
                polys.append(np.asarray(pts_raw, dtype=np.float64).reshape(-1, 3))

    if not polys:
        return None

    track_manifolds: list[m3d.Manifold] = []
    for pts in polys:
        rod = _build_rod_manifold(pts, radius_mm=radius_mm, segments=segments, cap_spheres=False)
        if rod is not None:
            track_manifolds.append(rod)

    if not track_manifolds:
        return None
    if len(track_manifolds) == 1:
        return track_manifolds[0]
    return m3d.Manifold.batch_boolean(track_manifolds, m3d.OpType.Add)


def _prune_tiny_debris(m: m3d.Manifold, min_fraction: float = 0.02) -> m3d.Manifold:
    """Remove tiny disconnected boolean slivers while preserving main solid body."""
    if m.is_empty():
        return m
    parts = m.decompose()
    if len(parts) <= 1:
        return m
    vols = [abs(p.volume()) for p in parts]
    max_v = max(vols)
    if max_v <= 0.0:
        return m
    kept = [p for p, v in zip(parts, vols) if v >= max_v * min_fraction]
    if not kept:
        kept = [parts[int(np.argmax(vols))]]
    if len(kept) == 1:
        return kept[0]
    return m3d.Manifold.batch_boolean(kept, m3d.OpType.Add)


def _extract_padded_local_grid(
    bolus_mask_zyx: np.ndarray,
    skin_sdf_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    pad_mm: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Extract a local grid around bolus guaranteed to have >= pad_mm margin on all 6 sides."""
    bolus = np.asarray(bolus_mask_zyx, dtype=bool)
    sdf = np.asarray(skin_sdf_zyx, dtype=np.float32)
    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)

    bz, by, bx = np.nonzero(bolus)
    nz, ny, nx = bolus.shape
    pz = int(np.ceil(pad_mm / float(spacing[2])))
    py = int(np.ceil(pad_mm / float(spacing[1])))
    px = int(np.ceil(pad_mm / float(spacing[0])))

    rz0, rz1 = int(bz.min()) - pz, int(bz.max()) + 1 + pz
    ry0, ry1 = int(by.min()) - py, int(by.max()) + 1 + py
    rx0, rx1 = int(bx.min()) - px, int(bx.max()) + 1 + px

    # Slice within original grid bounds first
    cz0, cz1 = max(0, rz0), min(nz, rz1)
    cy0, cy1 = max(0, ry0), min(ny, ry1)
    cx0, cx1 = max(0, rx0), min(nx, rx1)

    sub_bolus = bolus[cz0:cz1, cy0:cy1, cx0:cx1]
    sub_sdf = sdf[cz0:cz1, cy0:cy1, cx0:cx1]

    # Extra padding needed if the requested margin extends past original grid boundary
    pad_z = (max(0, -rz0), max(0, rz1 - nz))
    pad_y = (max(0, -ry0), max(0, ry1 - ny))
    pad_x = (max(0, -rx0), max(0, rx1 - nx))

    if any(p > 0 for pair in (pad_z, pad_y, pad_x) for p in pair):
        sub_bolus = np.pad(
            sub_bolus,
            (pad_z, pad_y, pad_x),
            mode="constant",
            constant_values=False,
        )
        sub_sdf = np.pad(
            sub_sdf,
            (pad_z, pad_y, pad_x),
            mode="edge",
        )

    sub_origin = origin + np.array([rx0, ry0, rz0], dtype=np.float64) * spacing
    return sub_bolus, sub_sdf, sub_origin


def _select_farthest_points(
    candidates: np.ndarray,
    k: int = 4,
    min_sep_mm: float = 4.0,
) -> np.ndarray:
    """Greedily pick k well-separated 3D points via farthest-point sampling."""
    if len(candidates) <= k:
        return candidates
    centroid = candidates.mean(axis=0)
    first = int(np.argmax(np.linalg.norm(candidates - centroid, axis=1)))
    chosen = [first]
    min_dists = np.linalg.norm(candidates - candidates[first], axis=1)
    for _ in range(1, k):
        nxt = int(np.argmax(min_dists))
        if min_dists[nxt] < min_sep_mm:
            break
        chosen.append(nxt)
        d_new = np.linalg.norm(candidates - candidates[nxt], axis=1)
        min_dists = np.minimum(min_dists, d_new)
    return candidates[chosen]


def _perp_dist_to_ray(pts: np.ndarray, origin_pt: np.ndarray, unit_dir: np.ndarray) -> np.ndarray:
    """Perpendicular distance from each point in `pts` (N,3) to line through `origin_pt` along `unit_dir`."""
    rel = pts - origin_pt[None, :]
    proj = (rel @ unit_dir)[:, None] * unit_dir[None, :]
    return np.linalg.norm(rel - proj, axis=1)


def _is_pin_enclosed(
    pc: np.ndarray,
    normal: np.ndarray,
    eff_pin_r: float,
    sock_h: float,
    sock_r_low: float,
    sock_r_top: float,
    outer_mask: np.ndarray,
    outer_inner_dist: np.ndarray,
    sub_bolus: np.ndarray,
    split_field: np.ndarray,
    sub_origin: np.ndarray,
    spacing: np.ndarray,
) -> bool:
    """Verify a locating nub and its loose blind socket stay strictly enclosed inside the flange."""
    nz, ny, nx = outer_mask.shape
    ref = (
        np.array([1.0, 0.0, 0.0], dtype=np.float64)
        if abs(float(normal[0])) < 0.9
        else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    )
    t1 = ref - float(np.dot(ref, normal)) * normal
    t1 /= max(float(np.linalg.norm(t1)), 1e-8)
    t2 = np.cross(normal, t1)
    t2 /= max(float(np.linalg.norm(t2)), 1e-8)

    angles = np.linspace(0.0, 2.0 * np.pi, 6, endpoint=False)
    ring_dirs = [np.cos(a) * t1 + np.sin(a) * t2 for a in angles]

    def _to_ijk(pt: np.ndarray) -> Optional[tuple[int, int, int]]:
        ijk = np.rint((pt - sub_origin) / spacing).astype(int)
        ix, iy, iz = int(ijk[0]), int(ijk[1]), int(ijk[2])
        if 0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz:
            return (iz, iy, ix)
        return None

    def _in_flange_solid(pt: np.ndarray) -> Optional[tuple[int, int, int]]:
        idx = _to_ijk(pt)
        if idx is None:
            return None
        iz, iy, ix = idx
        if not bool(outer_mask[iz, iy, ix]) or bool(sub_bolus[iz, iy, ix]):
            return None
        return idx

    # 1. Seam ring stays inside outer flange and outside bolus cavity
    r_seam_chk = sock_r_low + 0.3
    for rd in ring_dirs:
        if _in_flange_solid(pc + r_seam_chk * rd) is None:
            return False

    # 2. Blind socket roof (Part B side) stays inside outer wall with >= 0.6 mm cover
    roof_center = pc + (sock_h + 0.5) * normal
    rc_idx = _in_flange_solid(roof_center)
    if rc_idx is None:
        return False
    if float(split_field[rc_idx]) <= 0.2 or float(outer_inner_dist[rc_idx]) < 0.6:
        return False

    # 3. Socket top ring at true socket height stays inside flange solid on Part B side
    top_center = pc + sock_h * normal
    r_top_chk = sock_r_top + 0.2
    for rd in ring_dirs:
        idx = _in_flange_solid(top_center + r_top_chk * rd)
        if idx is None or float(split_field[idx]) <= 0.1:
            return False

    # 4. Pin root (Part A side) stays anchored strictly inside Part A flange
    root_center = pc - 1.4 * normal
    rt_idx = _in_flange_solid(root_center)
    if rt_idx is None or float(split_field[rt_idx]) >= 0.0:
        return False

    for rd in ring_dirs:
        idx = _in_flange_solid(root_center + (eff_pin_r * 0.9) * rd)
        if idx is None:
            return False

    return True


def generate_negative_mold(
    bolus_mesh: trimesh.Trimesh,
    bolus_mask_zyx: np.ndarray,
    skin_sdf_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    tracks: list[dict[str, Any]],
    mean_normal: np.ndarray | list[float],
    config: Any,
) -> dict[str, Any]:
    """Generate watertight Part A (base), Part B (lid), and Positive Bolus with lumens."""
    wall_thickness_mm = float(_cfg_get(config, "wall_thickness_mm", 5.0))
    split_mode = str(_cfg_get(config, "split_mode", "clamshell")).lower()
    split_depth_mm = float(_cfg_get(config, "split_depth_mm", 5.0))
    catheter_od_mm = float(_cfg_get(config, "catheter_od_mm", 2.0))
    guide_clearance_mm = float(_cfg_get(config, "guide_clearance_mm", 0.6))
    pour_diameter_mm = float(_cfg_get(config, "pour_diameter_mm", 10.0))
    vent_diameter_mm = float(_cfg_get(config, "vent_diameter_mm", 3.0))
    include_alignment_pins = bool(_cfg_get(config, "include_alignment_pins", True))
    pin_diameter_mm = float(_cfg_get(config, "pin_diameter_mm", 4.0))
    pin_clearance_mm = float(_cfg_get(config, "pin_clearance_mm", 0.45))
    flange_width_mm = float(_cfg_get(config, "flange_width_mm", 8.0))
    include_tubing_cores = bool(_cfg_get(config, "include_tubing_cores", False))
    core_pull_tab_length_mm = float(_cfg_get(config, "core_pull_tab_length_mm", 8.0))

    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)
    sampling_zyx = (float(spacing[2]), float(spacing[1]), float(spacing[0]))

    normal = np.asarray(mean_normal, dtype=np.float64).reshape(3)
    n_len = float(np.linalg.norm(normal))
    normal = normal / n_len if n_len > 1e-8 else np.array([0.0, 0.0, 1.0], dtype=np.float64)

    # 1. Convert positive bolus mesh to Manifold3D
    m_bolus = trimesh_to_manifold(bolus_mesh)
    if m_bolus.is_empty():
        raise ValueError("Bolus mesh could not be converted to a valid manifold.")
    bolus_cavity_vol_ml = abs(float(m_bolus.volume())) / 1000.0

    # 2. Build swept watertight catheter tube manifold for positive bolus lumens
    r_bolus = 0.5 * (catheter_od_mm + 0.5 * guide_clearance_mm)
    r_guide = 0.5 * (catheter_od_mm + guide_clearance_mm)
    t_bolus = _build_tubes_manifold(tracks, radius_mm=r_bolus, segments=14)

    # Positive bolus with channels
    m_positive = (m_bolus - t_bolus) if t_bolus is not None else m_bolus

    # 3. Build padded local voxel grid for outer mold shell + clamping flange
    pad_mm = wall_thickness_mm + flange_width_mm + 10.0
    sub_bolus, sub_sdf, sub_origin = _extract_padded_local_grid(
        bolus_mask_zyx=bolus_mask_zyx,
        skin_sdf_zyx=skin_sdf_zyx,
        origin_xyz=origin,
        spacing_xyz=spacing,
        pad_mm=pad_mm,
    )

    bolus_dist = distance_transform_edt(~sub_bolus, sampling=sampling_zyx).astype(np.float32)

    # Determine split origin (for flat mode) and safe split depth (for clamshell mode)
    bz, by, bx = np.nonzero(sub_bolus)
    bolus_vox_xyz = sub_origin + np.column_stack([bx, by, bz]).astype(np.float64) * spacing
    bolus_centroid = bolus_vox_xyz.mean(axis=0)

    track_mids: list[np.ndarray] = []
    all_track_pts_list: list[np.ndarray] = []
    for t in tracks:
        pts_t = t.get("points") or []
        ext_t = t.get("extended_points") or pts_t
        if pts_t:
            arr = np.asarray(pts_t, dtype=np.float64).reshape(-1, 3)
            track_mids.append(arr[len(arr) // 2])
        if ext_t:
            all_track_pts_list.append(np.asarray(ext_t, dtype=np.float64).reshape(-1, 3))

    split_origin = (
        np.mean(track_mids, axis=0) if track_mids else bolus_centroid.copy()
    )
    all_track_pts = (
        np.vstack(all_track_pts_list) if all_track_pts_list else np.empty((0, 3), dtype=np.float64)
    )

    bolus_sdf_vals = sub_sdf[sub_bolus]
    sdf_lo = float(np.percentile(bolus_sdf_vals, 5))
    sdf_hi = float(np.percentile(bolus_sdf_vals, 95))
    eff_split_depth = float(
        np.clip(split_depth_mm, sdf_lo + 1.0, max(sdf_lo + 1.5, sdf_hi - 1.0))
    )

    # Split scalar field on the local grid (0 on the parting seam)
    flange_half_h = max(3.0, min(5.0, wall_thickness_mm * 0.7))
    if split_mode == "flat":
        nz_s, ny_s, nx_s = sub_bolus.shape
        x_coords = sub_origin[0] + np.arange(nx_s, dtype=np.float32) * float(spacing[0])
        y_coords = sub_origin[1] + np.arange(ny_s, dtype=np.float32) * float(spacing[1])
        z_coords = sub_origin[2] + np.arange(nz_s, dtype=np.float32) * float(spacing[2])
        split_field = (
            (x_coords[None, None, :] - float(split_origin[0])) * float(normal[0])
            + (y_coords[None, :, None] - float(split_origin[1])) * float(normal[1])
            + (z_coords[:, None, None] - float(split_origin[2])) * float(normal[2])
        ).astype(np.float32)
    else:
        split_field = (sub_sdf - float(eff_split_depth)).astype(np.float32)

    core_shell = bolus_dist <= float(wall_thickness_mm)
    flange_mask = (
        (bolus_dist <= float(wall_thickness_mm + flange_width_mm))
        & (np.abs(split_field) <= float(flange_half_h))
    )
    outer_mask = core_shell | flange_mask
    conn6 = generate_binary_structure(3, 1)
    outer_mask = binary_closing(outer_mask, structure=conn6, iterations=1)

    outer_mesh = mask_to_mesh(
        outer_mask,
        origin_xyz=sub_origin,
        spacing_xyz=spacing,
        smooth_iters=8,
    )
    m_outer = trimesh_to_manifold(outer_mesh)
    m_shell = m_outer - m_bolus

    # 4. Split shell into Part A (patient-side base) & Part B (outer-side lid)
    if split_mode == "flat":
        offset = float(np.dot(split_origin, normal))
        m_part_b, m_part_a = m_shell.split_by_plane(normal.tolist(), offset)
        if m_part_a.is_empty() or m_part_b.is_empty():
            # Fallback to bounding-box midpoint split
            bb = m_shell.bounding_box()
            mid_bb = 0.5 * (np.array(bb[:3]) + np.array(bb[3:]))
            m_part_b, m_part_a = m_shell.split_by_plane(
                normal.tolist(), float(np.dot(mid_bb, normal))
            )
    else:
        inner_half_mesh = sdf_to_mesh(
            sub_sdf,
            origin_xyz=sub_origin,
            spacing_xyz=spacing,
            level=eff_split_depth,
            smooth_iters=6,
        )
        m_inner_half = trimesh_to_manifold(inner_half_mesh)
        m_part_a = m_shell ^ m_inner_half
        m_part_b = m_shell - m_inner_half

    # Compute pour spout & air vent centers BEFORE alignment nubs so nubs keep clear of all ports
    proj_n = bolus_vox_xyz @ normal
    top_thresh = float(np.percentile(proj_n, 94))
    top_pts = bolus_vox_xyz[proj_n >= top_thresh]
    pour_center = top_pts.mean(axis=0) if len(top_pts) > 0 else bolus_centroid.copy()

    # Build orthonormal tangent vector e1 to place opposite perimeter air vents
    ref = (
        np.array([1.0, 0.0, 0.0], dtype=np.float64)
        if abs(float(normal[0])) < 0.9
        else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    )
    e1 = ref - float(np.dot(ref, normal)) * normal
    e1 /= float(np.linalg.norm(e1))
    proj_e1 = (bolus_vox_xyz - bolus_centroid) @ e1

    min_vent_pour_clear = 0.5 * pour_diameter_mm + 0.5 * vent_diameter_mm + 4.0
    lo_band = bolus_vox_xyz[proj_e1 <= float(np.percentile(proj_e1, 15))]
    hi_band = bolus_vox_xyz[proj_e1 >= float(np.percentile(proj_e1, 85))]
    vent_centers: list[np.ndarray] = []
    for band in (lo_band, hi_band):
        if len(band) == 0:
            continue
        clear_band = band[_perp_dist_to_ray(band, pour_center, normal) >= min_vent_pour_clear]
        if len(clear_band) > 0:
            vent_centers.append(clear_band[int(np.argmax(clear_band @ normal))])

    # 5. Low-profile, loose-fit alignment nubs on Part A & blind sockets in Part B
    pins_added = 0
    eff_pin_r = min(0.5 * pin_diameter_mm, max(1.0, 0.28 * flange_width_mm))
    pin_r_top = eff_pin_r * 0.65
    pin_h = min(2.2, max(1.4, flange_half_h * 0.52))
    sock_r_low = eff_pin_r + pin_clearance_mm
    sock_r_top = pin_r_top + pin_clearance_mm
    sock_h = pin_h + 0.5

    if include_alignment_pins and flange_width_mm >= 4.0:
        outer_inner_dist = distance_transform_edt(
            outer_mask, sampling=sampling_zyx
        ).astype(np.float32)

        inner_margin = float(wall_thickness_mm) + sock_r_low + 0.8
        outer_margin = float(wall_thickness_mm + flange_width_mm) - (sock_r_low + 1.0)
        if outer_margin <= inner_margin:
            inner_margin = float(wall_thickness_mm + 0.35 * flange_width_mm)
            outer_margin = float(wall_thickness_mm + 0.65 * flange_width_mm)

        seam_band = (
            (np.abs(split_field) <= 0.6)
            & (bolus_dist >= inner_margin)
            & (bolus_dist <= outer_margin)
        )
        sz, sy, sx = np.nonzero(seam_band)
        if len(sz) > 0:
            # Subsample candidates for fast clearance & containment checks
            if len(sz) > 3000:
                step = max(1, len(sz) // 3000)
                sz, sy, sx = sz[::step], sy[::step], sx[::step]
            cand_xyz = sub_origin + np.column_stack([sx, sy, sz]).astype(np.float64) * spacing

            # (a) Keep candidates clear of all catheter tracks
            if len(all_track_pts) > 0:
                min_clear = max(6.0, 2.0 * sock_r_low + catheter_od_mm + 1.5)
                keep_c = np.ones(len(cand_xyz), dtype=bool)
                for i_chunk in range(0, len(cand_xyz), 512):
                    chunk = cand_xyz[i_chunk : i_chunk + 512]
                    d2 = np.sum(
                        (chunk[:, None, :] - all_track_pts[None, :, :]) ** 2, axis=2
                    )
                    keep_c[i_chunk : i_chunk + 512] = np.min(d2, axis=1) >= (min_clear ** 2)
                cand_xyz = cand_xyz[keep_c]

            # (b) Keep candidates clear of pour spout & air vent cylinders along `normal`
            if len(cand_xyz) > 0:
                keep_ports = (
                    _perp_dist_to_ray(cand_xyz, pour_center, normal)
                    >= (0.5 * pour_diameter_mm + sock_r_low + 4.0)
                )
                for vc in vent_centers:
                    keep_ports &= (
                        _perp_dist_to_ray(cand_xyz, vc, normal)
                        >= (0.5 * vent_diameter_mm + sock_r_low + 4.0)
                    )
                cand_xyz = cand_xyz[keep_ports]

            # (c) 3D blind-socket & flange enclosure check
            if len(cand_xyz) > 0:
                valid_cands = [
                    pc
                    for pc in cand_xyz
                    if _is_pin_enclosed(
                        pc=pc,
                        normal=normal,
                        eff_pin_r=eff_pin_r,
                        sock_h=sock_h,
                        sock_r_low=sock_r_low,
                        sock_r_top=sock_r_top,
                        outer_mask=outer_mask,
                        outer_inner_dist=outer_inner_dist,
                        sub_bolus=sub_bolus,
                        split_field=split_field,
                        sub_origin=sub_origin,
                        spacing=spacing,
                    )
                ]
                cand_xyz = (
                    np.asarray(valid_cands, dtype=np.float64)
                    if valid_cands
                    else np.empty((0, 3), dtype=np.float64)
                )

            # (d) Select up to 4 well-separated locating nubs
            if len(cand_xyz) > 0:
                min_pin_sep = max(4.0, 2.0 * sock_r_low + 4.0)
                pin_centers = _select_farthest_points(cand_xyz, k=4, min_sep_mm=min_pin_sep)
                pin_prims: list[m3d.Manifold] = []
                socket_prims: list[m3d.Manifold] = []
                for pc in pin_centers:
                    p_pin = _oriented_cylinder(
                        pc - 1.4 * normal,
                        pc + pin_h * normal,
                        radius_low=eff_pin_r,
                        radius_high=pin_r_top,
                        segments=18,
                    )
                    p_sock = _oriented_cylinder(
                        pc - 1.6 * normal,
                        pc + sock_h * normal,
                        radius_low=sock_r_low,
                        radius_high=sock_r_top,
                        segments=18,
                    )
                    if p_pin is not None and p_sock is not None:
                        pin_prims.append(p_pin)
                        socket_prims.append(p_sock)
                if pin_prims:
                    pins_union = m3d.Manifold.batch_boolean(pin_prims, m3d.OpType.Add)
                    # Final safeguard: keep pins strictly inside the smoothed outer mold envelope
                    pins_union = pins_union ^ m_outer
                    socks_union = m3d.Manifold.batch_boolean(socket_prims, m3d.OpType.Add)
                    m_part_a = m_part_a + pins_union
                    m_part_b = m_part_b - socks_union
                    pins_added = len(pin_prims)

    # 6. Apex-split rigid PLA pull-out tubing cores & matching catheter guide holes
    cores_info: Optional[dict[str, Any]] = None
    guide_polylines: Optional[list[np.ndarray]] = None
    if include_tubing_cores and tracks:
        cores_info = _build_apex_split_tubing_cores(
            tracks=tracks,
            outer_mask_zyx=outer_mask,
            sub_origin=sub_origin,
            spacing=spacing,
            normal=normal,
            core_radius_mm=0.5 * catheter_od_mm,
            pull_tab_length_mm=core_pull_tab_length_mm,
            split_clearance_mm=0.06,
            segments=16,
        )
        guide_polylines = cores_info.get("guide_polylines") or None

    t_guides = _build_tubes_manifold(
        tracks,
        radius_mm=r_guide,
        segments=14,
        polylines_override=guide_polylines,
    )
    if t_guides is not None:
        m_part_a = m_part_a - t_guides
        m_part_b = m_part_b - t_guides

    # 7. Pierce pour spout & air vents through Part B into the bolus cavity
    pierce_len = wall_thickness_mm + flange_width_mm + 30.0
    port_prims: list[m3d.Manifold] = []

    pour_cyl = _oriented_cylinder(
        pour_center - 2.5 * normal,
        pour_center + pierce_len * normal,
        radius_low=0.5 * pour_diameter_mm,
        radius_high=0.5 * pour_diameter_mm,
        segments=24,
    )
    if pour_cyl is not None:
        port_prims.append(pour_cyl)

    for vc in vent_centers:
        vent_cyl = _oriented_cylinder(
            vc - 2.5 * normal,
            vc + pierce_len * normal,
            radius_low=0.5 * vent_diameter_mm,
            radius_high=0.5 * vent_diameter_mm,
            segments=16,
        )
        if vent_cyl is not None:
            port_prims.append(vent_cyl)

    if port_prims:
        ports_union = m3d.Manifold.batch_boolean(port_prims, m3d.OpType.Add)
        m_part_b = m_part_b - ports_union

    # Clean any microscopic stray slivers from boolean operations
    m_part_a = _prune_tiny_debris(m_part_a)
    m_part_b = _prune_tiny_debris(m_part_b)
    m_positive = _prune_tiny_debris(m_positive)

    # 8. Convert back to Trimesh and verify watertightness
    part_a_mesh = manifold_to_trimesh(m_part_a)
    part_b_mesh = manifold_to_trimesh(m_part_b)
    positive_mesh = manifold_to_trimesh(m_positive)

    cores_entry_mesh: Optional[trimesh.Trimesh] = None
    cores_exit_mesh: Optional[trimesh.Trimesh] = None
    if cores_info is not None:
        if cores_info.get("entry_manifold") is not None:
            cores_entry_mesh = manifold_to_trimesh(cores_info["entry_manifold"])
        if cores_info.get("exit_manifold") is not None:
            cores_exit_mesh = manifold_to_trimesh(cores_info["exit_manifold"])

    cores_watertight = True
    if cores_entry_mesh is not None:
        cores_watertight = cores_watertight and len(cores_entry_mesh.faces) > 0 and cores_entry_mesh.is_watertight
    if cores_exit_mesh is not None:
        cores_watertight = cores_watertight and len(cores_exit_mesh.faces) > 0 and cores_exit_mesh.is_watertight

    all_watertight = bool(
        len(part_a_mesh.faces) > 0
        and len(part_b_mesh.faces) > 0
        and len(positive_mesh.faces) > 0
        and part_a_mesh.is_watertight
        and part_b_mesh.is_watertight
        and positive_mesh.is_watertight
        and cores_watertight
    )

    stats: dict[str, Any] = {
        "split_mode": split_mode,
        "split_depth_mm": round(eff_split_depth, 2),
        "wall_thickness_mm": round(wall_thickness_mm, 2),
        "flange_width_mm": round(flange_width_mm, 2),
        "part_a_volume_ml": round(abs(float(part_a_mesh.volume)) / 1000.0, 3) if len(part_a_mesh.faces) else 0.0,
        "part_b_volume_ml": round(abs(float(part_b_mesh.volume)) / 1000.0, 3) if len(part_b_mesh.faces) else 0.0,
        "positive_bolus_volume_ml": round(abs(float(positive_mesh.volume)) / 1000.0, 3) if len(positive_mesh.faces) else 0.0,
        "tubing_cores_entry_volume_ml": (
            round(abs(float(cores_entry_mesh.volume)) / 1000.0, 3)
            if cores_entry_mesh is not None and len(cores_entry_mesh.faces)
            else 0.0
        ),
        "tubing_cores_exit_volume_ml": (
            round(abs(float(cores_exit_mesh.volume)) / 1000.0, 3)
            if cores_exit_mesh is not None and len(cores_exit_mesh.faces)
            else 0.0
        ),
        "include_tubing_cores": bool(include_tubing_cores and cores_entry_mesh is not None),
        "core_diameter_mm": round(catheter_od_mm, 2),
        "core_pull_tab_length_mm": round(core_pull_tab_length_mm, 2),
        "core_max_full_bend_deg": float(cores_info["max_full_bend_deg"]) if cores_info else 0.0,
        "core_max_half_bend_deg": float(cores_info["max_half_bend_deg"]) if cores_info else 0.0,
        "core_mean_half_bend_deg": float(cores_info["mean_half_bend_deg"]) if cores_info else 0.0,
        "bolus_cavity_volume_ml": round(bolus_cavity_vol_ml, 3),
        "alignment_pins_count": int(pins_added),
        "pin_clearance_mm": round(pin_clearance_mm, 2),
        "pin_height_mm": round(pin_h, 2),
        "vent_count": int(len(vent_centers)),
        "channel_count": int(len(tracks)),
        "guide_hole_diameter_mm": round(catheter_od_mm + guide_clearance_mm, 2),
        "pour_diameter_mm": round(pour_diameter_mm, 2),
        "vent_diameter_mm": round(vent_diameter_mm, 2),
        "all_watertight": all_watertight,
    }

    explode_dir = np.round(normal, 5).tolist()
    core_entry_explode_dir = (
        cores_info["entry_explode_direction"] if cores_info else [-1.0, 0.0, 0.0]
    )
    core_exit_explode_dir = (
        cores_info["exit_explode_direction"] if cores_info else [1.0, 0.0, 0.0]
    )

    return {
        "part_a": part_a_mesh,
        "part_b": part_b_mesh,
        "positive_bolus": positive_mesh,
        "tubing_cores_entry": cores_entry_mesh,
        "tubing_cores_exit": cores_exit_mesh,
        "part_a_mesh": part_a_mesh,
        "part_b_mesh": part_b_mesh,
        "positive_bolus_mesh": positive_mesh,
        "explode_direction": explode_dir,
        "core_entry_explode_direction": core_entry_explode_dir,
        "core_exit_explode_direction": core_exit_explode_dir,
        "bolus_cavity_volume_ml": round(bolus_cavity_vol_ml, 3),
        "all_watertight": all_watertight,
        "stats": stats,
    }


def export_stl_bytes(mesh: trimesh.Trimesh) -> bytes:
    """Export a Trimesh to binary STL bytes."""
    if mesh is None or len(mesh.faces) == 0:
        raise ValueError("Cannot export empty mesh to STL.")
    data = mesh.export(file_type="stl")
    return data if isinstance(data, bytes) else data.encode("utf-8")


def export_3mf_bytes(meshes_dict: Mapping[str, trimesh.Trimesh]) -> bytes:
    """Export a multi-body assembly of named Trimesh parts to 3MF bytes."""
    scene = trimesh.Scene()
    for name, mesh in meshes_dict.items():
        if mesh is not None and len(mesh.faces) > 0:
            scene.add_geometry(mesh, node_name=str(name), geom_name=str(name))
    if len(scene.geometry) == 0:
        raise ValueError("Cannot export empty assembly to 3MF.")
    data = scene.export(file_type="3mf")
    return data if isinstance(data, bytes) else data.encode("utf-8")


def export_zip_bundle(
    part_a: trimesh.Trimesh,
    part_b: trimesh.Trimesh,
    positive: trimesh.Trimesh,
    summary: Mapping[str, Any],
    tubing_cores_entry: Optional[trimesh.Trimesh] = None,
    tubing_cores_exit: Optional[trimesh.Trimesh] = None,
) -> bytes:
    """Package all STL parts, 3MF assembly, JSON QA summary, and fabrication guide into a ZIP."""
    buf = io.BytesIO()
    stl_a = export_stl_bytes(part_a)
    stl_b = export_stl_bytes(part_b)
    stl_pos = export_stl_bytes(positive)

    asm_parts: dict[str, trimesh.Trimesh] = {
        "Part_A_Patient_Base": part_a,
        "Part_B_Outer_Lid": part_b,
        "Positive_Bolus": positive,
    }
    stl_cores_entry: Optional[bytes] = None
    stl_cores_exit: Optional[bytes] = None
    if tubing_cores_entry is not None and len(tubing_cores_entry.faces) > 0:
        stl_cores_entry = export_stl_bytes(tubing_cores_entry)
        asm_parts["Tubing_Cores_Entry"] = tubing_cores_entry
    if tubing_cores_exit is not None and len(tubing_cores_exit.faces) > 0:
        stl_cores_exit = export_stl_bytes(tubing_cores_exit)
        asm_parts["Tubing_Cores_Exit"] = tubing_cores_exit

    asm_3mf = export_3mf_bytes(asm_parts)

    core_lines = ""
    if stl_cores_entry is not None or stl_cores_exit is not None:
        core_lines = (
            "  - tubing_cores_entry.stl  : Optional apex-split PLA cores (Entry side)\n"
            "  - tubing_cores_exit.stl   : Optional apex-split PLA cores (Exit side)\n"
        )

    guide_text = (
        "BrachyMold — HDR Surface Mold Fabrication Guide\n"
        "======================================================\n\n"
        "DISCLAIMER: Research & educational planning software. Not FDA/CE cleared\n"
        "for clinical use. Always verify dimensions, catheter patency, and CT-based\n"
        "dosimetry (e.g. Oncentra Brachy) prior to any phantom or clinical study.\n\n"
        "Included Files:\n"
        "  - part_a_base.stl         : Patient-side base mold (catheter grooves + alignment nubs)\n"
        "  - part_b_lid.stl          : Outer lid mold (pour spout & air vents)\n"
        + core_lines
        + "  - positive_bolus.stl      : Direct-print positive bolus with catheter channels\n"
        "  - mold_assembly.3mf       : Multi-body assembly for slicer inspection\n"
        "  - fabrication_summary.json: Quantitative geometry & catheter QA summary\n\n"
        "Recommended Casting Workflow (Real 6F Flexible Catheters + Ecoflex):\n"
        "  1. 3D print Part A and Part B in rigid PLA/PETG (0.15-0.20 mm layer height,\n"
        "     >= 3 perimeters, supports on exterior only).\n"
        "  2. Lightly coat interior cavity surfaces with silicone mold release.\n"
        "  3. Lay clinical 6F flexible catheters across Part A so they rest inside\n"
        "     the angled start and end guide grooves along the parting seam.\n"
        "     (The default +0.6 mm total diameter clearance helps absorb FDM printer\n"
        "     shrinkage/elephant's foot so catheters seat smoothly.)\n"
        "  4. Cover Part A with Part B over the loose alignment nubs and clamp the\n"
        "     edges lightly with binder clips. Seal around each catheter exit on the\n"
        "     OUTSIDE of the mold with painter's tape, clay, or putty to stop leaks.\n"
        "  5. Mix & degas Ecoflex (e.g. 00-30 / 10A) matching bolus_cavity_volume_ml\n"
        "     + 15% reserve. Pour slowly into the top spout until silicone emerges\n"
        "     bubble-free from both air vents.\n"
        "  6. Cure per datasheet, open the mold, run an afterloader check-cable /\n"
        "     dummy-wire pass test, and acquire a planning CT with the patient for\n"
        "     final catheter reconstruction in Oncentra Brachy.\n"
    )

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("part_a_base.stl", stl_a)
        zf.writestr("part_b_lid.stl", stl_b)
        if stl_cores_entry is not None:
            zf.writestr("tubing_cores_entry.stl", stl_cores_entry)
        if stl_cores_exit is not None:
            zf.writestr("tubing_cores_exit.stl", stl_cores_exit)
        zf.writestr("positive_bolus.stl", stl_pos)
        zf.writestr("mold_assembly.3mf", asm_3mf)
        zf.writestr(
            "fabrication_summary.json",
            json.dumps(dict(summary), indent=2, default=str),
        )
        zf.writestr("PRINTING_GUIDE.txt", guide_text)

    return buf.getvalue()
