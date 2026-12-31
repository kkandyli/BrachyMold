"""Tests for conformal bolus generation and Eclipse bolus import across phantoms."""

from __future__ import annotations

import numpy as np
import pytest
import trimesh
from scipy.interpolate import RegularGridInterpolator


def _payload_to_trimesh(payload: dict) -> trimesh.Trimesh:
    verts = np.asarray(payload["vertices"], dtype=np.float64).reshape(-1, 3)
    faces = np.asarray(payload["faces"], dtype=np.int64).reshape(-1, 3)
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def _measure_outer_bolus_thickness_mm(
    bolus_mesh: trimesh.Trimesh,
    skin_sdf_zyx: np.ndarray,
    origin_xyz: np.ndarray,
    spacing_xyz: np.ndarray,
) -> float:
    """Measure median skin_sdf (mm) of outer-facing bolus surface vertices."""
    nz, ny, nx = skin_sdf_zyx.shape
    dx, dy, dz = spacing_xyz
    x0, y0, z0 = origin_xyz

    zs = z0 + np.arange(nz) * dz
    ys = y0 + np.arange(ny) * dy
    xs = x0 + np.arange(nx) * dx

    sdf_interp = RegularGridInterpolator(
        (zs, ys, xs),
        skin_sdf_zyx.astype(np.float64),
        bounds_error=False,
        fill_value=np.nan,
    )

    # Gradient of skin_sdf in (x, y, z) points outward away from the body
    gz, gy, gx = np.gradient(skin_sdf_zyx.astype(np.float64), dz, dy, dx)
    gx_interp = RegularGridInterpolator((zs, ys, xs), gx, bounds_error=False, fill_value=0.0)
    gy_interp = RegularGridInterpolator((zs, ys, xs), gy, bounds_error=False, fill_value=0.0)
    gz_interp = RegularGridInterpolator((zs, ys, xs), gz, bounds_error=False, fill_value=0.0)

    verts = np.asarray(bolus_mesh.vertices, dtype=np.float64)
    normals = np.asarray(bolus_mesh.vertex_normals, dtype=np.float64)
    pts_zyx = verts[:, [2, 1, 0]]

    sdf_vals = sdf_interp(pts_zyx)
    grad_xyz = np.column_stack([gx_interp(pts_zyx), gy_interp(pts_zyx), gz_interp(pts_zyx)])
    grad_norm = np.linalg.norm(grad_xyz, axis=1, keepdims=True)
    grad_unit = np.divide(grad_xyz, np.maximum(grad_norm, 1e-8))

    # Outer bolus wall vertices have outward normal closely aligned with +grad(skin_sdf)
    # and sit clearly away from the inner skin boundary (sdf > 2.0 mm).
    alignment = np.sum(normals * grad_unit, axis=1)
    outer_mask = (~np.isnan(sdf_vals)) & (alignment > 0.6) & (sdf_vals > 2.0)
    assert np.count_nonzero(outer_mask) > 50, "Failed to identify outer bolus surface vertices"

    return float(np.median(sdf_vals[outer_mask]))


@pytest.mark.parametrize("phantom_type", ["scalp", "nose", "forearm"])
def test_bolus_generate_conformal(client, phantom_type: str):
    from app.state import session_store

    study_resp = client.post(f"/api/study/phantom/{phantom_type}")
    assert study_resp.status_code == 200, study_resp.text
    session_id = study_resp.json()["session_id"]

    requested_thickness = 10.0
    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": requested_thickness,
            "lateral_margin_mm": 15.0,
            "smooth_iters": 10,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert bolus_resp.status_code == 200, bolus_resp.text
    data = bolus_resp.json()

    assert data["mode"] == "generate"
    assert data["is_watertight"] is True
    assert data["mesh"]["is_watertight"] is True
    assert data["volume_ml"] > 5.0, f"Bolus volume too small: {data['volume_ml']} mL"
    assert data["surface_area_cm2"] > 10.0

    mesh = _payload_to_trimesh(data["mesh"])
    assert mesh.is_watertight, f"{phantom_type} generated bolus mesh is not watertight"
    assert abs(mesh.volume) / 1000.0 == pytest.approx(data["volume_ml"], rel=0.05)

    session = session_store.get(session_id)
    assert session is not None and session.skin_sdf_zyx is not None
    measured_thickness = _measure_outer_bolus_thickness_mm(
        mesh,
        session.skin_sdf_zyx,
        session.origin_xyz,
        session.spacing_xyz,
    )
    assert abs(measured_thickness - requested_thickness) <= 1.5, (
        f"{phantom_type}: expected outer bolus thickness {requested_thickness} ± 1.5 mm, "
        f"measured {measured_thickness:.2f} mm"
    )


