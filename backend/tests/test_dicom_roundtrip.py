"""End-to-end DICOM CT + RTSTRUCT upload, HU, sorting, and 2D MPR slice tests."""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

import numpy as np
import pytest


def _decode_hu_slice(slice_payload: dict) -> np.ndarray:
    raw = base64.b64decode(slice_payload["hu_base64_int16"])
    width = slice_payload["width"]
    height = slice_payload["height"]
    assert len(raw) == width * height * 2, (
        f"Expected {width * height * 2} bytes for int16 slice ({width}x{height}), got {len(raw)}"
    )
    return np.frombuffer(raw, dtype="<i2").reshape((height, width))


def test_health_endpoint(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.parametrize("phantom_type", ["scalp", "nose"])
def test_dicom_directory_roundtrip_upload(client, tmp_path: Path, phantom_type: str):
    from app.dicom_io.phantom import write_phantom_dicom_dir

    dicom_dir = tmp_path / f"{phantom_type}_dicom"
    dicom_dir.mkdir(parents=True, exist_ok=True)
    write_phantom_dicom_dir(phantom_type, str(dicom_dir))

    dcm_files = sorted(dicom_dir.rglob("*.dcm"))
    assert len(dcm_files) >= 10, f"Expected CT slices + RTSTRUCT .dcm files, found {len(dcm_files)}"

    multipart_files = [
        ("files", (p.name, p.read_bytes(), "application/dicom"))
        for p in dcm_files
    ]
    resp = client.post("/api/study/upload", files=multipart_files)
    assert resp.status_code == 200, f"Upload failed: {resp.status_code} {resp.text}"
    summary = resp.json()

    session_id = summary["session_id"]
    assert session_id
    nz, ny, nx = summary["dimensions"]
    assert nz > 20 and ny > 20 and nx > 20
    dx, dy, dz = summary["spacing_mm"]
    assert all(0.5 <= s <= 3.0 for s in (dx, dy, dz))

    # Verify ROIs were parsed from RTSTRUCT and rasterized
    roi_names = {r["name"] for r in summary["rois"]}
    assert len(roi_names) >= 3, f"Expected Body/Target/OAR/Bolus ROIs, got {roi_names}"
    assert summary["roles"]["body_roi"] is not None
    assert summary["roles"]["target_roi"] is not None
    assert len(summary["structure_meshes"]) >= 2

    # Verify axial slice sorting (monotonically changing slice_pos_mm)
    mid_z = nz // 2
    indices = [max(0, mid_z - 5), mid_z, min(nz - 1, mid_z + 5)]
    positions = []
    hu_slices = []
    for idx in indices:
        s_resp = client.get(
            f"/api/study/{session_id}/slice",
            params={"plane": "axial", "index": idx},
        )
        assert s_resp.status_code == 200, s_resp.text
        data = s_resp.json()
        assert data["plane"] == "axial"
        assert data["index"] == idx
        assert data["max_index"] == nz - 1
        positions.append(data["slice_pos_mm"])
        hu_slices.append(_decode_hu_slice(data))

    assert positions[0] < positions[1] < positions[2], (
        f"Expected strictly increasing axial slice_pos_mm, got {positions}"
    )
    assert np.isclose(positions[1] - positions[0], (indices[1] - indices[0]) * dz, atol=0.25)

    # Verify realistic HU values across the sampled volume (air ~ -1000, tissue ~ +40+)
    hu_stack = np.stack(hu_slices, axis=0)
    assert hu_stack.min() <= -800, f"Expected air HU near -1000, got min={hu_stack.min()}"
    assert hu_stack.max() >= 30, f"Expected tissue/bolus/bone HU >= 30, got max={hu_stack.max()}"

    # Verify all 3 MPR planes (axial, sagittal, coronal)
    plane_expected_max = {"axial": nz - 1, "sagittal": nx - 1, "coronal": ny - 1}
    any_contours = False
    for plane, expected_max in plane_expected_max.items():
        mid = expected_max // 2
        s_resp = client.get(
            f"/api/study/{session_id}/slice",
            params={"plane": plane, "index": mid},
        )
        assert s_resp.status_code == 200, f"{plane} slice failed: {s_resp.text}"
        s_data = s_resp.json()
        assert s_data["plane"] == plane
        assert s_data["max_index"] == expected_max
        assert len(s_data["pixel_spacing_mm"]) == 2
        assert isinstance(s_data["track_intersections"], list)
        hu = _decode_hu_slice(s_data)
        assert hu.shape == (s_data["height"], s_data["width"])
        if s_data["contours"]:
            any_contours = True
            for roi_name, contour_info in s_data["contours"].items():
                assert "color" in contour_info
                assert "polygons" in contour_info
                assert isinstance(contour_info["polygons"], list)
    assert any_contours, "Expected at least one mid-slice to contain RTSTRUCT contours"


def test_dicom_zip_upload_and_roles_update(client, tmp_path: Path):
    from app.dicom_io.phantom import write_phantom_dicom_dir

    dicom_dir = tmp_path / "forearm_dicom"
    dicom_dir.mkdir(parents=True, exist_ok=True)
    write_phantom_dicom_dir("forearm", str(dicom_dir))

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(dicom_dir.rglob("*.dcm")):
            zf.write(p, arcname=p.name)
    zip_bytes = zip_buf.getvalue()

    resp = client.post(
        "/api/study/upload",
        files=[("files", ("forearm_study.zip", zip_bytes, "application/zip"))],
    )
    assert resp.status_code == 200, f"ZIP upload failed: {resp.status_code} {resp.text}"
    summary = resp.json()
    session_id = summary["session_id"]

    # Update roles explicitly via POST /roles
    roles = summary["roles"]
    r_resp = client.post(f"/api/study/{session_id}/roles", json=roles)
    assert r_resp.status_code == 200, r_resp.text
    updated = r_resp.json()
    assert updated["session_id"] == session_id
    assert updated["roles"]["body_roi"] == roles["body_roi"]
    assert updated["roles"]["target_roi"] == roles["target_roi"]
