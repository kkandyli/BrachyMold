"""DICOM CT + RTSTRUCT loader, XOR contour rasterizer, isotropic resampler, and 2D MPR slicer."""

from __future__ import annotations

import base64
import io
import zipfile
from typing import Any

import numpy as np
import pydicom
from scipy.ndimage import binary_fill_holes, label, map_coordinates
from skimage.draw import polygon as draw_polygon
from skimage.measure import find_contours

from ..models import RolesConfig, SliceContour, SliceResponse, TrackIntersection


DEFAULT_PALETTE = [
    "#38bdf8",
    "#f59e0b",
    "#a855f7",
    "#10b981",
    "#ec4899",
    "#eab308",
    "#6366f1",
    "#14b8a6",
]


def _rgb_to_hex(rgb: Any, fallback: str) -> str:
    try:
        vals = [int(round(float(v))) for v in rgb]
        if len(vals) >= 3:
            r, g, b = (max(0, min(255, c)) for c in vals[:3])
            return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        pass
    return fallback


def _expand_uploads(files: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """Unpack any uploaded .zip archives into a flat list of (filename, bytes)."""
    expanded: list[tuple[str, bytes]] = []
    for fname, data in files:
        if not data:
            continue
        is_zip = fname.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(data))
        if is_zip:
            try:
                with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        if "__MACOSX" in info.filename or info.filename.rsplit("/", 1)[-1].startswith("._"):
                            continue
                        expanded.append((info.filename, zf.read(info.filename)))
                continue
            except zipfile.BadZipFile:
                pass
        expanded.append((fname, data))
    return expanded


def infer_roles(roi_meta: dict[str, dict[str, Any]], masks_zyx: dict[str, np.ndarray]) -> RolesConfig:
    """Heuristically assign Body, Target, Bolus, and OAR roles from DICOM ROI names & types."""
    body_roi: str | None = None
    target_roi: str | None = None
    bolus_roi: str | None = None
    oar_rois: list[str] = []

    non_empty = [name for name, m in masks_zyx.items() if np.any(m)]
    if not non_empty:
        non_empty = list(masks_zyx.keys())

    for name in non_empty:
        meta = roi_meta.get(name, {})
        rtype = str(meta.get("roi_type", "")).upper()
        lname = name.lower()

        if body_roi is None and (
            rtype == "EXTERNAL"
            or any(k in lname for k in ("body", "external", "skin", "patient", "outer"))
        ):
            body_roi = name
            continue

        if bolus_roi is None and (
            rtype == "BOLUS"
            or any(k in lname for k in ("bolus", "mold", "flab", "applicator"))
        ):
            bolus_roi = name
            continue

        if target_roi is None and (
            rtype in ("CTV", "PTV", "GTV")
            or any(k in lname for k in ("ctv", "ptv", "gtv", "target", "tumor", "lesion"))
        ):
            target_roi = name
            continue

    for name in non_empty:
        if name in (body_roi, target_roi, bolus_roi):
            continue
        meta = roi_meta.get(name, {})
        rtype = str(meta.get("roi_type", "")).upper()
        lname = name.lower()
        # Do not auto-classify secondary target volumes or support/marker ROIs as OARs
        if rtype in ("CTV", "PTV", "GTV", "EXTERNAL", "BOLUS", "SUPPORT", "FIXATION", "MARKER"):
            continue
        if any(
            k in lname
            for k in (
                "ctv",
                "ptv",
                "gtv",
                "target",
                "tumor",
                "lesion",
                "edema",
                "couch",
                "table",
                "support",
                "marker",
                "fiducial",
                "wire",
                "bolus",
                "body",
                "external",
            )
        ):
            continue
        oar_rois.append(name)

    return RolesConfig(
        body_roi=body_roi,
        target_roi=target_roi,
        oar_rois=oar_rois,
        bolus_roi=bolus_roi,
    )


def _auto_segment_body(ct_hu_zyx: np.ndarray) -> np.ndarray:
    """Fallback body segmentation from CT HU when no Body ROI is present."""
    mask = ct_hu_zyx > -300
    if not np.any(mask):
        return mask
    labeled, num = label(mask)
    if num > 1:
        counts = np.bincount(labeled.ravel())
        counts[0] = 0
        mask = labeled == int(np.argmax(counts))
    for iz in range(mask.shape[0]):
        if np.any(mask[iz]):
            mask[iz] = binary_fill_holes(mask[iz])
    return mask