@pytest.mark.parametrize("phantom_type", ["scalp", "nose", "forearm"])
def test_bolus_import_eclipse_roi(client, phantom_type: str):
    study_resp = client.post(f"/api/study/phantom/{phantom_type}")
    assert study_resp.status_code == 200, study_resp.text
    summary = study_resp.json()
    session_id = summary["session_id"]

    bolus_roi = summary["roles"].get("bolus_roi")
    if not bolus_roi:
        bolus_candidates = [r["name"] for r in summary["rois"] if "bolus" in r["name"].lower()]
        assert bolus_candidates, f"No Eclipse Bolus ROI found in {phantom_type} phantom"
        bolus_roi = bolus_candidates[0]

    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "import",
            "bolus_roi": bolus_roi,
            "thickness_mm": 10.0,
            "lateral_margin_mm": 15.0,
            "smooth_iters": 10,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert bolus_resp.status_code == 200, bolus_resp.text
    data = bolus_resp.json()

    assert data["mode"] == "import"
    assert data["is_watertight"] is True
    assert data["mesh"]["is_watertight"] is True
    assert data["volume_ml"] > 5.0

    mesh = _payload_to_trimesh(data["mesh"])
    assert mesh.is_watertight, f"{phantom_type} imported Eclipse bolus mesh is not watertight"


def test_bolus_with_oar_exclusion(client):
    study_resp = client.post("/api/study/phantom/nose")
    assert study_resp.status_code == 200
    session_id = study_resp.json()["session_id"]

    base_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 10.0,
            "lateral_margin_mm": 15.0,
            "smooth_iters": 8,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert base_resp.status_code == 200
    base_vol = base_resp.json()["volume_ml"]

    excl_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 10.0,
            "lateral_margin_mm": 15.0,
            "smooth_iters": 8,
            "oar_exclusion_mm": 5.0,
        },
    )
    assert excl_resp.status_code == 200
    excl_data = excl_resp.json()
    assert excl_data["is_watertight"] is True
    assert excl_data["volume_ml"] > 5.0
    assert excl_data["volume_ml"] <= base_vol + 1.0


