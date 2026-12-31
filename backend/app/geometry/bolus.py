"""Conformal surface bolus generation and Eclipse bolus reconstruction.

Uses exact 3D Euclidean Distance Transforms (EDT) to build a sub-voxel-accurate
signed distance field (SDF) from the patient body skin surface and extrude a
uniform-thickness conformal bolus patch over the target region.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

import numpy as np
from scipy.ndimage import (
    binary_closing,
    binary_dilation,
    binary_erosion,
    distance_transform_edt,
    generate_binary_structure,
    label,
)

from app.geometry.mesh_utils import mask_to_mesh


def _combine_oar_masks(
    oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]],
    shape: tuple[int, int, int],
) -> Optional[np.ndarray]:
    """Combine optional OAR masks (dict or iterable of arrays) into a single bool union."""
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


def compute_skin_sdf(
    body_mask_zyx: np.ndarray,
    spacing_xyz: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute signed distance field (mm) from the patient skin surface.

    Convention:
    - skin_sdf_zyx > 0 in air (outside body), <= 0 inside body.
    - Half-voxel offset aligns the 0.0 mm iso-surface with the physical skin
      interface produced by marching cubes at level=0.5, so skin_sdf == d
      sits at exact physical standoff distance d mm from the skin mesh.
    - nearest_body_indices has shape (3, nz, ny, nx) giving (iz, iy, ix) of the
      closest body voxel for every grid point.
    """
    body = np.asarray(body_mask_zyx, dtype=bool)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)  # [dx, dy, dz]
    sampling_zyx = (float(spacing[2]), float(spacing[1]), float(spacing[0]))

    dist_out, nearest_body_indices = distance_transform_edt(
        ~body,
        sampling=sampling_zyx,
        return_indices=True,
    )
    dist_in = distance_transform_edt(body, sampling=sampling_zyx)

    # Align zero-crossing to the exact half-voxel boundary between body and air
    half_step = 0.5 * float(np.cbrt(spacing[0] * spacing[1] * spacing[2]))
    skin_sdf_zyx = np.where(
        body,
        -(dist_in - half_step),
        dist_out - half_step,
    ).astype(np.float32)

    return skin_sdf_zyx, nearest_body_indices


def _keep_largest_component(mask_zyx: np.ndarray) -> np.ndarray:
    """Keep only the largest 26-connected foreground component of a binary mask."""
    if not np.any(mask_zyx):
        return mask_zyx
    struct = np.ones((3, 3, 3), dtype=bool)
    labeled, num = label(mask_zyx, structure=struct)
    if num <= 1:
        return mask_zyx
    counts = np.bincount(labeled.ravel())
    counts[0] = 0
    largest_id = int(np.argmax(counts))
    return labeled == largest_id