def load_dicom_files(
    files: list[tuple[str, bytes]],
    target_spacing_mm: float = 1.0,
    padding_mm: float = 35.0,
) -> dict[str, Any]:
    """Parse uploaded DICOM CT + RTSTRUCT files and resample to a 1.0 mm isotropic LPS grid.

    Returns a dictionary matching the inputs of SessionStore.create().
    """
    expanded = _expand_uploads(files)
    ct_datasets: list[pydicom.Dataset] = []
    rtstruct_datasets: list[pydicom.Dataset] = []

    for _fname, raw in expanded:
        try:
            ds = pydicom.dcmread(io.BytesIO(raw), force=True)
        except Exception:
            continue
        modality = str(getattr(ds, "Modality", "")).upper().strip()
        if modality == "CT" and hasattr(ds, "PixelData"):
            ct_datasets.append(ds)
        elif modality == "RTSTRUCT" or hasattr(ds, "ROIContourSequence"):
            rtstruct_datasets.append(ds)

    if not ct_datasets:
        raise ValueError("No valid DICOM CT slices found in uploaded files.")

    # Extract orientation cosines from first CT slice
    first = ct_datasets[0]
    iop = [float(v) for v in getattr(first, "ImageOrientationPatient", [1, 0, 0, 0, 1, 0])]
    row_cos = np.array(iop[0:3], dtype=np.float64)  # direction along columns (ix)
    col_cos = np.array(iop[3:6], dtype=np.float64)  # direction along rows (iy)
    row_cos /= np.linalg.norm(row_cos) + 1e-12
    col_cos /= np.linalg.norm(col_cos) + 1e-12
    slice_normal = np.cross(row_cos, col_cos)
    slice_normal /= np.linalg.norm(slice_normal) + 1e-12

    # Sort CT slices along slice_normal
    slice_entries: list[tuple[float, pydicom.Dataset, np.ndarray]] = []
    for ds in ct_datasets:
        ipp = np.array(
            [float(v) for v in getattr(ds, "ImagePositionPatient", [0.0, 0.0, 0.0])],
            dtype=np.float64,
        )
        pos = float(np.dot(ipp, slice_normal))
        slice_entries.append((pos, ds, ipp))
    slice_entries.sort(key=lambda item: item[0])

    # Deduplicate slices with identical positions
    dedup_entries: list[tuple[float, pydicom.Dataset, np.ndarray]] = []
    for entry in slice_entries:
        if not dedup_entries or abs(entry[0] - dedup_entries[-1][0]) > 1e-3:
            dedup_entries.append(entry)
    slice_entries = dedup_entries

    nz_raw = len(slice_entries)
    ref_ds = slice_entries[0][1]
    ny_raw = int(ref_ds.Rows)
    nx_raw = int(ref_ds.Columns)

    pixel_spacing = [float(v) for v in getattr(ref_ds, "PixelSpacing", [1.0, 1.0])]
    dy_raw = pixel_spacing[0]  # row spacing
    dx_raw = pixel_spacing[1]  # col spacing

    if nz_raw > 1:
        diffs = np.diff([e[0] for e in slice_entries])
        dz_raw = float(np.median(diffs))
        if dz_raw <= 1e-3:
            dz_raw = float(getattr(ref_ds, "SliceThickness", 1.0) or 1.0)
    else:
        dz_raw = float(getattr(ref_ds, "SliceThickness", 1.0) or 1.0)

    # Assemble raw HU volume (nz_raw, ny_raw, nx_raw)
    ct_raw = np.empty((nz_raw, ny_raw, nx_raw), dtype=np.float32)
    slice_positions = np.empty(nz_raw, dtype=np.float64)
    for iz, (pos, ds, _ipp) in enumerate(slice_entries):
        arr = ds.pixel_array.astype(np.float32)
        slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
        intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
        ct_raw[iz] = arr * slope + intercept
        slice_positions[iz] = pos

    ipp0 = slice_entries[0][2]

    # Affine mapping raw voxel (ix, iy, iz) -> LPS (x, y, z):
    # p_lps = ipp0 + A @ [ix, iy, iz]^T
    A = np.column_stack([row_cos * dx_raw, col_cos * dy_raw, slice_normal * dz_raw])
    A_inv = np.linalg.inv(A)

    # Rasterize RTSTRUCT contours onto raw CT grid using XOR rule
    masks_raw: dict[str, np.ndarray] = {}
    roi_meta: dict[str, dict[str, Any]] = {}

    for rt_ds in rtstruct_datasets:
        roi_num_to_name: dict[int, str] = {}
        roi_num_to_type: dict[int, str] = {}

        for ss_roi in getattr(rt_ds, "StructureSetROISequence", []):
            rnum = int(ss_roi.ROINumber)
            rname = str(getattr(ss_roi, "ROIName", f"ROI_{rnum}")).strip() or f"ROI_{rnum}"
            roi_num_to_name[rnum] = rname

        for obs in getattr(rt_ds, "RTROIObservationsSequence", []):
            rnum = int(obs.ReferencedROINumber)
            rtype = str(getattr(obs, "RTROIInterpretedType", "ORGAN")).strip() or "ORGAN"
            roi_num_to_type[rnum] = rtype

        for idx, rc in enumerate(getattr(rt_ds, "ROIContourSequence", [])):
            rnum = int(rc.ReferencedROINumber)
            rname = roi_num_to_name.get(rnum, f"ROI_{rnum}")
            fallback_color = DEFAULT_PALETTE[idx % len(DEFAULT_PALETTE)]
            color_hex = _rgb_to_hex(getattr(rc, "ROIDisplayColor", None), fallback_color)
            rtype = roi_num_to_type.get(rnum, "ORGAN")

            mask = masks_raw.get(rname)
            if mask is None:
                mask = np.zeros((nz_raw, ny_raw, nx_raw), dtype=bool)
                masks_raw[rname] = mask
            roi_meta[rname] = {"color": color_hex, "roi_type": rtype}

            for contour in getattr(rc, "ContourSequence", []):
                cdata = getattr(contour, "ContourData", None)
                if not cdata or len(cdata) < 9:
                    continue
                pts = np.asarray(cdata, dtype=np.float64).reshape(-1, 3)
                # Map LPS -> raw voxel (ix, iy, iz)
                vox = (pts - ipp0) @ A_inv.T
                # Find closest slice using exact slice_positions along slice_normal
                mean_pos = float(np.mean(pts @ slice_normal))
                iz_idx = int(np.argmin(np.abs(slice_positions - mean_pos)))
                if abs(slice_positions[iz_idx] - mean_pos) > max(dz_raw * 0.75, 1.5):
                    continue

                cols = vox[:, 0]
                rows = vox[:, 1]
                rr, cc = draw_polygon(rows, cols, shape=(ny_raw, nx_raw))
                if len(rr) > 0:
                    # XOR rule properly handles interior holes and nested islands
                    mask[iz_idx, rr, cc] ^= True

    # Ensure there is always a Body ROI if none was found
    roles_raw = infer_roles(roi_meta, masks_raw)
    if roles_raw.body_roi is None:
        auto_body = _auto_segment_body(ct_raw)
        if np.any(auto_body):
            masks_raw["Body"] = auto_body
            roi_meta["Body"] = {"color": "#94a3b8", "roi_type": "EXTERNAL"}
            roles_raw.body_roi = "Body"

    # Compute LPS bounding box of Body + Target + Bolus (or all non-empty ROIs / CT)
    bbox_pts_list: list[np.ndarray] = []
    priority_rois = [
        r for r in (roles_raw.body_roi, roles_raw.target_roi, roles_raw.bolus_roi) if r and r in masks_raw
    ]
    if not priority_rois:
        priority_rois = list(masks_raw.keys())

    for rname in priority_rois:
        m = masks_raw[rname]
        if not np.any(m):
            continue
        zz, yy, xx = np.nonzero(m)
        corners_vox = np.array(
            [
                [xx.min(), yy.min(), zz.min()],
                [xx.max(), yy.max(), zz.max()],
            ],
            dtype=np.float64,
        )
        # Convert all 8 bounding corners in case of oblique orientation
        xs_c = [xx.min(), xx.max()]
        ys_c = [yy.min(), yy.max()]
        zs_c = [zz.min(), zz.max()]
        all_c = np.array(
            [[x, y, z] for x in xs_c for y in ys_c for z in zs_c], dtype=np.float64
        )
        bbox_pts_list.append(ipp0 + all_c @ A.T)

    if bbox_pts_list:
        all_pts = np.vstack(bbox_pts_list)
        min_lps = np.min(all_pts, axis=0) - padding_mm
        max_lps = np.max(all_pts, axis=0) + padding_mm
    else:
        corners_vox = np.array(
            [[x, y, z] for x in (0, nx_raw - 1) for y in (0, ny_raw - 1) for z in (0, nz_raw - 1)],
            dtype=np.float64,
        )
        all_pts = ipp0 + corners_vox @ A.T
        min_lps = np.min(all_pts, axis=0)
        max_lps = np.max(all_pts, axis=0)

    # Round origin cleanly to integer mm for crisp isotropic grid alignment
    iso_step = float(target_spacing_mm)
    origin_iso = np.floor(min_lps)
    extent = max_lps - origin_iso
    nx_iso = max(8, int(np.ceil(extent[0] / iso_step)) + 1)
    ny_iso = max(8, int(np.ceil(extent[1] / iso_step)) + 1)
    nz_iso = max(8, int(np.ceil(extent[2] / iso_step)) + 1)

    # Guard against excessively huge grids (e.g. >240 per axis on giant clinical CTs)
    max_dim = max(nx_iso, ny_iso, nz_iso)
    if max_dim > 240:
        iso_step = round(iso_step * (max_dim / 240.0), 3)
        nx_iso = max(8, int(np.ceil(extent[0] / iso_step)) + 1)
        ny_iso = max(8, int(np.ceil(extent[1] / iso_step)) + 1)
        nz_iso = max(8, int(np.ceil(extent[2] / iso_step)) + 1)

    spacing_iso = np.array([iso_step, iso_step, iso_step], dtype=np.float64)

    # Check if raw CT is axis-aligned standard LPS (fast separable resample) or general affine
    is_axis_aligned = (
        np.allclose(np.abs(row_cos), [1, 0, 0], atol=1e-3)
        and np.allclose(np.abs(col_cos), [0, 1, 0], atol=1e-3)
        and np.allclose(np.abs(slice_normal), [0, 0, 1], atol=1e-3)
    )

    xs_iso = origin_iso[0] + np.arange(nx_iso, dtype=np.float64) * iso_step
    ys_iso = origin_iso[1] + np.arange(ny_iso, dtype=np.float64) * iso_step
    zs_iso = origin_iso[2] + np.arange(nz_iso, dtype=np.float64) * iso_step

    if is_axis_aligned:
        # Compute 1D fractional voxel indices along each axis
        # For standard [1,0,0],[0,1,0],[0,0,1]: ix = (x - ipp0[0]) / (row_cos[0]*dx_raw)
        ix_1d = (xs_iso - ipp0[0]) / (row_cos[0] * dx_raw)
        iy_1d = (ys_iso - ipp0[1]) / (col_cos[1] * dy_raw)
        iz_1d = (zs_iso - ipp0[2]) / (slice_normal[2] * dz_raw)
        IZ, IY, IX = np.meshgrid(iz_1d, iy_1d, ix_1d, indexing="ij")
        coords = np.array([IZ, IY, IX], dtype=np.float32)
    else:
        ZZ, YY, XX = np.meshgrid(zs_iso, ys_iso, xs_iso, indexing="ij")
        lps_pts = np.stack([XX, YY, ZZ], axis=-1).reshape(-1, 3)
        vox_pts = (lps_pts - ipp0) @ A_inv.T
        IX = vox_pts[:, 0].reshape(nz_iso, ny_iso, nx_iso)
        IY = vox_pts[:, 1].reshape(nz_iso, ny_iso, nx_iso)
        IZ = vox_pts[:, 2].reshape(nz_iso, ny_iso, nx_iso)
        coords = np.array([IZ, IY, IX], dtype=np.float32)

    ct_iso = map_coordinates(ct_raw, coords, order=1, mode="constant", cval=-1000.0)
    ct_iso_i16 = np.clip(np.rint(ct_iso), -1024, 3071).astype(np.int16)

    masks_iso: dict[str, np.ndarray] = {}
    for rname, m_raw in masks_raw.items():
        if not np.any(m_raw):
            masks_iso[rname] = np.zeros((nz_iso, ny_iso, nx_iso), dtype=bool)
            continue
        m_interp = map_coordinates(
            m_raw.astype(np.float32), coords, order=1, mode="constant", cval=0.0
        )
        masks_iso[rname] = m_interp >= 0.5

    roles = infer_roles(roi_meta, masks_iso)
    patient_name = str(getattr(ref_ds, "PatientName", "ANONYMOUS")).strip() or "ANONYMOUS"
    study_desc = str(getattr(ref_ds, "StudyDescription", "DICOM CT + RTSTRUCT")).strip() or "DICOM CT + RTSTRUCT"

    return {
        "patient_name": patient_name,
        "study_description": study_desc,
        "ct_hu_zyx": ct_iso_i16,
        "origin_xyz": origin_iso,
        "spacing_xyz": spacing_iso,
        "masks_zyx": masks_iso,
        "roi_meta": roi_meta,
        "roles": roles,
    }