def _find_air_point_near_bolus(
    bolus_mask: np.ndarray,
    body_mask: np.ndarray,
    skin_sdf: np.ndarray,
    *,
    prefer_z_offset: int = 0,
    require_body_on_slice: bool = False,
) -> tuple[int, int, int]:
    """Find an air voxel (iz, iy, ix) outside body & bolus, adjacent to bolus outer surface."""
    from scipy.ndimage import binary_dilation

    nz, ny, nx = bolus_mask.shape
    ring = binary_dilation(bolus_mask, iterations=5) & ~binary_dilation(bolus_mask, iterations=2)
    candidates = ring & (~body_mask) & (skin_sdf > 4.0) & (~bolus_mask)
    if require_body_on_slice:
        has_body_z = np.any(body_mask, axis=(1, 2))
        candidates = candidates & has_body_z[:, None, None]
    zz, yy, xx = np.nonzero(candidates)
    assert len(zz) > 0, "Could not find an air candidate voxel near bolus"

    # Prefer voxels comfortably inside volume bounds
    margin = 10
    interior = (
        (zz >= margin) & (zz < nz - margin)
        & (yy >= margin) & (yy < ny - margin)
        & (xx >= margin) & (xx < nx - margin)
    )
    if np.any(interior):
        zz, yy, xx = zz[interior], yy[interior], xx[interior]

    if prefer_z_offset != 0:
        target_z = int(np.clip((nz // 2) + prefer_z_offset, margin, nz - margin - 1))
        best = int(np.argmin(np.abs(zz - target_z)))
    else:
        best = len(zz) // 2
    return int(zz[best]), int(yy[best]), int(xx[best])


def test_bolus_brush_3d_paint_and_body_clipping(client):
    from app.state import session_store

    study_resp = client.post("/api/study/phantom/scalp")
    assert study_resp.status_code == 200, study_resp.text
    session_id = study_resp.json()["session_id"]

    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 8.0,
            "lateral_margin_mm": 12.0,
            "smooth_iters": 8,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert bolus_resp.status_code == 200, bolus_resp.text
    init_data = bolus_resp.json()
    assert init_data["can_undo"] is False
    assert init_data["can_redo"] is False
    assert init_data["undo_depth"] == 0
    assert init_data["redo_depth"] == 0
    init_vol = init_data["volume_ml"]

    session = session_store.get(session_id)
    assert session is not None and session.bolus_mask_zyx is not None
    assert session.skin_sdf_zyx is not None
    body_mask = session.masks_zyx[session.roles.body_roi]
    before_mask = session.bolus_mask_zyx.copy()

    # Pick a point near skin/bolus on a slice that also contains body, then drag across body & air
    iz, iy, ix = _find_air_point_near_bolus(
        before_mask, body_mask, session.skin_sdf_zyx, require_body_on_slice=True
    )
    # Find a nearby body voxel on the same axial slice so the stroke intentionally crosses body
    by, bx = np.nonzero(body_mask[iz])
    assert len(by) > 0
    nearest_body = int(np.argmin((by - iy) ** 2 + (bx - ix) ** 2))
    body_y, body_x = int(by[nearest_body]), int(bx[nearest_body])

    # Stroke from air point (ix, iy) across to inside-body point (body_x, body_y)
    # and also sideways in air to verify dense segment interpolation produces no gaps
    side_x = min(before_mask.shape[2] - 6, ix + 10)
    brush_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": iz,
            "action": "paint",
            "brush_mode": "3d",
            "radius_mm": 7.0,
            "points_uv": [[float(body_x), float(body_y)], [float(ix), float(iy)], [float(side_x), float(iy)]],
            "clip_to_body": True,
        },
    )
    assert brush_resp.status_code == 200, brush_resp.text
    data = brush_resp.json()

    assert data["is_watertight"] is True
    assert data["volume_ml"] > init_vol
    assert data["can_undo"] is True
    assert data["can_redo"] is False
    assert data["undo_depth"] == 1
    assert data["redo_depth"] == 0

    after_mask = session.bolus_mask_zyx
    # Clipping guarantee: zero overlap with body_mask and all painted voxels strictly outside skin SDF
    assert np.count_nonzero(after_mask & body_mask) == 0
    added = after_mask & ~before_mask
    assert np.count_nonzero(added) > 100
    assert np.all(session.skin_sdf_zyx[added] > 0.0)

    # 3D sphere spans multiple Z slices
    added_z = np.nonzero(added)[0]
    assert int(added_z.max()) - int(added_z.min()) >= 6

    # Dense segment interpolation: midpoint between (ix, iy) and (side_x, iy) is painted (if outside body)
    mid_x = (ix + side_x) // 2
    if not body_mask[iz, iy, mid_x] and session.skin_sdf_zyx[iz, iy, mid_x] > 0.0:
        assert bool(after_mask[iz, iy, mid_x]) is True


@pytest.mark.parametrize("plane", ["axial", "sagittal", "coronal"])
def test_bolus_brush_2d_single_slice_and_z_flip_alignment(client, plane: str):
    from app.state import session_store

    study_resp = client.post("/api/study/phantom/forearm")
    assert study_resp.status_code == 200, study_resp.text
    session_id = study_resp.json()["session_id"]

    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 8.0,
            "lateral_margin_mm": 12.0,
            "smooth_iters": 6,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert bolus_resp.status_code == 200, bolus_resp.text

    session = session_store.get(session_id)
    assert session is not None and session.bolus_mask_zyx is not None
    assert session.skin_sdf_zyx is not None
    body_mask = session.masks_zyx[session.roles.body_roi]
    before_mask = session.bolus_mask_zyx.copy()
    nz, ny, nx = before_mask.shape

    # Pick an air voxel clearly offset from the Z midpoint so a broken Z-flip lands elsewhere
    target_z, target_y, target_x = _find_air_point_near_bolus(
        before_mask, body_mask, session.skin_sdf_zyx, prefer_z_offset=18
    )
    assert abs(target_z - (nz - 1) / 2.0) >= 6.0, "Need asymmetric Z voxel to verify Z-flip"

    if plane == "axial":
        slice_index = target_z
        u, v = float(target_x), float(target_y)
    elif plane == "sagittal":
        slice_index = target_x
        u, v = float(target_y), float((nz - 1) - target_z)
    else:  # coronal
        slice_index = target_y
        u, v = float(target_x), float((nz - 1) - target_z)

    brush_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": plane,
            "slice_index": slice_index,
            "action": "paint",
            "brush_mode": "2d",
            "radius_mm": 4.0,
            "points_uv": [[u, v]],
            "clip_to_body": True,
        },
    )
    assert brush_resp.status_code == 200, brush_resp.text

    after_mask = session.bolus_mask_zyx
    diff = after_mask ^ before_mask
    assert np.count_nonzero(diff) > 10

    # Exact target voxel painted
    assert bool(diff[target_z, target_y, target_x]) is True
    assert bool(after_mask[target_z, target_y, target_x]) is True

    # Verify ONLY the target slice was modified across the entire 3D volume
    dz, dy, dx = np.nonzero(diff)
    if plane == "axial":
        assert np.all(dz == slice_index)
    elif plane == "sagittal":
        assert np.all(dx == slice_index)
        # Unflipped Z would have landed at iz = int(round(v)); verify it was NOT touched
        wrong_z = int(round(v))
        assert wrong_z != target_z
        assert bool(diff[wrong_z, target_y, target_x]) is False
    else:  # coronal
        assert np.all(dy == slice_index)
        wrong_z = int(round(v))
        assert wrong_z != target_z
        assert bool(diff[wrong_z, target_y, target_x]) is False

    # Verify 2D slice contour reflects the painted region around (u, v)
    slice_resp = client.get(
        f"/api/study/{session_id}/slice",
        params={"plane": plane, "index": slice_index},
    )
    assert slice_resp.status_code == 200, slice_resp.text
    contours = slice_resp.json()["contours"]
    assert "Generated_Bolus" in contours
    all_pts = np.array(
        [pt for poly in contours["Generated_Bolus"]["polygons"] for pt in poly],
        dtype=np.float64,
    )
    min_dist_to_uv = float(np.min(np.hypot(all_pts[:, 0] - u, all_pts[:, 1] - v)))
    assert min_dist_to_uv <= 5.5, (
        f"{plane}: expected bolus contour near painted ({u}, {v}), min dist was {min_dist_to_uv:.2f} px"
    )


