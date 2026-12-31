"""Tests for automatic local persistence, restart recovery, session CRUD, and .bmold export/import."""

from __future__ import annotations

import io
import zipfile

import pytest


def test_full_pipeline_autosave_and_restart_recovery(client):
    from app.state import session_store

    # 1. Load nose phantom -> generate bolus -> paint brush -> generate tubing -> shift track -> generate mold
    study_resp = client.post("/api/study/phantom/nose")
    assert study_resp.status_code == 200, study_resp.text
    study = study_resp.json()
    session_id = study["session_id"]
    nz, ny, nx = study["dimensions"]

    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 10.0,
            "lateral_margin_mm": 15.0,
            "smooth_iters": 8,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert bolus_resp.status_code == 200, bolus_resp.text
    pre_brush_vol = bolus_resp.json()["volume_ml"]

    brush_resp = client.post(
        f"/api/study/{session_id}/bolus/brush",
        json={
            "plane": "axial",
            "slice_index": nz // 2,
            "action": "paint",
            "brush_mode": "3d",
            "radius_mm": 8.0,
            "points_uv": [[nx * 0.5, ny * 0.15]],
            "clip_to_body": True,
        },
    )
    assert brush_resp.status_code == 200, brush_resp.text
    post_brush_vol = brush_resp.json()["volume_ml"]
    assert brush_resp.json()["can_undo"] is True
    assert brush_resp.json()["undo_depth"] == 1

    tubing_resp = client.post(
        f"/api/study/{session_id}/tubing/generate",
        json={
            "spacing_mm": 5.0,
            "depth_mm": 5.0,
            "angle_deg": 0.0,
            "lateral_offset_mm": 0.0,
            "coverage_margin_mm": 5.0,
            "catheter_od_mm": 2.0,
            "min_bend_radius_mm": 15.0,
            "extension_mm": 18.0,
            "reverse_direction": False,
        },
    )
    assert tubing_resp.status_code == 200, tubing_resp.text
    tracks_before_shift = tubing_resp.json()["tracks"]
    assert len(tracks_before_shift) >= 2
    first_track_id = tracks_before_shift[0]["id"]

    shift_resp = client.post(
        f"/api/study/{session_id}/tubing/track/{first_track_id}/shift",
        json={"lateral_mm": 1.0, "depth_mm": 0.0},
    )
    assert shift_resp.status_code == 200, shift_resp.text
    expected_track_count = len(tracks_before_shift)

    mold_resp = client.post(
        f"/api/study/{session_id}/mold/generate",
        json={
            "wall_thickness_mm": 5.0,
            "split_mode": "clamshell",
            "split_depth_mm": 5.0,
            "catheter_od_mm": 2.0,
            "guide_clearance_mm": 0.3,
            "pour_diameter_mm": 10.0,
            "vent_diameter_mm": 3.0,
            "include_alignment_pins": True,
            "pin_diameter_mm": 4.0,
            "pin_clearance_mm": 0.25,
            "flange_width_mm": 8.0,
            "include_tubing_cores": True,
            "core_pull_tab_length_mm": 8.0,
        },
    )
    assert mold_resp.status_code == 200, mold_resp.text
    assert mold_resp.json()["all_watertight"] is True

    ui_payload = {
        "activeStep": 4,
        "explodeDistanceMm": 20,
        "mpr": {
            "plane": "sagittal",
            "index": nx // 2 + 2,
            "indices": {"axial": nz // 2, "sagittal": nx // 2 + 2, "coronal": ny // 2},
            "windowWidth": 1800,
            "windowLevel": 400,
        },
    }
    ui_resp = client.put(
        f"/api/study/{session_id}/ui-state",
        json={"ui_state": ui_payload},
    )
    assert ui_resp.status_code == 200, ui_resp.text

    # 2. Simulate full backend server restart (wipe RAM cache)
    session_store._sessions.clear()
    session_store._order.clear()

    # 3. Verify snapshot restores every step losslessly from disk
    snap_resp = client.get(f"/api/study/{session_id}/snapshot")
    assert snap_resp.status_code == 200, snap_resp.text
    snap = snap_resp.json()

    assert snap["study"]["session_id"] == session_id
    assert snap["bolus"] is not None
    assert snap["bolus"]["volume_ml"] == pytest.approx(post_brush_vol, abs=0.05)
    assert snap["bolus"]["is_watertight"] is True
    assert snap["bolus"]["can_undo"] is True
    assert snap["bolus"]["undo_depth"] == 1

    assert snap["tubing"] is not None
    assert snap["tubing"]["summary"]["channel_count"] == expected_track_count

    assert snap["mold"] is not None
    assert snap["mold"]["all_watertight"] is True
    assert snap["mold"]["part_a"]["is_watertight"] is True
    assert snap["mold"]["part_b"]["is_watertight"] is True
    assert snap["mold"]["positive_bolus"]["is_watertight"] is True
    assert snap["mold"]["tubing_cores_entry"] is not None
    assert snap["mold"]["tubing_cores_entry"]["is_watertight"] is True
    assert snap["mold"]["tubing_cores_exit"] is not None
    assert snap["mold"]["tubing_cores_exit"]["is_watertight"] is True

    assert snap["ui_state"]["activeStep"] == 4
    assert snap["ui_state"]["explodeDistanceMm"] == 20
    assert snap["ui_state"]["mpr"]["plane"] == "sagittal"

    # 4. Verify STL export & 2D MPR slice work immediately after restart
    stl_resp = client.get(f"/api/study/{session_id}/export/part_a.stl")
    assert stl_resp.status_code == 200 and len(stl_resp.content) > 1000

    slice_resp = client.get(f"/api/study/{session_id}/slice?plane=axial&index={nz // 2}")
    assert slice_resp.status_code == 200
    assert "Generated_Bolus" in slice_resp.json()["contours"]

    # 5. Verify bolus undo stack survived restart and restores pre-brush volume
    undo_resp = client.post(f"/api/study/{session_id}/bolus/undo")
    assert undo_resp.status_code == 200, undo_resp.text
    assert undo_resp.json()["volume_ml"] == pytest.approx(pre_brush_vol, abs=0.05)
    assert undo_resp.json()["can_undo"] is False
    assert undo_resp.json()["can_redo"] is True


def test_saved_sessions_list_and_delete(client):
    study_resp = client.post("/api/study/phantom/forearm")
    assert study_resp.status_code == 200
    session_id = study_resp.json()["session_id"]

    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={"mode": "generate", "thickness_mm": 10.0, "lateral_margin_mm": 15.0, "smooth_iters": 8},
    )
    assert bolus_resp.status_code == 200

    list_resp = client.get("/api/sessions")
    assert list_resp.status_code == 200
    sessions = list_resp.json()
    matched = [s for s in sessions if s["session_id"] == session_id]
    assert len(matched) == 1
    assert matched[0]["has_bolus"] is True
    assert matched[0]["bolus_volume_ml"] is not None
    assert matched[0]["channel_count"] == 0
    assert matched[0]["has_mold"] is False

    del_resp = client.delete(f"/api/sessions/{session_id}")
    assert del_resp.status_code == 200

    snap_after = client.get(f"/api/study/{session_id}/snapshot")
    assert snap_after.status_code == 404

    del_again = client.delete(f"/api/sessions/{session_id}")
    assert del_again.status_code == 404