def _role_for_roi(session: Any, roi_name: str) -> str:
    if roi_name == session.roles.body_roi:
        return "body"
    if roi_name == session.roles.target_roi:
        return "target"
    if roi_name == session.roles.bolus_roi or roi_name == "Generated_Bolus":
        return "bolus"
    if roi_name in session.roles.oar_rois:
        return "oar"
    return "other"


def extract_mpr_slice(session: Any, plane: str, index: int) -> SliceResponse:
    """Extract a 2D MPR slice (axial, sagittal, or coronal) with HU base64, ROI contours, and track crossings."""
    ct = session.ct_hu_zyx
    nz, ny, nx = ct.shape
    dx, dy, dz = (
        float(session.spacing_xyz[0]),
        float(session.spacing_xyz[1]),
        float(session.spacing_xyz[2]),
    )
    x0, y0, z0 = (
        float(session.origin_xyz[0]),
        float(session.origin_xyz[1]),
        float(session.origin_xyz[2]),
    )

    plane_l = plane.lower()
    if plane_l == "axial":
        max_index = nz - 1
        idx = max(0, min(max_index, int(index)))
        slice_2d = ct[idx, :, :]  # (ny, nx): row=iy, col=ix
        height, width = ny, nx
        pixel_spacing = (dx, dy)
        slice_pos_mm = z0 + idx * dz
        plane_axis = 2  # Z
        plane_tol = dz * 0.6

        def slice_mask_2d(mask_3d: np.ndarray) -> np.ndarray:
            return mask_3d[idx, :, :]

        def lps_to_uv(pt: np.ndarray) -> tuple[float, float]:
            u = (float(pt[0]) - x0) / dx
            v = (float(pt[1]) - y0) / dy
            return (u, v)

    elif plane_l == "sagittal":
        max_index = nx - 1
        idx = max(0, min(max_index, int(index)))
        slice_2d = ct[::-1, :, idx]  # (nz, ny): row=(nz-1-iz), col=iy
        height, width = nz, ny
        pixel_spacing = (dy, dz)
        slice_pos_mm = x0 + idx * dx
        plane_axis = 0  # X
        plane_tol = dx * 0.6

        def slice_mask_2d(mask_3d: np.ndarray) -> np.ndarray:
            return mask_3d[::-1, :, idx]

        def lps_to_uv(pt: np.ndarray) -> tuple[float, float]:
            u = (float(pt[1]) - y0) / dy
            v = (nz - 1) - (float(pt[2]) - z0) / dz
            return (u, v)

    elif plane_l == "coronal":
        max_index = ny - 1
        idx = max(0, min(max_index, int(index)))
        slice_2d = ct[::-1, idx, :]  # (nz, nx): row=(nz-1-iz), col=ix
        height, width = nz, nx
        pixel_spacing = (dx, dz)
        slice_pos_mm = y0 + idx * dy
        plane_axis = 1  # Y
        plane_tol = dy * 0.6

        def slice_mask_2d(mask_3d: np.ndarray) -> np.ndarray:
            return mask_3d[::-1, idx, :]

        def lps_to_uv(pt: np.ndarray) -> tuple[float, float]:
            u = (float(pt[0]) - x0) / dx
            v = (nz - 1) - (float(pt[2]) - z0) / dz
            return (u, v)

    else:
        raise ValueError(f"Unsupported plane '{plane}'. Expected 'axial', 'sagittal', or 'coronal'.")

    raw_bytes = np.ascontiguousarray(slice_2d, dtype="<i2").tobytes()
    hu_b64 = base64.b64encode(raw_bytes).decode("ascii")

    # Extract 2D polygons for all ROI masks (+ active bolus mask for both generate & import modes)
    contours_out: dict[str, SliceContour] = {}
    masks_to_draw: list[tuple[str, np.ndarray, str, str]] = []
    active_bolus_drawn = False
    for rname, m3d in session.masks_zyx.items():
        meta = session.roi_meta.get(rname, {})
        color = str(meta.get("color", "#38bdf8"))
        role = _role_for_roi(session, rname)
        if (
            session.bolus_mask_zyx is not None
            and session.bolus_mode == "import"
            and rname == session.roles.bolus_roi
        ):
            masks_to_draw.append((rname, session.bolus_mask_zyx, color, "bolus"))
            active_bolus_drawn = True
        else:
            masks_to_draw.append((rname, m3d, color, role))

    if session.bolus_mask_zyx is not None and not active_bolus_drawn:
        masks_to_draw.append(("Generated_Bolus", session.bolus_mask_zyx, "#06b6d4", "bolus"))

    for rname, m3d, color, role in masks_to_draw:
        m2d = slice_mask_2d(m3d)
        if not np.any(m2d):
            continue
        raw_contours = find_contours(m2d.astype(np.float32), 0.5)
        polys: list[list[list[float]]] = []
        for c in raw_contours:
            if len(c) < 3:
                continue
            # Subsample dense contours lightly while preserving crisp edges
            step = 1 if len(c) <= 120 else 2
            pts_uv = [[round(float(col), 2), round(float(row), 2)] for row, col in c[::step]]
            polys.append(pts_uv)
        if polys:
            contours_out[rname] = SliceContour(color=color, role=role, polygons=polys)

    # Intersect active catheter tracks with this slice plane
    track_intersections: list[TrackIntersection] = []
    for tr in session.tracks:
        pts_list = tr.get("points") or tr.get("extended_points") or []
        if len(pts_list) < 2:
            continue
        pts = np.asarray(pts_list, dtype=np.float64)
        diffs = pts[:, plane_axis] - slice_pos_mm
        found_uvs: list[tuple[float, float]] = []

        for i in range(len(pts) - 1):
            d0, d1 = float(diffs[i]), float(diffs[i + 1])
            if (d0 <= 0.0 <= d1) or (d1 <= 0.0 <= d0):
                denom = d1 - d0
                t = 0.0 if abs(denom) < 1e-9 else (-d0 / denom)
                t = max(0.0, min(1.0, t))
                p_hit = pts[i] + t * (pts[i + 1] - pts[i])
                uv = lps_to_uv(p_hit)
                if not any((uv[0] - x) ** 2 + (uv[1] - y) ** 2 < 2.25 for x, y in found_uvs):
                    found_uvs.append(uv)

        # If no segment crossed, check if track runs in-plane within half a voxel
        if not found_uvs:
            abs_d = np.abs(diffs)
            min_i = int(np.argmin(abs_d))
            if abs_d[min_i] <= plane_tol:
                found_uvs.append(lps_to_uv(pts[min_i]))

        for u, v in found_uvs:
            if -1.0 <= u <= width + 1.0 and -1.0 <= v <= height + 1.0:
                track_intersections.append(
                    TrackIntersection(
                        track_id=str(tr["id"]),
                        channel_number=int(tr["channel_number"]),
                        u=round(u, 2),
                        v=round(v, 2),
                        bend_warning=bool(tr.get("bend_warning", False)),
                    )
                )

    return SliceResponse(
        plane=plane_l,  # type: ignore[arg-type]
        index=idx,
        max_index=max_index,
        slice_pos_mm=round(slice_pos_mm, 3),
        width=width,
        height=height,
        pixel_spacing_mm=(round(pixel_spacing[0], 4), round(pixel_spacing[1], 4)),
        hu_base64_int16=hu_b64,
        contours=contours_out,
        track_intersections=track_intersections,
    )