def test_bolus_brush_erase_and_reject_full_erase(client):
    from app.state import session_store

    study_resp = client.post("/api/study/phantom/nose")
    assert study_resp.status_code == 200, study_resp.text
    session_id = study_resp.json()["session_id"]

    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 8.0,
            "lateral_margin_mm": 10.0,
            "smooth_iters": 6,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert bolus_resp.status_code == 200, bolus_resp.text
    init_vol = bolus_resp.json()["volume_ml"]

    session = session_store.get(session_id)
    assert session is not None and session.bolus_mask_zyx is not None
    zz, yy, xx = np.nonzero(session.bolus_mask_zyx)
    mid_idx = len(zz) // 2
    cz, cy, cx = int(zz[mid_idx]), int(yy[mid_idx]), int(xx[mid_idx])

    # Partial erase decreases volume
    erase_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": cz,
            "action": "erase",
            "brush_mode": "3d",
            "radius_mm": 8.0,
            "points_uv": [[float(cx), float(cy)]],
        },
    )
    assert erase_resp.status_code == 200, erase_resp.text
    erased_data = erase_resp.json()
    assert erased_data["volume_ml"] < init_vol
    assert erased_data["is_watertight"] is True
    assert erased_data["can_undo"] is True
    assert erased_data["undo_depth"] == 1

    # Shrink bolus mask in-place to a small patch so a single 30mm 3D erase wipes it out
    saved_mask = session.bolus_mask_zyx.copy()
    small_mask = np.zeros_like(saved_mask)
    small_mask[cz - 3 : cz + 4, cy - 3 : cy + 4, cx - 3 : cx + 4] = True
    session.bolus_mask_zyx = small_mask
    undo_depth_before = len(session.bolus_undo_stack)

    full_erase_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": cz,
            "action": "erase",
            "brush_mode": "3d",
            "radius_mm": 30.0,
            "points_uv": [[float(cx), float(cy)]],
        },
    )
    assert full_erase_resp.status_code == 400
    assert "Cannot erase the entire bolus" in full_erase_resp.json()["detail"]
    # Failed erase must not corrupt session mask or undo stack
    assert np.array_equal(session.bolus_mask_zyx, small_mask)
    assert len(session.bolus_undo_stack) == undo_depth_before


