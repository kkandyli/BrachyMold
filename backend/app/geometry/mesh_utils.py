"""Watertight surface extraction and Manifold3D conversion utilities.

Coordinate convention:
- 3D volumes have shape (nz, ny, nx) in (Z, Y, X) order.
- origin_xyz is [x0, y0, z0] in DICOM LPS mm for voxel (0, 0, 0).
- spacing_xyz is [dx, dy, dz] in mm.
- Voxel (iz, iy, ix) maps to LPS mm [x0 + ix*dx, y0 + iy*dy, z0 + iz*dz].
"""

from __future__ import annotations

from typing import Any

import manifold3d as m3d
import numpy as np
import trimesh
from scipy.ndimage import gaussian_filter
from skimage.measure import marching_cubes


def _ensure_outward_normals(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Ensure consistent winding and positive signed volume for closed meshes."""
    if len(mesh.faces) == 0:
        return mesh
    if not mesh.is_winding_consistent:
        trimesh.repair.fix_winding(mesh)
    if mesh.is_watertight:
        if mesh.volume < 0:
            mesh.invert()
    else:
        trimesh.repair.fix_normals(mesh)
        if mesh.volume < 0:
            mesh.invert()
    # Force recomputation of cached vertex normals
    _ = mesh.vertex_normals
    return mesh


def mask_to_mesh(
    mask_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    smooth_iters: int = 10,
    level: float = 0.5,
) -> trimesh.Trimesh:
    """Convert a 3D binary mask (nz, ny, nx) into a watertight LPS Trimesh.

    Crops to the mask's tight bounding box with a 2-voxel False border so
    marching cubes always yields a closed, watertight surface even if the mask
    touches the grid boundary.
    """
    mask = np.asarray(mask_zyx, dtype=bool)
    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)  # [dx, dy, dz]

    if not np.any(mask):
        return trimesh.Trimesh()

    zs, ys, xs = np.nonzero(mask)
    z0, z1 = int(zs.min()), int(zs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1

    pad = 2
    sub = mask[z0:z1, y0:y1, x0:x1]
    padded = np.pad(sub, pad_width=pad, mode="constant", constant_values=False)
    padded_origin_xyz = origin + np.array(
        [x0 - pad, y0 - pad, z0 - pad], dtype=np.float64
    ) * spacing

    vol_f = padded.astype(np.float32)
    smoothed = gaussian_filter(vol_f, sigma=0.8)
    if smoothed.max() <= level or smoothed.min() >= level:
        smoothed = gaussian_filter(vol_f, sigma=0.4)
    if smoothed.max() <= level or smoothed.min() >= level:
        smoothed = vol_f

    spacing_zyx = (float(spacing[2]), float(spacing[1]), float(spacing[0]))
    verts_zyx, faces, _, _ = marching_cubes(
        smoothed,
        level=float(level),
        spacing=spacing_zyx,
    )

    verts_xyz = padded_origin_xyz + verts_zyx[:, [2, 1, 0]]
    # Swapping Z and X axes reverses orientation; flip face winding to restore CCW outward
    faces = faces[:, [0, 2, 1]].astype(np.int64)

    mesh = trimesh.Trimesh(vertices=verts_xyz, faces=faces, process=True)
    mesh = _ensure_outward_normals(mesh)

    if smooth_iters > 0 and len(mesh.faces) > 0:
        trimesh.smoothing.filter_taubin(
            mesh, lamb=0.5, nu=-0.53, iterations=int(smooth_iters)
        )
        mesh = _ensure_outward_normals(mesh)

    return mesh


def sdf_to_mesh(
    sdf_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
    level: float = 0.0,
    smooth_iters: int = 6,
) -> trimesh.Trimesh:
    """Extract a closed watertight mesh for the solid region `sdf_zyx <= level`.

    Pads the SDF boundary with a large positive value so the extracted
    iso-surface is guaranteed closed and watertight.
    """
    sdf = np.asarray(sdf_zyx, dtype=np.float32)
    origin = np.asarray(origin_xyz, dtype=np.float64).reshape(3)
    spacing = np.asarray(spacing_xyz, dtype=np.float64).reshape(3)

    if sdf.size == 0:
        return trimesh.Trimesh()

    pad_val = max(float(np.nanmax(sdf)), float(level)) + 10.0
    padded = np.pad(sdf, pad_width=1, mode="constant", constant_values=pad_val)
    padded_origin_xyz = origin - spacing

    if padded.min() >= level or padded.max() <= level:
        return trimesh.Trimesh()

    spacing_zyx = (float(spacing[2]), float(spacing[1]), float(spacing[0]))
    # Negate SDF so interior (sdf < level) has higher values than exterior, matching mask convention
    verts_zyx, faces, _, _ = marching_cubes(
        -padded,
        level=-float(level),
        spacing=spacing_zyx,
    )

    verts_xyz = padded_origin_xyz + verts_zyx[:, [2, 1, 0]]
    faces = faces[:, [0, 2, 1]].astype(np.int64)

    mesh = trimesh.Trimesh(vertices=verts_xyz, faces=faces, process=True)
    mesh = _ensure_outward_normals(mesh)

    if smooth_iters > 0 and len(mesh.faces) > 0:
        trimesh.smoothing.filter_taubin(
            mesh, lamb=0.5, nu=-0.53, iterations=int(smooth_iters)
        )
        mesh = _ensure_outward_normals(mesh)

    return mesh


def _build_manifold_from_trimesh(mesh: trimesh.Trimesh) -> m3d.Manifold:
    """Clean a Trimesh and attempt direct conversion to manifold3d.Manifold."""
    m = mesh.copy()
    m.merge_vertices()
    nondeg = m.nondegenerate_faces()
    if len(nondeg) < len(m.faces):
        m.update_faces(nondeg)
    uniq = m.unique_faces()
    if len(uniq) < len(m.faces):
        m.update_faces(uniq)
    m.remove_unreferenced_vertices()
    m = _ensure_outward_normals(m)

    verts = np.ascontiguousarray(m.vertices, dtype=np.float32)
    faces = np.ascontiguousarray(m.faces, dtype=np.uint32)
    mm = m3d.Mesh(vert_properties=verts, tri_verts=faces)
    mm.merge()
    return m3d.Manifold(mm)


def trimesh_to_manifold(mesh: trimesh.Trimesh) -> m3d.Manifold:
    """Convert a Trimesh to a valid manifold3d.Manifold with repair fallbacks.

    Never crashes on non-manifold inputs: tries direct conversion, hole filling,
    voxelization remeshing, and finally convex hull as a last resort.
    """
    if len(mesh.faces) == 0:
        return m3d.Manifold()

    # Attempt 1: direct cleaned conversion
    try:
        mf = _build_manifold_from_trimesh(mesh)
        if mf.status() == m3d.Error.NoError and not mf.is_empty():
            return mf
    except Exception:
        pass

    # Attempt 2: trimesh hole filling + repair
    try:
        repaired = mesh.copy()
        trimesh.repair.fill_holes(repaired)
        trimesh.repair.fix_winding(repaired)
        trimesh.repair.fix_inversion(repaired)
        mf = _build_manifold_from_trimesh(repaired)
        if mf.status() == m3d.Error.NoError and not mf.is_empty():
            return mf
    except Exception:
        pass

    # Attempt 3: voxel remeshing via marching cubes (guaranteed 2-manifold)
    try:
        max_extent = float(np.max(mesh.extents))
        pitch = max(0.8, max_extent / 120.0)
        vox = mesh.voxelized(pitch=pitch).fill()
        # trimesh voxel grid has axes (X, Y, Z); transpose to (Z, Y, X) for mask_to_mesh
        mat_xyz = np.asarray(vox.matrix, dtype=bool)
        mat_zyx = np.transpose(mat_xyz, (2, 1, 0))
        origin_xyz = np.asarray(vox.transform[:3, 3], dtype=np.float64)
        spacing_xyz = np.array([pitch, pitch, pitch], dtype=np.float64)
        remeshed = mask_to_mesh(mat_zyx, origin_xyz, spacing_xyz, smooth_iters=4)
        mf = _build_manifold_from_trimesh(remeshed)
        if mf.status() == m3d.Error.NoError and not mf.is_empty():
            return mf
    except Exception:
        pass

    # Attempt 4: convex hull fallback
    hull = mesh.convex_hull
    return _build_manifold_from_trimesh(hull)


def manifold_to_trimesh(m: m3d.Manifold) -> trimesh.Trimesh:
    """Convert a manifold3d.Manifold back to a watertight Trimesh with valid normals."""
    if m.is_empty():
        return trimesh.Trimesh()

    mm = m.to_mesh()
    verts = np.asarray(mm.vert_properties, dtype=np.float64)[:, :3]
    faces = np.asarray(mm.tri_verts, dtype=np.int64)
    if len(faces) == 0:
        return trimesh.Trimesh()

    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    if not mesh.is_watertight:
        mesh.merge_vertices()
    if len(mesh.faces) > 0 and mesh.volume < 0:
        mesh.invert()
    _ = mesh.vertex_normals
    return mesh


def mesh_to_payload(mesh: trimesh.Trimesh, name: str, color: str) -> dict[str, Any]:
    """Serialize a Trimesh into the frontend MeshPayload dictionary."""
    if mesh is None or len(mesh.faces) == 0:
        return {
            "name": str(name),
            "vertices": [],
            "faces": [],
            "normals": [],
            "color": str(color),
            "volume_ml": 0.0,
            "surface_area_cm2": 0.0,
            "is_watertight": False,
        }

    verts = np.asarray(mesh.vertices, dtype=np.float32)
    faces = np.asarray(mesh.faces, dtype=np.int32)
    normals = np.asarray(mesh.vertex_normals, dtype=np.float32)
    normals = np.nan_to_num(normals, nan=0.0, posinf=0.0, neginf=0.0)

    return {
        "name": str(name),
        "vertices": np.round(verts, 3).ravel().tolist(),
        "faces": faces.ravel().tolist(),
        "normals": np.round(normals, 4).ravel().tolist(),
        "color": str(color),
        "volume_ml": round(abs(float(mesh.volume)) / 1000.0, 3),
        "surface_area_cm2": round(float(mesh.area) / 100.0, 2),
        "is_watertight": bool(mesh.is_watertight),
    }
