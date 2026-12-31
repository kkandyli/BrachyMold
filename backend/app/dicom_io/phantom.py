"""Synthetic clinical phantoms and real DICOM CT/RTSTRUCT writer for BrachyMold."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import (
    CTImageStorage,
    ExplicitVRLittleEndian,
    RTStructureSetStorage,
    generate_uid,
)
from scipy.ndimage import binary_erosion, distance_transform_edt
from skimage.measure import find_contours

from ..models import RolesConfig


def _hex_to_rgb(hex_color: str) -> list[int]:
    h = hex_color.lstrip("#")
    return [int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)]


def _make_conformal_bolus_mask(
    body_mask_zyx: np.ndarray,
    target_mask_zyx: np.ndarray,
    spacing_xyz: np.ndarray,
    thickness_mm: float = 10.0,
    lateral_margin_mm: float = 14.0,
) -> np.ndarray:
    """Create a realistic pre-drawn Eclipse-style conformal bolus mask via EDT."""
    sampling = (float(spacing_xyz[2]), float(spacing_xyz[1]), float(spacing_xyz[0]))
    out_dist, nearest_idx = distance_transform_edt(
        ~body_mask_zyx, sampling=sampling, return_indices=True
    )
    skin_voxels = body_mask_zyx & ~binary_erosion(body_mask_zyx)

    # Project target to nearest skin voxels
    dist_to_target = distance_transform_edt(~target_mask_zyx, sampling=sampling)
    seed_skin = skin_voxels & (dist_to_target <= 8.0)
    if not np.any(seed_skin):
        # Fallback to closest skin voxel
        skin_dists = np.where(skin_voxels, dist_to_target, np.inf)
        min_d = float(np.min(skin_dists))
        seed_skin = skin_voxels & (dist_to_target <= min_d + 3.0)

    dist_to_seed = distance_transform_edt(~seed_skin, sampling=sampling)
    dilated_skin_patch = skin_voxels & (dist_to_seed <= lateral_margin_mm)

    # Extrude outside body where nearest body voxel is in dilated_skin_patch
    nearest_is_patch = dilated_skin_patch[
        nearest_idx[0], nearest_idx[1], nearest_idx[2]
    ]
    bolus_mask = (out_dist > 0.0) & (out_dist <= thickness_mm) & nearest_is_patch
    return bolus_mask


def generate_phantom(phantom_type: str) -> dict[str, Any]:
    """Generate one of 3 realistic clinical surface brachytherapy phantoms on a 1.0 mm isotropic grid.

    Supported phantom_type values: "scalp", "nose", "forearm".
    All 3D arrays use (nz, ny, nx) axis ordering; origin_xyz and spacing_xyz use [x, y, z] LPS mm.
    """
    ptype = phantom_type.lower().strip()
    if ptype == "scalp":
        return _build_scalp_phantom()
    if ptype == "nose":
        return _build_nose_phantom()
    if ptype == "forearm":
        return _build_forearm_phantom()
    raise ValueError(f"Unknown phantom_type '{phantom_type}'. Expected 'scalp', 'nose', or 'forearm'.")


def _build_scalp_phantom() -> dict[str, Any]:
    """Curved cranial dome (R ~ 75 mm) with superficial vertex CTV, Brain OAR, and Eclipse_Bolus."""
    spacing_xyz = np.array([1.0, 1.0, 1.0], dtype=np.float64)
    origin_xyz = np.array([-76.0, -76.0, -15.0], dtype=np.float64)
    nx, ny, nz = 153, 153, 96  # x:[-76,76], y:[-76,76], z:[-15,80]

    xs = origin_xyz[0] + np.arange(nx, dtype=np.float64) * spacing_xyz[0]
    ys = origin_xyz[1] + np.arange(ny, dtype=np.float64) * spacing_xyz[1]
    zs = origin_xyz[2] + np.arange(nz, dtype=np.float64) * spacing_xyz[2]
    Z, Y, X = np.meshgrid(zs, ys, xs, indexing="ij")

    # Cranial sphere centered at (0, 0, -40), R = 75 mm -> vertex at z = +35 mm
    R = np.sqrt(X**2 + Y**2 + (Z + 40.0) ** 2)
    body = (R <= 75.0) & (Z >= -5.0)
    skull = (R >= 63.0) & (R <= 70.0) & (Z >= -5.0)
    brain = (R <= 62.0) & (Z >= -2.0)

    # Superficial scalp CTV near vertex (~36 x 30 x 6 mm)
    ctv = body & (R >= 69.0) & (((X / 18.0) ** 2 + (Y / 15.0) ** 2) <= 1.0) & (Z > 5.0)

    # Pre-drawn 10 mm conformal Eclipse_Bolus
    eclipse_bolus = (
        (R > 75.0)
        & (R <= 85.0)
        & (((X / 33.0) ** 2 + (Y / 30.0) ** 2) <= 1.0)
        & (Z > 5.0)
    )

    # Realistic CT HU volume
    ct_hu = np.full((nz, ny, nx), -1000, dtype=np.int16)
    ct_hu[body] = 40
    ct_hu[brain] = 35
    ct_hu[skull] = 700
    ct_hu[ctv] = 55
    ct_hu[eclipse_bolus] = 100

    masks_zyx = {
        "Body": body,
        "CTV_Scalp": ctv,
        "Brain": brain,
        "Eclipse_Bolus": eclipse_bolus,
    }
    roi_meta = {
        "Body": {"color": "#94a3b8", "roi_type": "EXTERNAL"},
        "CTV_Scalp": {"color": "#ef4444", "roi_type": "CTV"},
        "Brain": {"color": "#f59e0b", "roi_type": "ORGAN"},
        "Eclipse_Bolus": {"color": "#06b6d4", "roi_type": "BOLUS"},
    }
    roles = RolesConfig(
        body_roi="Body",
        target_roi="CTV_Scalp",
        oar_rois=["Brain"],
        bolus_roi="Eclipse_Bolus",
    )
    return {
        "patient_name": "PHANTOM^SCALP_VERTEX",
        "study_description": "HDR Surface Mold - Curved Cranial Scalp Dome (R=75mm)",
        "ct_hu_zyx": ct_hu,
        "origin_xyz": origin_xyz,
        "spacing_xyz": spacing_xyz,
        "masks_zyx": masks_zyx,
        "roi_meta": roi_meta,
        "roles": roles,
    }


def _build_nose_phantom() -> dict[str, Any]:
    """Curved facial/nasal bridge over cheeks with nasal skin CTV, eyes OARs, and Eclipse_Bolus."""
    spacing_xyz = np.array([1.0, 1.0, 1.0], dtype=np.float64)
    origin_xyz = np.array([-68.0, -88.0, -56.0], dtype=np.float64)
    nx, ny, nz = 137, 131, 113  # x:[-68,68], y:[-88,42], z:[-56,56]

    xs = origin_xyz[0] + np.arange(nx, dtype=np.float64) * spacing_xyz[0]
    ys = origin_xyz[1] + np.arange(ny, dtype=np.float64) * spacing_xyz[1]
    zs = origin_xyz[2] + np.arange(nz, dtype=np.float64) * spacing_xyz[2]
    Z, Y, X = np.meshgrid(zs, ys, xs, indexing="ij")

    # Anterior facial skin surface y_skin(x, z) (DICOM LPS: -Y is anterior)
    y_cheek = -34.0 + ((X / 66.0) ** 2) * 32.0 + ((Z / 68.0) ** 2) * 16.0
    nose_bridge = 15.0 * np.exp(-((X / 15.5) ** 2)) * np.exp(-(((Z + 2.0) / 19.0) ** 2))
    y_skin = y_cheek - nose_bridge

    # Smooth posterior head enclosure inside grid
    head_envelope = ((X / 60.0) ** 2 + ((Y - 8.0) / 48.0) ** 2 + (Z / 48.0) ** 2) <= 1.05
    body = (Y >= y_skin) & (Y <= 34.0) & head_envelope

    # Nasal skin CTV (~34 x 34 x 6 mm draping over the nasal bridge)
    depth_from_skin = Y - y_skin
    ctv = (
        body
        & (depth_from_skin >= 0.0)
        & (depth_from_skin <= 6.0)
        & (((X / 17.0) ** 2 + ((Z + 2.0) / 17.0) ** 2) <= 1.0)
    )

    # Left (+X) and Right (-X) eyes recessed below orbital rim
    left_eye = body & (((X - 30.0) ** 2 + (Y + 12.0) ** 2 + (Z - 15.0) ** 2) <= 11.0**2)
    right_eye = body & (((X + 30.0) ** 2 + (Y + 12.0) ** 2 + (Z - 15.0) ** 2) <= 11.0**2)

    # Nasal/facial bone for realistic CT contrast
    facial_bone = (
        body
        & (depth_from_skin >= 7.0)
        & (depth_from_skin <= 14.0)
        & (~left_eye)
        & (~right_eye)
    )

    eclipse_bolus = _make_conformal_bolus_mask(
        body, ctv, spacing_xyz, thickness_mm=10.0, lateral_margin_mm=12.0
    )

    ct_hu = np.full((nz, ny, nx), -1000, dtype=np.int16)
    ct_hu[body] = 40
    ct_hu[facial_bone] = 680
    ct_hu[left_eye] = 15
    ct_hu[right_eye] = 15
    ct_hu[ctv] = 55
    ct_hu[eclipse_bolus] = 100

    masks_zyx = {
        "Body": body,
        "CTV_Nose": ctv,
        "Left_Eye": left_eye,
        "Right_Eye": right_eye,
        "Eclipse_Bolus": eclipse_bolus,
    }
    roi_meta = {
        "Body": {"color": "#94a3b8", "roi_type": "EXTERNAL"},
        "CTV_Nose": {"color": "#ef4444", "roi_type": "CTV"},
        "Left_Eye": {"color": "#f59e0b", "roi_type": "ORGAN"},
        "Right_Eye": {"color": "#fbbf24", "roi_type": "ORGAN"},
        "Eclipse_Bolus": {"color": "#06b6d4", "roi_type": "BOLUS"},
    }
    roles = RolesConfig(
        body_roi="Body",
        target_roi="CTV_Nose",
        oar_rois=["Left_Eye", "Right_Eye"],
        bolus_roi="Eclipse_Bolus",
    )
    return {
        "patient_name": "PHANTOM^NASAL_BRIDGE",
        "study_description": "HDR Surface Mold - Curved Nasal Bridge & Orbits",
        "ct_hu_zyx": ct_hu,
        "origin_xyz": origin_xyz,
        "spacing_xyz": spacing_xyz,
        "masks_zyx": masks_zyx,
        "roi_meta": roi_meta,
        "roles": roles,
    }


def _build_forearm_phantom() -> dict[str, Any]:
    """Elliptical forearm cylinder (R ~ 42x34 mm) with dorsal superficial CTV, Radius_Ulna OAR, and Eclipse_Bolus."""
    spacing_xyz = np.array([1.0, 1.0, 1.0], dtype=np.float64)
    origin_xyz = np.array([-66.0, -76.0, -62.0], dtype=np.float64)
    nx, ny, nz = 133, 131, 125  # x:[-66,66], y:[-76,54], z:[-62,62]

    xs = origin_xyz[0] + np.arange(nx, dtype=np.float64) * spacing_xyz[0]
    ys = origin_xyz[1] + np.arange(ny, dtype=np.float64) * spacing_xyz[1]
    zs = origin_xyz[2] + np.arange(nz, dtype=np.float64) * spacing_xyz[2]
    Z, Y, X = np.meshgrid(zs, ys, xs, indexing="ij")

    ell = (X / 42.0) ** 2 + (Y / 34.0) ** 2
    body = (ell <= 1.0) & (np.abs(Z) <= 50.0)

    # Dorsal (-Y) superficial CTV (~36 x 40 x 6 mm along curved dorsal forearm)
    in_dist = distance_transform_edt(body, sampling=(1.0, 1.0, 1.0))
    ctv = (
        body
        & (in_dist <= 6.0)
        & (Y < -10.0)
        & (((X / 20.0) ** 2 + (Z / 22.0) ** 2) <= 1.0)
    )

    # Radius and Ulna bones inside forearm
    radius_bone = body & (((X - 14.0) ** 2 + (Y - 2.0) ** 2) <= 7.5**2) & (np.abs(Z) <= 48.0)
    ulna_bone = body & (((X + 14.0) ** 2 + (Y - 2.0) ** 2) <= 7.5**2) & (np.abs(Z) <= 48.0)
    radius_ulna = radius_bone | ulna_bone

    eclipse_bolus = _make_conformal_bolus_mask(
        body, ctv, spacing_xyz, thickness_mm=10.0, lateral_margin_mm=14.0
    )

    ct_hu = np.full((nz, ny, nx), -1000, dtype=np.int16)
    ct_hu[body] = 40
    ct_hu[radius_ulna] = 750
    ct_hu[ctv] = 55
    ct_hu[eclipse_bolus] = 100

    masks_zyx = {
        "Body": body,
        "CTV_Forearm": ctv,
        "Radius_Ulna": radius_ulna,
        "Eclipse_Bolus": eclipse_bolus,
    }
    roi_meta = {
        "Body": {"color": "#94a3b8", "roi_type": "EXTERNAL"},
        "CTV_Forearm": {"color": "#ef4444", "roi_type": "CTV"},
        "Radius_Ulna": {"color": "#f59e0b", "roi_type": "ORGAN"},
        "Eclipse_Bolus": {"color": "#06b6d4", "roi_type": "BOLUS"},
    }
    roles = RolesConfig(
        body_roi="Body",
        target_roi="CTV_Forearm",
        oar_rois=["Radius_Ulna"],
        bolus_roi="Eclipse_Bolus",
    )
    return {
        "patient_name": "PHANTOM^FOREARM_DORSAL",
        "study_description": "HDR Surface Mold - Elliptical Forearm Cylinder (42x34mm)",
        "ct_hu_zyx": ct_hu,
        "origin_xyz": origin_xyz,
        "spacing_xyz": spacing_xyz,
        "masks_zyx": masks_zyx,
        "roi_meta": roi_meta,
        "roles": roles,
    }


def write_phantom_dicom_dir(
    phantom_type: str,
    out_dir: str | Path,
    slice_stride: int = 2,
) -> Path:
    """Write a synthetic clinical phantom out as real, valid DICOM CT slices + RTSTRUCT.dcm.

    Args:
        phantom_type: "scalp", "nose", or "forearm".
        out_dir: Directory where CT_*.dcm and RTSTRUCT.dcm will be created.
        slice_stride: Z-slice subsampling stride (default 2 -> 2.0 mm CT slices for fast I/O).

    Returns:
        Path to out_dir.
    """
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    ph = generate_phantom(phantom_type)
    ct_hu: np.ndarray = ph["ct_hu_zyx"]
    origin_xyz: np.ndarray = ph["origin_xyz"]
    spacing_xyz: np.ndarray = ph["spacing_xyz"]
    masks_zyx: dict[str, np.ndarray] = ph["masks_zyx"]
    roi_meta: dict[str, dict[str, Any]] = ph["roi_meta"]

    nz, ny, nx = ct_hu.shape
    dx, dy, dz_orig = float(spacing_xyz[0]), float(spacing_xyz[1]), float(spacing_xyz[2])
    stride = max(1, int(slice_stride))
    z_indices = list(range(0, nz, stride))
    dz = dz_orig * stride

    study_uid = generate_uid()
    ct_series_uid = generate_uid()
    rt_series_uid = generate_uid()
    for_uid = generate_uid()
    impl_uid = generate_uid()

    slice_sop_uids: dict[int, str] = {}

    for inst_idx, iz in enumerate(z_indices, start=1):
        sop_uid = generate_uid()
        slice_sop_uids[iz] = sop_uid
        z_mm = float(origin_xyz[2] + iz * dz_orig)

        file_meta = FileMetaDataset()
        file_meta.MediaStorageSOPClassUID = CTImageStorage
        file_meta.MediaStorageSOPInstanceUID = sop_uid
        file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        file_meta.ImplementationClassUID = impl_uid

        ds = FileDataset(str(out_path / f"CT_{inst_idx:04d}.dcm"), {}, file_meta=file_meta, preamble=b"\0" * 128)
        ds.SOPClassUID = CTImageStorage
        ds.SOPInstanceUID = sop_uid
        ds.StudyInstanceUID = study_uid
        ds.SeriesInstanceUID = ct_series_uid
        ds.FrameOfReferenceUID = for_uid
        ds.Modality = "CT"
        ds.PatientName = ph["patient_name"]
        ds.PatientID = f"PH_{phantom_type.upper()}"
        ds.StudyDescription = ph["study_description"]
        ds.SeriesDescription = "Synthetic CT"
        ds.InstanceNumber = inst_idx
        ds.ImagePositionPatient = [float(origin_xyz[0]), float(origin_xyz[1]), z_mm]
        ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
        ds.PixelSpacing = [dy, dx]  # DICOM: [row_spacing, col_spacing]
        ds.SliceThickness = dz
        ds.SliceLocation = z_mm
        ds.Rows = ny
        ds.Columns = nx
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 1  # signed int16
        ds.RescaleIntercept = 0.0
        ds.RescaleSlope = 1.0
        ds.RescaleType = "HU"
        ds.PixelData = np.ascontiguousarray(ct_hu[iz], dtype="<i2").tobytes()

        pydicom.dcmwrite(str(out_path / f"CT_{inst_idx:04d}.dcm"), ds, enforce_file_format=True)

    # Build RTSTRUCT referencing the written CT slices
    rt_sop_uid = generate_uid()
    rt_meta = FileMetaDataset()
    rt_meta.MediaStorageSOPClassUID = RTStructureSetStorage
    rt_meta.MediaStorageSOPInstanceUID = rt_sop_uid
    rt_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    rt_meta.ImplementationClassUID = impl_uid

    rt_path = out_path / "RTSTRUCT.dcm"
    rt = FileDataset(str(rt_path), {}, file_meta=rt_meta, preamble=b"\0" * 128)
    rt.SOPClassUID = RTStructureSetStorage
    rt.SOPInstanceUID = rt_sop_uid
    rt.StudyInstanceUID = study_uid
    rt.SeriesInstanceUID = rt_series_uid
    rt.Modality = "RTSTRUCT"
    rt.PatientName = ph["patient_name"]
    rt.PatientID = f"PH_{phantom_type.upper()}"
    rt.StudyDescription = ph["study_description"]
    rt.StructureSetLabel = f"{phantom_type.upper()}_STRUCT"
    rt.StructureSetName = f"{phantom_type.upper()} Phantom Structures"

    # ReferencedFrameOfReferenceSequence
    ref_for = Dataset()
    ref_for.FrameOfReferenceUID = for_uid
    rt.ReferencedFrameOfReferenceSequence = Sequence([ref_for])

    ss_roi_seq = []
    roi_contour_seq = []
    rt_obs_seq = []

    for roi_num, (roi_name, mask_zyx) in enumerate(masks_zyx.items(), start=1):
        meta = roi_meta.get(roi_name, {"color": "#38bdf8", "roi_type": "ORGAN"})

        ss_roi = Dataset()
        ss_roi.ROINumber = roi_num
        ss_roi.ReferencedFrameOfReferenceUID = for_uid
        ss_roi.ROIName = roi_name
        ss_roi.ROIGenerationAlgorithm = "AUTOMATIC"
        ss_roi_seq.append(ss_roi)

        obs = Dataset()
        obs.ObservationNumber = roi_num
        obs.ReferencedROINumber = roi_num
        obs.RTROIInterpretedType = meta.get("roi_type", "ORGAN")
        rt_obs_seq.append(obs)

        rc = Dataset()
        rc.ReferencedROINumber = roi_num
        rc.ROIDisplayColor = _hex_to_rgb(meta.get("color", "#38bdf8"))
        contours_list = []

        for iz in z_indices:
            slice_mask = mask_zyx[iz]
            if not np.any(slice_mask):
                continue
            z_mm = float(origin_xyz[2] + iz * dz_orig)
            # Pad by 1 pixel to ensure contours touching image border are closed
            padded = np.pad(slice_mask.astype(np.float32), 1, mode="constant", constant_values=0.0)
            found = find_contours(padded, 0.5)
            for poly in found:
                if len(poly) < 3:
                    continue
                # Shift back by -1 from padding; poly is (row, col)
                rows = poly[:, 0] - 1.0
                cols = poly[:, 1] - 1.0
                xs_mm = origin_xyz[0] + cols * dx
                ys_mm = origin_xyz[1] + rows * dy

                # Flatten to [x0, y0, z0, x1, y1, z1, ...]
                pts = np.empty(len(poly) * 3, dtype=np.float64)
                pts[0::3] = np.round(xs_mm, 3)
                pts[1::3] = np.round(ys_mm, 3)
                pts[2::3] = round(z_mm, 3)

                c_ds = Dataset()
                c_ds.ContourGeometricType = "CLOSED_PLANAR"
                c_ds.NumberOfContourPoints = len(poly)
                c_ds.ContourData = [float(v) for v in pts]

                ref_img = Dataset()
                ref_img.ReferencedSOPClassUID = CTImageStorage
                ref_img.ReferencedSOPInstanceUID = slice_sop_uids[iz]
                c_ds.ContourImageSequence = Sequence([ref_img])

                contours_list.append(c_ds)

        rc.ContourSequence = Sequence(contours_list)
        roi_contour_seq.append(rc)

    rt.StructureSetROISequence = Sequence(ss_roi_seq)
    rt.ROIContourSequence = Sequence(roi_contour_seq)
    rt.RTROIObservationsSequence = Sequence(rt_obs_seq)

    pydicom.dcmwrite(str(rt_path), rt, enforce_file_format=True)
    return out_path