@pytest.mark.parametrize("bolus_mode", ["generate", "import"])
def test_bolus_undo_redo_and_slice_contours_both_modes(client, bolus_mode: str):
    from app.state import session_store

    study_resp = client.post("/api/study/phantom/scalp")
    assert study_resp.status_code == 200, study_resp.text
    summary = study_resp.json()
    session_id = summary["session_id"]

    bolus_roi = summary["roles"].get("bolus_roi")
    if bolus_mode == "import":
        if not bolus_roi:
            bolus_candidates = [r["name"] for r in summary["rois"] if "bolus" in r["name"].lower()]
            assert bolus_candidates
            bolus_roi = bolus_candidates[0]
        req_body = {
            "mode": "import",
            "bolus_roi": bolus_roi,
            "smooth_iters": 8,
        }
        contour_key = bolus_roi
    else:
        req_body = {
            "mode": "generate",
            "thickness_mm": 8.0,
            "lateral_margin_mm": 12.0,
            "smooth_iters": 8,
            "oar_exclusion_mm": 0.0,
        }
        contour_key = "Generated_Bolus"

    init_resp = client.post(f"/api/study/{session_id}/bolus", json=req_body)
    assert init_resp.status_code == 200, init_resp.text
    init_data = init_resp.json()
    vol0 = init_data["volume_ml"]
    assert init_data["can_undo"] is False
    assert init_data["can_redo"] is False
    assert init_data["undo_depth"] == 0
    assert init_data["redo_depth"] == 0

    session = session_store.get(session_id)
    assert session is not None and session.bolus_mask_zyx is not None
    assert session.skin_sdf_zyx is not None
    body_mask = session.masks_zyx[session.roles.body_roi]
    orig_imported_roi_mask = session.masks_zyx[bolus_roi].copy() if bolus_roi else None

    iz, iy, ix = _find_air_point_near_bolus(session.bolus_mask_zyx, body_mask, session.skin_sdf_zyx)

    def get_slice_bolus_polygons() -> list:
        resp = client.get(
            f"/api/study/{session_id}/slice",
            params={"plane": "axial", "index": iz},
        )
        assert resp.status_code == 200, resp.text
        contours = resp.json()["contours"]
        assert contour_key in contours, f"Expected '{contour_key}' in slice contours ({list(contours.keys())})"
        return contours[contour_key]["polygons"]

    polys0 = get_slice_bolus_polygons()

    # Stroke 1: 3D paint
    s1_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": iz,
            "action": "paint",
            "brush_mode": "3d",
            "radius_mm": 7.0,
            "points_uv": [[float(ix), float(iy)]],
            "clip_to_body": True,
        },
    )
    assert s1_resp.status_code == 200, s1_resp.text
    s1_data = s1_resp.json()
    vol1 = s1_data["volume_ml"]
    assert vol1 > vol0
    assert s1_data["can_undo"] is True
    assert s1_data["can_redo"] is False
    assert s1_data["undo_depth"] == 1
    assert s1_data["redo_depth"] == 0
    polys1 = get_slice_bolus_polygons()
    assert polys1 != polys0, f"{bolus_mode}: 2D slice contour must update after paint stroke"

    # Stroke 2: second 3D paint offset slightly
    ix2 = min(session.bolus_mask_zyx.shape[2] - 6, ix + 8)
    s2_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": iz,
            "action": "paint",
            "brush_mode": "3d",
            "radius_mm": 7.0,
            "points_uv": [[float(ix2), float(iy)]],
            "clip_to_body": True,
        },
    )
    assert s2_resp.status_code == 200, s2_resp.text
    s2_data = s2_resp.json()
    vol2 = s2_data["volume_ml"]
    assert vol2 > vol1
    assert s2_data["can_undo"] is True
    assert s2_data["can_redo"] is False
    assert s2_data["undo_depth"] == 2
    assert s2_data["redo_depth"] == 0
    polys2 = get_slice_bolus_polygons()
    assert polys2 != polys1

    # Undo 1 -> back to state 1
    u1_resp = client.post(f"/api/study/{session_id}/bolus/undo")
    assert u1_resp.status_code == 200, u1_resp.text
    u1_data = u1_resp.json()
    assert u1_data["volume_ml"] == pytest.approx(vol1, abs=1e-3)
    assert u1_data["can_undo"] is True
    assert u1_data["can_redo"] is True
    assert u1_data["undo_depth"] == 1
    assert u1_data["redo_depth"] == 1
    assert get_slice_bolus_polygons() == polys1

    # Undo 2 -> back to initial state 0
    u2_resp = client.post(f"/api/study/{session_id}/bolus/undo")
    assert u2_resp.status_code == 200, u2_resp.text
    u2_data = u2_resp.json()
    assert u2_data["volume_ml"] == pytest.approx(vol0, abs=1e-3)
    assert u2_data["can_undo"] is False
    assert u2_data["can_redo"] is True
    assert u2_data["undo_depth"] == 0
    assert u2_data["redo_depth"] == 2
    assert get_slice_bolus_polygons() == polys0

    # Undo on empty stack -> 400
    u3_resp = client.post(f"/api/study/{session_id}/bolus/undo")
    assert u3_resp.status_code == 400

    # Redo 1 -> back to state 1
    r1_resp = client.post(f"/api/study/{session_id}/bolus/redo")
    assert r1_resp.status_code == 200, r1_resp.text
    r1_data = r1_resp.json()
    assert r1_data["volume_ml"] == pytest.approx(vol1, abs=1e-3)
    assert r1_data["can_undo"] is True
    assert r1_data["can_redo"] is True
    assert r1_data["undo_depth"] == 1
    assert r1_data["redo_depth"] == 1
    assert get_slice_bolus_polygons() == polys1

    # Redo 2 -> back to state 2
    r2_resp = client.post(f"/api/study/{session_id}/bolus/redo")
    assert r2_resp.status_code == 200, r2_resp.text
    r2_data = r2_resp.json()
    assert r2_data["volume_ml"] == pytest.approx(vol2, abs=1e-3)
    assert r2_data["can_undo"] is True
    assert r2_data["can_redo"] is False
    assert r2_data["undo_depth"] == 2
    assert r2_data["redo_depth"] == 0
    assert get_slice_bolus_polygons() == polys2

    # Redo on empty stack -> 400
    r3_resp = client.post(f"/api/study/{session_id}/bolus/redo")
    assert r3_resp.status_code == 400

    # Undo once then apply new edit -> redo stack cleared
    u_again = client.post(f"/api/study/{session_id}/bolus/undo")
    assert u_again.status_code == 200
    assert u_again.json()["redo_depth"] == 1

    s3_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": iz,
            "action": "paint",
            "brush_mode": "2d",
            "radius_mm": 5.0,
            "points_uv": [[float(ix2), float(iy)]],
            "clip_to_body": True,
        },
    )
    assert s3_resp.status_code == 200
    assert s3_resp.json()["redo_depth"] == 0
    assert s3_resp.json()["can_redo"] is False
    assert s3_resp.json()["undo_depth"] == 2

    # In import mode, original DICOM ROI mask must remain unmutated
    if bolus_mode == "import" and bolus_roi and orig_imported_roi_mask is not None:
        assert np.array_equal(session.masks_zyx[bolus_roi], orig_imported_roi_mask)


