"""Tests for geodesic surface-conforming tubing generation and interactive editing."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.spatial import cKDTree


def _setup_study_with_bolus(client, phantom_type: str = "scalp") -> str:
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
    return session_id


def _mean_track_direction(tracks: list[dict]) -> np.ndarray:
    dirs = []
    for t in tracks:
        pts = np.asarray(t["points"], dtype=np.float64)
        vec = pts[-1] - pts[0]
        norm = np.linalg.norm(vec)
        if norm > 1e-6:
            dirs.append(vec / norm)
    assert dirs, "No valid track directions"
    mean_dir = np.mean(dirs, axis=0)
    return mean_dir / np.linalg.norm(mean_dir)


def _adjacent_track_spacings_mm(tracks: list[dict]) -> list[float]:
    spacings = []
    for t1, t2 in zip(tracks[:-1], tracks[1:]):
        p1 = np.asarray(t1["points"], dtype=np.float64)
        p2 = np.asarray(t2["points"], dtype=np.float64)
        # Focus on central 60% of track to avoid boundary trimming artifacts
        n1 = len(p1)
        lo, hi = max(0, int(0.2 * n1)), max(1, int(0.8 * n1))
        mid_p1 = p1[lo:hi]
        tree = cKDTree(p2)
        dists, _ = tree.query(mid_p1)
        spacings.append(float(np.median(dists)))
    return spacings


@pytest.mark.parametrize("phantom_type", ["scalp", "forearm"])
def test_tubing_spacing_depth_angle_and_curvature(client, phantom_type: str):
    session_id = _setup_study_with_bolus(client, phantom_type)

    base_cfg = {
        "spacing_mm": 5.0,
        "depth_mm": 5.0,
        "angle_deg": 0.0,
        "lateral_offset_mm": 0.0,
        "coverage_margin_mm": 5.0,
        "catheter_od_mm": 2.0,
        "min_bend_radius_mm": 15.0,
        "extension_mm": 18.0,
        "reverse_direction": False,
    }

    resp_0 = client.post(f"/api/study/{session_id}/tubing/generate", json=base_cfg)
    assert resp_0.status_code == 200, resp_0.text
    data_0 = resp_0.json()
    tracks_0 = data_0["tracks"]
    assert len(tracks_0) >= 3, f"Expected >= 3 tracks on {phantom_type}, got {len(tracks_0)}"

    # Verify adjacent track spacing is close to 5.0 mm (±1.0 mm)
    spacings = _adjacent_track_spacings_mm(tracks_0)
    median_spacing = float(np.median(spacings))
    assert abs(median_spacing - 5.0) <= 1.0, (
        f"{phantom_type}: expected adjacent spacing 5.0 ± 1.0 mm, got median={median_spacing:.2f} "
        f"(all={spacings})"
    )

    # Verify mean skin standoff depth is 5.0 ± 0.8 mm and curvature is physically plausible
    for t in tracks_0:
        assert abs(t["mean_skin_dist_mm"] - 5.0) <= 0.8, (
            f"{phantom_type} track {t['channel_number']}: mean_skin_dist_mm={t['mean_skin_dist_mm']:.2f}"
        )
        assert t["active_length_mm"] > 10.0
        assert t["total_length_mm"] > t["active_length_mm"]
        assert 10.0 <= t["min_bend_radius_mm"] <= 1000.0, (
            f"{phantom_type} track {t['channel_number']}: implausible min_bend_radius_mm={t['min_bend_radius_mm']}"
        )

    assert abs(data_0["summary"]["mean_skin_dist_mm"] - 5.0) <= 0.8

    # Verify angle_deg=90 rotates track directions by ~90 degrees
    cfg_90 = {**base_cfg, "angle_deg": 90.0}
    resp_90 = client.post(f"/api/study/{session_id}/tubing/generate", json=cfg_90)
    assert resp_90.status_code == 200, resp_90.text
    data_90 = resp_90.json()
    tracks_90 = data_90["tracks"]
    assert len(tracks_90) >= 3

    dir_0 = _mean_track_direction(tracks_0)
    dir_90 = _mean_track_direction(tracks_90)
    dot = abs(float(np.clip(np.dot(dir_0, dir_90), -1.0, 1.0)))
    angle_between_deg = float(np.degrees(np.arccos(dot)))
    assert 75.0 <= angle_between_deg <= 105.0, (
        f"{phantom_type}: expected ~90 deg track rotation between angle_deg=0 and 90, "
        f"got {angle_between_deg:.1f} deg"
    )

    # On curved scalp dome (R~75mm) or forearm cylinder (R~34-42mm), at least one
    # orientation (0 or 90) curves appreciably over the anatomy with R_min < 250 mm.
    min_r_0 = min(t["min_bend_radius_mm"] for t in tracks_0)
    min_r_90 = min(t["min_bend_radius_mm"] for t in tracks_90)
    assert min(min_r_0, min_r_90) < 250.0, (
        f"{phantom_type}: expected finite curved bend radius < 250 mm, got min(0°={min_r_0}, 90°={min_r_90})"
    )


def test_tubing_interactive_endpoints(client):
    session_id = _setup_study_with_bolus(client, "scalp")

    gen_resp = client.post(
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
    assert gen_resp.status_code == 200, gen_resp.text
    initial_tracks = gen_resp.json()["tracks"]
    initial_count = len(initial_tracks)
    assert initial_count >= 3

    target_track = initial_tracks[initial_count // 2]
    track_id = target_track["id"]

    # 1. PUT /tubing/track/{id}: control point drag with snap_to_depth=True
    orig_cps = [list(pt) for pt in target_track["control_points"]]
    mid_idx = len(orig_cps) // 2
    dragged_cps = [list(pt) for pt in orig_cps]
    dragged_cps[mid_idx][0] += 2.5
    dragged_cps[mid_idx][1] += 1.5
    dragged_cps[mid_idx][2] += 4.0  # Pull off surface; snap_to_depth=True should pull back

    put_resp = client.put(
        f"/api/study/{session_id}/tubing/track/{track_id}",
        json={"control_points": dragged_cps, "snap_to_depth": True},
    )
    assert put_resp.status_code == 200, put_resp.text
    put_data = put_resp.json()
    updated_track = put_data["track"]
    assert updated_track["id"] == track_id
    assert abs(updated_track["mean_skin_dist_mm"] - 5.0) <= 1.0, (
        f"Expected snapped track near 5.0 mm depth, got {updated_track['mean_skin_dist_mm']:.2f}"
    )
    updated_pts = np.asarray(updated_track["points"], dtype=np.float64)
    orig_pts = np.asarray(target_track["points"], dtype=np.float64)
    changed = (updated_pts.shape != orig_pts.shape) or (not np.allclose(updated_pts, orig_pts, atol=1e-3))
    assert changed, "Expected track points to update after control point drag"
    assert not np.allclose(updated_track["control_points"][mid_idx], orig_cps[mid_idx], atol=0.5), (
        "Expected dragged middle control point to move noticeably"
    )

    # 2. POST /tubing/track/{id}/shift
    before_depth = updated_track["mean_skin_dist_mm"]
    shift_resp = client.post(
        f"/api/study/{session_id}/tubing/track/{track_id}/shift",
        json={"lateral_mm": 2.0, "depth_mm": 1.2},
    )
    assert shift_resp.status_code == 200, shift_resp.text
    shifted_track = shift_resp.json()["track"]
    assert shifted_track["mean_skin_dist_mm"] > before_depth + 0.5, (
        f"Expected depth shift +1.2 mm to increase mean_skin_dist_mm from {before_depth:.2f}, "
        f"got {shifted_track['mean_skin_dist_mm']:.2f}"
    )

    # 3. POST /tubing/add
    add_resp = client.post(
        f"/api/study/{session_id}/tubing/add",
        json={"lateral_offset_mm": 1.5, "depth_mm": 5.0},
    )
    assert add_resp.status_code == 200, add_resp.text
    added_data = add_resp.json()
    assert len(added_data["tracks"]) == initial_count + 1
    assert added_data["summary"]["channel_count"] == initial_count + 1

    # 4. DELETE /tubing/track/{id}
    del_id = added_data["tracks"][-1]["id"]
    del_resp = client.delete(f"/api/study/{session_id}/tubing/track/{del_id}")
    assert del_resp.status_code == 200, del_resp.text
    after_del = del_resp.json()
    assert len(after_del["tracks"]) == initial_count
    assert all(t["id"] != del_id for t in after_del["tracks"])

    # 5. POST /tubing/reverse
    before_first_pts = [t["points"][0] for t in after_del["tracks"]]
    before_last_pts = [t["points"][-1] for t in after_del["tracks"]]

    rev_resp = client.post(f"/api/study/{session_id}/tubing/reverse")
    assert rev_resp.status_code == 200, rev_resp.text
    rev_tracks = rev_resp.json()["tracks"]
    assert len(rev_tracks) == initial_count
    for t, old_first, old_last in zip(rev_tracks, before_first_pts, before_last_pts):
        assert np.allclose(t["points"][0], old_last, atol=1e-4)
        assert np.allclose(t["points"][-1], old_first, atol=1e-4)
