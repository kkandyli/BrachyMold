"""Tests for negative split mold generation and STL/3MF/ZIP export endpoints."""

from __future__ import annotations

import io
import struct
import zipfile

import numpy as np
import pytest
import trimesh


def _setup_study_bolus_and_tubing(client, phantom_type: str = "scalp") -> str:
    study_resp = client.post(f"/api/study/phantom/{phantom_type}")
    assert study_resp.status_code == 200, study_resp.text
    session_id = study_resp.json()["session_id"]

    bolus_resp = client.post(
        f"/api/study/{session_id}/bolus",
        json={
            "mode": "generate",
            "thickness_mm": 10.0,
            "lateral_margin_mm": 15.0,
            "smooth_iters": 10,
            "oar_exclusion_mm": 0.0,
        },
    )
    assert bolus_resp.status_code == 200, bolus_resp.text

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
    return session_id


def _assert_valid_stl_bytes(data: bytes, label: str) -> trimesh.Trimesh:
    assert len(data) > 84, f"{label}: STL too small ({len(data)} bytes)"
    # Verify binary STL triangle count header matches byte length if binary
    if not data.lstrip().startswith(b"solid "):
        tri_count = struct.unpack("<I", data[80:84])[0]
        assert tri_count > 100, f"{label}: suspiciously low triangle count {tri_count}"
        assert len(data) == 84 + 50 * tri_count, (
            f"{label}: binary STL length mismatch ({len(data)} != {84 + 50 * tri_count})"
        )

    loaded = trimesh.load(io.BytesIO(data), file_type="stl")
    assert isinstance(loaded, trimesh.Trimesh), f"{label}: expected Trimesh, got {type(loaded)}"
    assert len(loaded.faces) > 100
    assert loaded.is_watertight, f"{label}: exported STL mesh is not watertight"
    assert abs(loaded.volume) > 100.0, f"{label}: exported STL volume too small ({loaded.volume} mm^3)"
    return loaded


@pytest.mark.parametrize("split_mode", ["clamshell", "flat"])
def test_mold_generate_both_split_modes(client, split_mode: str):
    session_id = _setup_study_bolus_and_tubing(client, "scalp")

    mold_resp = client.post(
        f"/api/study/{session_id}/mold/generate",
        json={
            "wall_thickness_mm": 5.0,
            "split_mode": split_mode,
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
        },
    )
    assert mold_resp.status_code == 200, f"{split_mode} mold failed: {mold_resp.text}"
    data = mold_resp.json()

    assert data["all_watertight"] is True, f"{split_mode}: expected all_watertight=True, stats={data.get('stats')}"
    assert data["bolus_cavity_volume_ml"] > 5.0
    assert len(data["explode_direction"]) == 3
    assert np.linalg.norm(data["explode_direction"]) > 0.5

    for key in ("part_a", "part_b", "positive_bolus"):
        part = data[key]
        assert part["is_watertight"] is True, f"{split_mode} {key} is not watertight"
        assert part["volume_ml"] > 1.0, f"{split_mode} {key} volume too small: {part['volume_ml']} mL"
        assert len(part["vertices"]) >= 90
        assert len(part["faces"]) >= 30
        assert len(part["normals"]) == len(part["vertices"])

    for key in ("tubing_cores_entry", "tubing_cores_exit"):
        core = data[key]
        assert core is not None, f"{split_mode}: expected {key} mesh"
        assert core["is_watertight"] is True, f"{split_mode} {key} is not watertight"
        assert core["volume_ml"] > 0.2, f"{split_mode} {key} volume too small: {core['volume_ml']} mL"
        assert len(core["vertices"]) >= 90
        assert len(core["faces"]) >= 30

    assert len(data["core_entry_explode_direction"]) == 3
    assert len(data["core_exit_explode_direction"]) == 3
    stats = data["stats"]
    assert stats["include_tubing_cores"] is True
    assert stats["core_max_full_bend_deg"] > 5.0
    assert stats["core_max_half_bend_deg"] < stats["core_max_full_bend_deg"]