def test_bolus_undo_cap_invalidation_and_role_reset(client):
    from app.state import MAX_BOLUS_UNDO_DEPTH, session_store

    study_resp = client.post("/api/study/phantom/nose")
    assert study_resp.status_code == 200, study_resp.text
    summary = study_resp.json()
    session_id = summary["session_id"]

    # Brushing before creating a bolus must return 400
    pre_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": 10,
            "action": "paint",
            "brush_mode": "2d",
            "radius_mm": 5.0,
            "points_uv": [[10.0, 10.0]],
        },
    )
    assert pre_resp.status_code == 400

    init_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 8.0,
            "lateral_margin_mm": 10.0,
            "smooth_iters": 0,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert init_resp.status_code == 200, init_resp.text

    session = session_store.get(session_id)
    assert session is not None and session.bolus_mask_zyx is not None
    assert session.skin_sdf_zyx is not None
    body_mask = session.masks_zyx[session.roles.body_roi]
    iz, iy, ix = _find_air_point_near_bolus(session.bolus_mask_zyx, body_mask, session.skin_sdf_zyx)

    # Set sentinel downstream state to verify invalidation on brush
    session.tracks = [{"id": "t1", "channel_number": 1}]
    session.part_a_mesh = object()
    session.part_b_mesh = object()
    session.positive_bolus_mesh = object()
    session.tubing_cores_entry_mesh = object()
    session.tubing_cores_exit_mesh = object()

    last_data = None
    for step in range(MAX_BOLUS_UNDO_DEPTH + 3):
        resp = client.post(
            f"/api/study/{session_id}/bolus/brush",
            json={
                "plane": "axial",
                "slice_index": iz,
                "action": "paint",
                "brush_mode": "2d",
                "radius_mm": 3.0,
                "points_uv": [[float(ix), float(iy)]],
                "clip_to_body": True,
                "smooth_iters": 0,
            },
        )
        assert resp.status_code == 200, resp.text
        last_data = resp.json()
        if step == 0:
            assert session.tracks == []
            assert session.part_a_mesh is None
            assert session.part_b_mesh is None
            assert session.positive_bolus_mesh is None
            assert session.tubing_cores_entry_mesh is None
            assert session.tubing_cores_exit_mesh is None

    assert last_data is not None
    assert last_data["undo_depth"] == MAX_BOLUS_UNDO_DEPTH
    assert last_data["can_undo"] is True

    # Re-creating bolus resets undo/redo stacks
    rebuild_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 8.0,
            "lateral_margin_mm": 10.0,
            "smooth_iters": 4,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert rebuild_resp.status_code == 200
    assert rebuild_resp.json()["undo_depth"] == 0
    assert rebuild_resp.json()["redo_depth"] == 0
    assert rebuild_resp.json()["can_undo"] is False
    assert rebuild_resp.json()["can_redo"] is False

    # Add an edit, then change body_roi in update_study_roles -> stacks must clear
    client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": iz,
            "action": "paint",
            "brush_mode": "2d",
            "radius_mm": 4.0,
            "points_uv": [[float(ix), float(iy)]],
            "smooth_iters": 0,
        },
    )
    assert len(session.bolus_undo_stack) == 1

    roles_payload = dict(summary["roles"])
    roles_payload["body_roi"] = None
    roles_resp = client.post(f"/api/study/{session_id}/roles", json=roles_payload)
    assert roles_resp.status_code == 200, roles_resp.text
    assert session.bolus_undo_stack == []
    assert session.bolus_redo_stack == []
    assert session.bolus_mask_zyx is None