def test_bmold_export_and_import_project(client):
    study_resp = client.post("/api/study/phantom/scalp")
    assert study_resp.status_code == 200
    orig_id = study_resp.json()["session_id"]

    bolus_resp = client.post(
        f"/api/study/{orig_id}/bolus",
        json={"mode": "generate", "thickness_mm": 10.0, "lateral_margin_mm": 15.0, "smooth_iters": 8},
    )
    assert bolus_resp.status_code == 200
    orig_bolus_vol = bolus_resp.json()["volume_ml"]

    tubing_resp = client.post(
        f"/api/study/{orig_id}/tubing/generate",
        json={"spacing_mm": 6.0, "depth_mm": 5.0, "angle_deg": 0.0, "extension_mm": 18.0},
    )
    assert tubing_resp.status_code == 200
    orig_ch_count = tubing_resp.json()["summary"]["channel_count"]

    mold_resp = client.post(
        f"/api/study/{orig_id}/mold/generate",
        json={"wall_thickness_mm": 5.0, "split_mode": "clamshell", "include_tubing_cores": True},
    )
    assert mold_resp.status_code == 200
    assert mold_resp.json()["all_watertight"] is True

    client.put(f"/api/study/{orig_id}/ui-state", json={"ui_state": {"activeStep": 4, "explodeDistanceMm": 15}})

    export_resp = client.get(f"/api/study/{orig_id}/export-project")
    assert export_resp.status_code == 200
    assert export_resp.content[:4] == b"PK\x03\x04"
    with zipfile.ZipFile(io.BytesIO(export_resp.content), "r") as zf:
        names = set(zf.namelist())
        assert {"meta.json", "study.npz", "sdf.npz", "progress.npz", "meshes.npz"}.issubset(names)

    # Import into a fresh session ID
    import_resp = client.post(
        "/api/sessions/import-project",
        files={"file": ("test.bmold", export_resp.content, "application/octet-stream")},
    )
    assert import_resp.status_code == 200, import_resp.text
    imp = import_resp.json()
    new_id = imp["study"]["session_id"]
    assert new_id != orig_id
    assert imp["bolus"]["volume_ml"] == pytest.approx(orig_bolus_vol, abs=0.05)
    assert imp["tubing"]["summary"]["channel_count"] == orig_ch_count
    assert imp["mold"]["all_watertight"] is True
    assert imp["mold"]["tubing_cores_entry"] is not None
    assert imp["mold"]["tubing_cores_exit"] is not None
    assert imp["ui_state"]["activeStep"] == 4
    assert imp["ui_state"]["explodeDistanceMm"] == 15

    # Invalid archive is rejected cleanly with 400
    bad_resp = client.post(
        "/api/sessions/import-project",
        files={"file": ("bad.bmold", b"not a zip", "application/octet-stream")},
    )
    assert bad_resp.status_code == 400