def generate_conformal_bolus(
    body_mask_zyx: np.ndarray,
    target_mask_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    thickness_mm: float = 10.0,
    lateral_margin_mm: float = 15.0,
    smooth_iters: int = 10,
    oar_masks_zyx: Optional[Mapping[str, np.ndarray] | Iterable[np.ndarray]] = None,
    oar_exclusion_mm: float = 0.0,
) -> dict[str, Any]:
    """Generate a uniform-thickness conformal surface bolus over the target ROI."""
    body = np.asarray(body_mask_zyx, dtype=bool)
    target = np.asarray(target_mask_zyx, dtype=bool)
    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)
    sampling_zyx = (float(spacing[2]), float(spacing[1]), float(spacing[0]))

    if not np.any(body):
        raise ValueError("Body mask is empty; cannot compute skin surface.")
    if not np.any(target):
        raise ValueError("Target mask is empty; cannot project bolus footprint.")

    skin_sdf_zyx, nearest_body_indices = compute_skin_sdf(body, spacing)

    # Identify outer skin surface voxels (6-connected boundary of body mask)
    conn6 = generate_binary_structure(3, 1)
    body_surface = body & ~binary_erosion(body, structure=conn6, border_value=0)
    if not np.any(body_surface):
        body_surface = body.copy()

    # Project every target voxel onto its nearest body surface voxel
    _, nearest_surf_idx = distance_transform_edt(
        ~body_surface,
        sampling=sampling_zyx,
        return_indices=True,
    )
    tz, ty, tx = np.nonzero(target)
    sz = nearest_surf_idx[0, tz, ty, tx]
    sy = nearest_surf_idx[1, tz, ty, tx]
    sx = nearest_surf_idx[2, tz, ty, tx]

    seed_skin_patch = np.zeros_like(body_surface, dtype=bool)
    seed_skin_patch[sz, sy, sx] = True

    # Close any 1-voxel gaps in the projected surface footprint
    seed_skin_patch = binary_dilation(seed_skin_patch, structure=conn6, iterations=1) & body_surface

    # Dilate skin patch along the body surface by lateral_margin_mm using EDT
    if lateral_margin_mm > 0.0:
        dist_to_patch = distance_transform_edt(~seed_skin_patch, sampling=sampling_zyx)
        dilated_skin_patch = body_surface & (dist_to_patch <= float(lateral_margin_mm) + 1e-4)
    else:
        dilated_skin_patch = seed_skin_patch

    # Extrude normally outward along nearest-body-surface mapping
    nearest_in_patch = dilated_skin_patch[
        nearest_body_indices[0],
        nearest_body_indices[1],
        nearest_body_indices[2],
    ]
    bolus_mask = (
        (skin_sdf_zyx > 0.0)
        & (skin_sdf_zyx <= float(thickness_mm))
        & nearest_in_patch
    )

    # Optional OAR exclusion zone
    oar_union = _combine_oar_masks(oar_masks_zyx, body.shape)
    if oar_union is not None and oar_exclusion_mm > 0.0:
        dist_oar = distance_transform_edt(~oar_union, sampling=sampling_zyx)
        bolus_mask = bolus_mask & (dist_oar >= float(oar_exclusion_mm))

    # Light morphological closing to clean jagged lateral borders without intruding into body
    if np.any(bolus_mask):
        bolus_mask = binary_closing(bolus_mask, structure=conn6, iterations=1)
        bolus_mask = bolus_mask & (skin_sdf_zyx > 0.0) & (skin_sdf_zyx <= float(thickness_mm))
        bolus_mask = _keep_largest_component(bolus_mask)

    if not np.any(bolus_mask):
        raise ValueError(
            "Generated bolus mask is empty (check thickness, margin, or OAR exclusion)."
        )

    mesh = mask_to_mesh(
        bolus_mask,
        origin_xyz=origin,
        spacing_xyz=spacing,
        smooth_iters=int(smooth_iters),
    )

    return {
        "mask_zyx": bolus_mask,
        "mesh": mesh,
        "skin_sdf_zyx": skin_sdf_zyx,
        "volume_ml": round(abs(float(mesh.volume)) / 1000.0, 3),
        "surface_area_cm2": round(float(mesh.area) / 100.0, 2),
        "is_watertight": bool(mesh.is_watertight),
    }


def reconstruct_eclipse_bolus(
    bolus_mask_zyx: np.ndarray,
    body_mask_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    smooth_iters: int = 10,
) -> dict[str, Any]:
    """Reconstruct a watertight 3D bolus mesh and skin SDF from an imported Eclipse bolus ROI."""
    body = np.asarray(body_mask_zyx, dtype=bool)
    bolus_mask = np.array(bolus_mask_zyx, dtype=bool, copy=True)
    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)

    if not np.any(body):
        raise ValueError("Body mask is empty; cannot compute skin SDF.")
    if not np.any(bolus_mask):
        raise ValueError("Imported bolus mask is empty.")

    skin_sdf_zyx, _ = compute_skin_sdf(body, spacing)
    rebuilt = rebuild_bolus_from_mask(
        bolus_mask_zyx=bolus_mask,
        origin_xyz=origin,
        spacing_xyz=spacing,
        smooth_iters=smooth_iters,
    )
    rebuilt["skin_sdf_zyx"] = skin_sdf_zyx
    return rebuilt