def test_mold_all_five_export_endpoints(client):
    session_id = _setup_study_bolus_and_tubing(client, "forearm")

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

    # 1-5: STL exports (shell halves + apex-split PLA tubing cores + positive bolus)
    for artifact in (
        "part_a.stl",
        "part_b.stl",
        "tubing_cores_entry.stl",
        "tubing_cores_exit.stl",
        "positive_bolus.stl",
    ):
        r = client.get(f"/api/study/{session_id}/export/{artifact}")
        assert r.status_code == 200, f"Export {artifact} failed: {r.status_code} {r.text}"
        _assert_valid_stl_bytes(r.content, artifact)

    # 6: 3MF export
    r_3mf = client.get(f"/api/study/{session_id}/export/mold_assembly.3mf")
    assert r_3mf.status_code == 200, f"Export 3MF failed: {r_3mf.status_code} {r_3mf.text}"
    assert r_3mf.content[:4] == b"PK\x03\x04", "3MF must be a valid ZIP container"
    with zipfile.ZipFile(io.BytesIO(r_3mf.content), "r") as zf:
        names = zf.namelist()
        assert any(n.lower().endswith(".model") for n in names), f"3MF missing .model entry: {names}"
    scene = trimesh.load(io.BytesIO(r_3mf.content), file_type="3mf")
    assert scene is not None

    # 7: Fabrication bundle ZIP export
    r_zip = client.get(f"/api/study/{session_id}/export/fabrication_bundle.zip")
    assert r_zip.status_code == 200, f"Export ZIP failed: {r_zip.status_code} {r_zip.text}"
    assert r_zip.content[:4] == b"PK\x03\x04", "Fabrication bundle must be a valid ZIP archive"
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        names = zf.namelist()
        stl_names = [n for n in names if n.lower().endswith(".stl")]
        assert len(stl_names) >= 5, f"Expected >= 5 STLs in fabrication bundle, got {names}"
        for stl_name in stl_names:
            _assert_valid_stl_bytes(zf.read(stl_name), f"bundle:{stl_name}")
        assert any(n.lower().endswith((".json", ".txt", ".md")) for n in names), (
            f"Expected summary/QA report in fabrication bundle, got {names}"
        )


@pytest.mark.parametrize("phantom_type", ["nose", "scalp", "forearm"])
def test_mold_alignment_nubs_enclosed_and_clear_of_ports(client, phantom_type: str):
    from app.geometry.mesh_utils import trimesh_to_manifold

    session_id = _setup_study_bolus_and_tubing(client, phantom_type)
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
            "pin_clearance_mm": 0.45,
            "flange_width_mm": 8.0,
            "include_tubing_cores": True,
            "core_pull_tab_length_mm": 8.0,
        },
    )
    assert mold_resp.status_code == 200, mold_resp.text
    data = mold_resp.json()
    stats = data["stats"]

    assert data["all_watertight"] is True
    assert stats["pin_height_mm"] <= 2.3
    assert stats["pin_clearance_mm"] == pytest.approx(0.45, abs=1e-2)
    assert stats["alignment_pins_count"] >= 2, (
        f"{phantom_type}: expected >= 2 enclosed alignment nubs, got {stats['alignment_pins_count']}"
    )

    stl_a = client.get(f"/api/study/{session_id}/export/part_a.stl").content
    stl_b = client.get(f"/api/study/{session_id}/export/part_b.stl").content
    mesh_a = _assert_valid_stl_bytes(stl_a, f"{phantom_type}:part_a")
    mesh_b = _assert_valid_stl_bytes(stl_b, f"{phantom_type}:part_b")

    # Verify Part A nubs fit loosely inside Part B sockets with near-zero solid overlap
    m_a = trimesh_to_manifold(mesh_a)
    m_b = trimesh_to_manifold(mesh_b)
    overlap_mm3 = abs(float((m_a ^ m_b).volume()))
    assert overlap_mm3 < 5.0, (
        f"{phantom_type}: Part A and Part B overlap by {overlap_mm3:.2f} mm^3 (expected < 5.0)"
    )


def test_mold_defaults_for_real_6f_catheter_workflow(client):
    """Default mold parameters target direct 6F flexible catheter + Ecoflex casting with FDM clearance."""
    session_id = _setup_study_bolus_and_tubing(client, "scalp")
    mold_resp = client.post(
        f"/api/study/{session_id}/mold/generate",
        json={},
    )
    assert mold_resp.status_code == 200, mold_resp.text
    data = mold_resp.json()
    stats = data["stats"]

    assert data["all_watertight"] is True
    assert data["tubing_cores_entry"] is None
    assert data["tubing_cores_exit"] is None
    assert stats["include_tubing_cores"] is False
    assert stats["guide_hole_diameter_mm"] == pytest.approx(2.6, abs=0.01)
    assert stats["pin_clearance_mm"] == pytest.approx(0.45, abs=0.01)