def rebuild_bolus_from_mask(
    bolus_mask_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    smooth_iters: int = 10,
) -> dict[str, Any]:
    """Rebuild a watertight 3D bolus mesh and summary stats from a 3D binary mask."""
    bolus_mask = np.array(bolus_mask_zyx, dtype=bool, copy=True)
    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)

    if not np.any(bolus_mask):
        raise ValueError("Bolus mask is empty; cannot rebuild bolus mesh.")

    mesh = mask_to_mesh(
        bolus_mask,
        origin_xyz=origin,
        spacing_xyz=spacing,
        smooth_iters=int(smooth_iters),
    )

    return {
        "mask_zyx": bolus_mask,
        "mesh": mesh,
        "volume_ml": round(abs(float(mesh.volume)) / 1000.0, 3),
        "surface_area_cm2": round(float(mesh.area) / 100.0, 2),
        "is_watertight": bool(mesh.is_watertight),
    }


def _densify_uv_points(points_uv: np.ndarray, max_step_px: float = 0.5) -> np.ndarray:
    """Interpolate dense points along consecutive (u, v) polyline segments (step <= max_step_px)."""
    if len(points_uv) == 1:
        return points_uv.copy()

    step = max(0.05, float(max_step_px))
    segments: list[np.ndarray] = [points_uv[0:1]]
    for i in range(len(points_uv) - 1):
        p0 = points_uv[i]
        p1 = points_uv[i + 1]
        dist_px = float(np.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        if dist_px <= 1e-6:
            continue
        n_steps = max(1, int(np.ceil(dist_px / step)))
        ts = np.linspace(0.0, 1.0, n_steps + 1, dtype=np.float64)[1:]
        segments.append(p0[None, :] + ts[:, None] * (p1 - p0)[None, :])
    return np.vstack(segments)


def _min_inplane_dist_sq(
    dense_r: np.ndarray,
    dense_c: np.ndarray,
    r_start: int,
    r_end: int,
    c_start: int,
    c_end: int,
    dr: float,
    dc: float,
    radius_mm: float,
) -> np.ndarray:
    """Compute minimum in-plane squared physical distance (mm^2) to dense stroke samples."""
    nr = r_end - r_start
    nc = c_end - c_start
    min_d2 = np.full((nr, nc), np.inf, dtype=np.float64)
    rows_idx = np.arange(r_start, r_end, dtype=np.float64)
    cols_idx = np.arange(c_start, c_end, dtype=np.float64)

    chunk_size = 32
    r_pad = radius_mm / dr
    c_pad = radius_mm / dc
    for start in range(0, len(dense_r), chunk_size):
        cr = dense_r[start : start + chunk_size]
        cc = dense_c[start : start + chunk_size]
        sr0 = max(0, int(np.floor(float(cr.min()) - r_pad)) - r_start)
        sr1 = min(nr, int(np.ceil(float(cr.max()) + r_pad)) + 1 - r_start)
        sc0 = max(0, int(np.floor(float(cc.min()) - c_pad)) - c_start)
        sc1 = min(nc, int(np.ceil(float(cc.max()) + c_pad)) + 1 - c_start)
        if sr0 >= sr1 or sc0 >= sc1:
            continue
        dr_sq = ((rows_idx[sr0:sr1, None] - cr[None, :]) * dr) ** 2
        dc_sq = ((cols_idx[sc0:sc1, None] - cc[None, :]) * dc) ** 2
        d2 = np.min(dr_sq[:, None, :] + dc_sq[None, :, :], axis=2)
        np.minimum(min_d2[sr0:sr1, sc0:sc1], d2, out=min_d2[sr0:sr1, sc0:sc1])

    return min_d2


def apply_bolus_brush_stroke(
    bolus_mask_zyx: np.ndarray,
    body_mask_zyx: Optional[np.ndarray],
    skin_sdf_zyx: Optional[np.ndarray],
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    plane: str,
    slice_index: int,
    points_uv: list[list[float]] | np.ndarray,
    action: str = "paint",
    brush_mode: str = "3d",
    radius_mm: float = 6.0,
    clip_to_body: bool = True,
    smooth_iters: int = 10,
) -> dict[str, Any]:
    """Apply a 2D-slice or 3D-sphere paint/erase brush stroke in MPR (u, v) coordinates.

    Inverse coordinate mapping of `loader.extract_mpr_slice`:
    - axial:    iz = slice_index, iy = v, ix = u
    - sagittal: ix = slice_index, iy = u, iz = (nz - 1) - v
    - coronal:  iy = slice_index, ix = u, iz = (nz - 1) - v
    """
    bolus_mask = np.asarray(bolus_mask_zyx, dtype=bool)
    if bolus_mask.ndim != 3:
        raise ValueError("Bolus mask must be a 3D (nz, ny, nx) array.")
    nz, ny, nx = bolus_mask.shape

    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)
    dx, dy, dz = float(spacing[0]), float(spacing[1]), float(spacing[2])

    plane_l = str(plane).lower().strip()
    if plane_l not in ("axial", "sagittal", "coronal"):
        raise ValueError(
            f"Unsupported plane '{plane}'. Expected 'axial', 'sagittal', or 'coronal'."
        )

    action_l = str(action).lower().strip()
    if action_l not in ("paint", "erase"):
        raise ValueError(f"Unsupported action '{action}'. Expected 'paint' or 'erase'.")

    mode_l = str(brush_mode).lower().strip()
    if mode_l not in ("2d", "3d"):
        raise ValueError(f"Unsupported brush_mode '{brush_mode}'. Expected '2d' or '3d'.")

    radius = float(radius_mm)
    if not np.isfinite(radius) or radius <= 0.0:
        raise ValueError("radius_mm must be a finite positive number.")

    idx = int(slice_index)
    max_idx = {"axial": nz - 1, "sagittal": nx - 1, "coronal": ny - 1}[plane_l]
    if idx < 0 or idx > max_idx:
        raise ValueError(
            f"slice_index {idx} is out of range [0, {max_idx}] for plane '{plane_l}'."
        )

    pts = np.asarray(points_uv, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] < 1 or pts.shape[1] != 2 or not np.all(np.isfinite(pts)):
        raise ValueError("points_uv must be a non-empty list of finite [u, v] pairs.")

    inplane_spacing = {
        "axial": (dy, dx),
        "sagittal": (dz, dy),
        "coronal": (dz, dx),
    }[plane_l]
    step_px = min(0.5, max(0.25, 0.25 * radius / max(inplane_spacing)))
    dense_uv = _densify_uv_points(pts, max_step_px=step_px)
    radius_sq = radius * radius + 1e-9

    new_mask = bolus_mask.copy()
    touched_sub: Optional[np.ndarray] = None
    z0 = z1 = y0 = y1 = x0 = x1 = 0

    if plane_l == "axial":
        dense_y = dense_uv[:, 1]
        dense_x = dense_uv[:, 0]
        y0 = max(0, int(np.floor(float(dense_y.min()) - radius / dy)))
        y1 = min(ny, int(np.ceil(float(dense_y.max()) + radius / dy)) + 1)
        x0 = max(0, int(np.floor(float(dense_x.min()) - radius / dx)))
        x1 = min(nx, int(np.ceil(float(dense_x.max()) + radius / dx)) + 1)
        if mode_l == "2d":
            z0, z1 = idx, idx + 1
        else:
            rz = int(np.ceil(radius / dz))
            z0 = max(0, idx - rz)
            z1 = min(nz, idx + rz + 1)

        if z0 < z1 and y0 < y1 and x0 < x1:
            min_d2_2d = _min_inplane_dist_sq(dense_y, dense_x, y0, y1, x0, x1, dy, dx, radius)
            zs = np.arange(z0, z1, dtype=np.float64)
            perp_sq = ((zs - idx) * dz) ** 2
            touched_sub = (min_d2_2d[None, :, :] + perp_sq[:, None, None]) <= radius_sq

    elif plane_l == "sagittal":
        dense_z = (nz - 1.0) - dense_uv[:, 1]
        dense_y = dense_uv[:, 0]
        z0 = max(0, int(np.floor(float(dense_z.min()) - radius / dz)))
        z1 = min(nz, int(np.ceil(float(dense_z.max()) + radius / dz)) + 1)
        y0 = max(0, int(np.floor(float(dense_y.min()) - radius / dy)))
        y1 = min(ny, int(np.ceil(float(dense_y.max()) + radius / dy)) + 1)
        if mode_l == "2d":
            x0, x1 = idx, idx + 1
        else:
            rx = int(np.ceil(radius / dx))
            x0 = max(0, idx - rx)
            x1 = min(nx, idx + rx + 1)

        if z0 < z1 and y0 < y1 and x0 < x1:
            min_d2_2d = _min_inplane_dist_sq(dense_z, dense_y, z0, z1, y0, y1, dz, dy, radius)
            xs = np.arange(x0, x1, dtype=np.float64)
            perp_sq = ((xs - idx) * dx) ** 2
            touched_sub = (min_d2_2d[:, :, None] + perp_sq[None, None, :]) <= radius_sq

    else:  # coronal
        dense_z = (nz - 1.0) - dense_uv[:, 1]
        dense_x = dense_uv[:, 0]
        z0 = max(0, int(np.floor(float(dense_z.min()) - radius / dz)))
        z1 = min(nz, int(np.ceil(float(dense_z.max()) + radius / dz)) + 1)
        x0 = max(0, int(np.floor(float(dense_x.min()) - radius / dx)))
        x1 = min(nx, int(np.ceil(float(dense_x.max()) + radius / dx)) + 1)
        if mode_l == "2d":
            y0, y1 = idx, idx + 1
        else:
            ry = int(np.ceil(radius / dy))
            y0 = max(0, idx - ry)
            y1 = min(ny, idx + ry + 1)

        if z0 < z1 and y0 < y1 and x0 < x1:
            min_d2_2d = _min_inplane_dist_sq(dense_z, dense_x, z0, z1, x0, x1, dz, dx, radius)
            ys = np.arange(y0, y1, dtype=np.float64)
            perp_sq = ((ys - idx) * dy) ** 2
            touched_sub = (min_d2_2d[:, None, :] + perp_sq[None, :, None]) <= radius_sq

    if touched_sub is not None and np.any(touched_sub):
        if action_l == "paint":
            paint_mask = touched_sub
            if clip_to_body:
                if body_mask_zyx is not None:
                    paint_mask = paint_mask & ~np.asarray(
                        body_mask_zyx[z0:z1, y0:y1, x0:x1], dtype=bool
                    )
                if skin_sdf_zyx is not None:
                    paint_mask = paint_mask & (skin_sdf_zyx[z0:z1, y0:y1, x0:x1] > 0.0)
            new_mask[z0:z1, y0:y1, x0:x1] |= paint_mask
        else:
            new_mask[z0:z1, y0:y1, x0:x1] &= ~touched_sub

    if action_l == "erase" and not np.any(new_mask):
        raise ValueError("Cannot erase the entire bolus.")

    return rebuild_bolus_from_mask(
        bolus_mask_zyx=new_mask,
        origin_xyz=origin,
        spacing_xyz=spacing,
        smooth_iters=smooth_iters,
    )
