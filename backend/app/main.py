"""FastAPI application wiring DICOM I/O, conformal bolus, geodesic tubing, and split mold export."""

from __future__ import annotations

from typing import Any, Optional
import re

import numpy as np
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from starlette.datastructures import UploadFile as StarletteUploadFile

from .dicom_io import loader, phantom
from .models import (
    BolusBrushRequest,
    BolusRequest,
    BolusResponse,
    CatheterTrack,
    MeshPayload,
    MoldGenerateRequest,
    MoldResponse,
    ROIInfo,
    RolesConfig,
    SavedSessionInfo,
    SessionSaveResponse,
    SessionSnapshotResponse,
    SliceResponse,
    StudySummary,
    TrackAddRequest,
    TrackListResponse,
    TrackReverseResponse,
    TrackShiftRequest,
    TrackSingleResponse,
    TrackUpdateRequest,
    TubingGenerateRequest,
    TubingResponse,
    TubingSummary,
    UIStateUpdateRequest,
)
from .state import MAX_BOLUS_UNDO_DEPTH, StudySession, session_store

app = FastAPI(
    title="BrachyMold API",
    description="HDR Surface Mold Brachytherapy Bolus, Geodesic Tubing, and Split Mold Workstation API",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "*",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_geometry_modules():
    """Import geometry modules lazily so core modules can load independently if needed."""
    from .geometry import bolus, mesh_utils, mold, tubing

    return mesh_utils, bolus, tubing, mold


def _get_session_or_404(session_id: str) -> StudySession:
    session = session_store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return session


def _oar_masks(session: StudySession) -> dict[str, np.ndarray] | None:
    oars = {
        name: session.masks_zyx[name]
        for name in session.roles.oar_rois
        if name in session.masks_zyx and np.any(session.masks_zyx[name])
    }
    return oars if oars else None


def _ensure_structure_meshes(session: StudySession) -> None:
    mesh_utils, _, _, _ = _get_geometry_modules()
    for roi_name, mask in session.masks_zyx.items():
        if roi_name in session.structure_meshes:
            continue
        if not np.any(mask):
            continue
        color = str(session.roi_meta.get(roi_name, {}).get("color", "#94a3b8"))
        try:
            mesh = mesh_utils.mask_to_mesh(
                mask,
                session.origin_xyz,
                session.spacing_xyz,
                smooth_iters=6,
                level=0.5,
            )
            session.structure_meshes[roi_name] = mesh_utils.mesh_to_payload(
                mesh, roi_name, color
            )
        except Exception:
            continue


def _build_study_summary(session: StudySession) -> StudySummary:
    _ensure_structure_meshes(session)
    nz, ny, nx = session.ct_hu_zyx.shape
    rois = [
        ROIInfo(
            name=roi_name,
            color=str(session.roi_meta.get(roi_name, {}).get("color", "#38bdf8")),
            roi_type=str(session.roi_meta.get(roi_name, {}).get("roi_type", "ORGAN")),
            voxel_count=int(np.count_nonzero(mask)),
        )
        for roi_name, mask in session.masks_zyx.items()
    ]
    structure_meshes = {
        k: MeshPayload(**v) if isinstance(v, dict) else v
        for k, v in session.structure_meshes.items()
    }
    return StudySummary(
        session_id=session.session_id,
        patient_name=session.patient_name,
        study_description=session.study_description,
        dimensions=(int(nz), int(ny), int(nx)),
        spacing_mm=(
            float(session.spacing_xyz[0]),
            float(session.spacing_xyz[1]),
            float(session.spacing_xyz[2]),
        ),
        origin_mm=(
            float(session.origin_xyz[0]),
            float(session.origin_xyz[1]),
            float(session.origin_xyz[2]),
        ),
        rois=rois,
        roles=session.roles,
        structure_meshes=structure_meshes,
    )


def _compute_tubing_summary(tracks: list[dict[str, Any]]) -> TubingSummary:
    if not tracks:
        return TubingSummary(
            channel_count=0,
            min_bend_radius_mm=999.0,
            warning_count=0,
            mean_skin_dist_mm=0.0,
        )
    min_r = min(float(t.get("min_bend_radius_mm", 999.0)) for t in tracks)
    warnings = sum(1 for t in tracks if bool(t.get("bend_warning", False)))
    mean_skin = float(np.mean([float(t.get("mean_skin_dist_mm", 0.0)) for t in tracks]))
    return TubingSummary(
        channel_count=len(tracks),
        min_bend_radius_mm=round(min_r, 2),
        warning_count=warnings,
        mean_skin_dist_mm=round(mean_skin, 2),
    )


def _renumber_tracks(tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for idx, tr in enumerate(tracks, start=1):
        tr["channel_number"] = idx
    return tracks


def _to_vec3_list(val: Any, fallback: list[float]) -> list[float]:
    if val is None:
        return list(fallback)
    arr = np.asarray(val, dtype=np.float64).reshape(-1)
    if arr.size < 3:
        return list(fallback)
    return [round(float(arr[0]), 5), round(float(arr[1]), 5), round(float(arr[2]), 5)]


def _invalidate_bolus_downstream(session: StudySession) -> None:
    session.tracks = []
    session.part_a_mesh = None
    session.part_b_mesh = None
    session.positive_bolus_mesh = None
    session.tubing_cores_entry_mesh = None
    session.tubing_cores_exit_mesh = None


def _build_bolus_response_from_session(
    session: StudySession,
    mesh_utils: Any,
) -> Optional[BolusResponse]:
    if session.bolus_mesh is None or session.bolus_mask_zyx is None:
        return None
    payload_dict = mesh_utils.mesh_to_payload(session.bolus_mesh, "Bolus", "#06b6d4")
    stats = session.bolus_stats or {}
    volume_ml = float(stats.get("volume_ml", payload_dict["volume_ml"]))
    surface_area_cm2 = float(
        stats.get("surface_area_cm2", payload_dict["surface_area_cm2"])
    )
    is_watertight = bool(stats.get("is_watertight", payload_dict["is_watertight"]))
    mode = str(session.bolus_mode or stats.get("mode") or "generate")
    undo_depth = len(session.bolus_undo_stack)
    redo_depth = len(session.bolus_redo_stack)
    return BolusResponse(
        mesh=MeshPayload(**payload_dict),
        volume_ml=round(volume_ml, 3),
        surface_area_cm2=round(surface_area_cm2, 2),
        is_watertight=is_watertight,
        mode=mode,
        can_undo=undo_depth > 0,
        can_redo=redo_depth > 0,
        undo_depth=undo_depth,
        redo_depth=redo_depth,
    )


def _build_tubing_response_from_session(session: StudySession) -> Optional[TubingResponse]:
    if not session.tracks:
        return None
    return TubingResponse(
        tracks=[CatheterTrack(**t) for t in session.tracks],
        mean_normal=_to_vec3_list(session.mean_normal, [0.0, 0.0, 1.0]),
        tangent_u=_to_vec3_list(session.tangent_u, [1.0, 0.0, 0.0]),
        tangent_v=_to_vec3_list(session.tangent_v, [0.0, 1.0, 0.0]),
        surface_centroid=_to_vec3_list(session.surface_centroid, [0.0, 0.0, 0.0]),
        summary=_compute_tubing_summary(session.tracks),
    )


def _build_mold_response_from_session(
    session: StudySession,
    mesh_utils: Any,
) -> Optional[MoldResponse]:
    if (
        session.part_a_mesh is None
        or session.part_b_mesh is None
        or session.positive_bolus_mesh is None
    ):
        return None
    part_a_payload = mesh_utils.mesh_to_payload(
        session.part_a_mesh, "Mold_Part_A_Base", "#3b82f6"
    )
    part_b_payload = mesh_utils.mesh_to_payload(
        session.part_b_mesh, "Mold_Part_B_Lid", "#a855f7"
    )
    pos_payload = mesh_utils.mesh_to_payload(
        session.positive_bolus_mesh, "Positive_Bolus_Lumen", "#06b6d4"
    )
    cores_entry_payload = (
        mesh_utils.mesh_to_payload(
            session.tubing_cores_entry_mesh, "Tubing_Cores_Entry", "#059669"
        )
        if session.tubing_cores_entry_mesh is not None
        and len(session.tubing_cores_entry_mesh.faces) > 0
        else None
    )
    cores_exit_payload = (
        mesh_utils.mesh_to_payload(
            session.tubing_cores_exit_mesh, "Tubing_Cores_Exit", "#d97706"
        )
        if session.tubing_cores_exit_mesh is not None
        and len(session.tubing_cores_exit_mesh.faces) > 0
        else None
    )
    stats = dict(session.mold_stats or {})
    all_watertight = bool(
        stats.get(
            "all_watertight",
            part_a_payload["is_watertight"]
            and part_b_payload["is_watertight"]
            and pos_payload["is_watertight"]
            and (cores_entry_payload is None or cores_entry_payload["is_watertight"])
            and (cores_exit_payload is None or cores_exit_payload["is_watertight"]),
        )
    )
    cavity_vol = float(stats.get("bolus_cavity_volume_ml", pos_payload["volume_ml"]))
    return MoldResponse(
        part_a=MeshPayload(**part_a_payload),
        part_b=MeshPayload(**part_b_payload),
        positive_bolus=MeshPayload(**pos_payload),
        tubing_cores_entry=(
            MeshPayload(**cores_entry_payload)
            if cores_entry_payload is not None
            else None
        ),
        tubing_cores_exit=(
            MeshPayload(**cores_exit_payload)
            if cores_exit_payload is not None
            else None
        ),
        explode_direction=_to_vec3_list(session.explode_direction, [0.0, 0.0, 1.0]),
        core_entry_explode_direction=_to_vec3_list(
            session.core_entry_explode_direction, [-1.0, 0.0, 0.0]
        ),
        core_exit_explode_direction=_to_vec3_list(
            session.core_exit_explode_direction, [1.0, 0.0, 0.0]
        ),
        bolus_cavity_volume_ml=round(cavity_vol, 3),
        all_watertight=all_watertight,
        stats=stats,
    )


def _build_session_snapshot(session: StudySession) -> SessionSnapshotResponse:
    mesh_utils, _, _, _ = _get_geometry_modules()
    study = _build_study_summary(session)
    bolus = _build_bolus_response_from_session(session, mesh_utils)
    tubing = _build_tubing_response_from_session(session)
    mold = _build_mold_response_from_session(session, mesh_utils)
    return SessionSnapshotResponse(
        study=study,
        bolus=bolus,
        tubing=tubing,
        mold=mold,
        ui_state=dict(session.ui_state or {}),
        saved_at=session.updated_at,
    )


def _clear_mold_state(session: StudySession) -> bool:
    had_mold = any(
        getattr(session, attr, None) is not None
        for attr in (
            "part_a_mesh",
            "part_b_mesh",
            "positive_bolus_mesh",
            "tubing_cores_entry_mesh",
            "tubing_cores_exit_mesh",
        )
    )
    session.part_a_mesh = None
    session.part_b_mesh = None
    session.positive_bolus_mesh = None
    session.tubing_cores_entry_mesh = None
    session.tubing_cores_exit_mesh = None
    return had_mold


@app.get("/api/sessions", response_model=list[SavedSessionInfo])
def list_saved_sessions() -> list[SavedSessionInfo]:
    return [SavedSessionInfo(**item) for item in session_store.list_saved()]


@app.delete("/api/sessions/{session_id}")
def delete_saved_session(session_id: str) -> dict[str, str]:
    deleted = session_store.delete(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return {"status": "deleted"}


@app.post("/api/sessions/import-project", response_model=SessionSnapshotResponse)
async def import_project(file: UploadFile = File(...)) -> SessionSnapshotResponse:
    raw_bytes = await file.read()
    try:
        session = session_store.import_project(raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Failed to import .bmold project: {exc}"
        ) from exc
    return _build_session_snapshot(session)


@app.get("/api/study/{session_id}/snapshot", response_model=SessionSnapshotResponse)
def get_study_snapshot(session_id: str) -> SessionSnapshotResponse:
    session = _get_session_or_404(session_id)
    return _build_session_snapshot(session)


@app.put("/api/study/{session_id}/ui-state", response_model=SessionSaveResponse)
def update_study_ui_state(
    session_id: str, req: UIStateUpdateRequest
) -> SessionSaveResponse:
    session = _get_session_or_404(session_id)
    saved_at = session_store.save_ui_state(session, req.ui_state)
    return SessionSaveResponse(session_id=session.session_id, saved_at=saved_at)


@app.post("/api/study/{session_id}/save", response_model=SessionSaveResponse)
def save_study_now(
    session_id: str, req: Optional[UIStateUpdateRequest] = None
) -> SessionSaveResponse:
    session = _get_session_or_404(session_id)
    if req is not None and req.ui_state:
        session.ui_state.update(req.ui_state)
    saved_at = session_store.save(
        session,
        save_sdf=session.skin_sdf_zyx is not None,
        save_arrays=True,
    )
    return SessionSaveResponse(session_id=session.session_id, saved_at=saved_at)


@app.get("/api/study/{session_id}/export-project")
def export_project(session_id: str) -> Response:
    session = _get_session_or_404(session_id)
    data = session_store.export_project(session)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", session.patient_name or "study").strip("_")
    filename = f"{slug or 'study'}_brachymold.bmold"
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _build_bolus_response(
    session: StudySession,
    result: dict[str, Any],
    mode: str,
    mesh_utils: Any,
) -> BolusResponse:
    bolus_mesh = result["mesh"]
    payload_dict = mesh_utils.mesh_to_payload(bolus_mesh, "Bolus", "#06b6d4")
    volume_ml = float(result.get("volume_ml", payload_dict["volume_ml"]))
    surface_area_cm2 = float(
        result.get("surface_area_cm2", payload_dict["surface_area_cm2"])
    )
    is_watertight = bool(result.get("is_watertight", payload_dict["is_watertight"]))
    session.bolus_stats = {
        "mode": mode,
        "volume_ml": volume_ml,
        "surface_area_cm2": surface_area_cm2,
        "is_watertight": is_watertight,
    }
    undo_depth = len(session.bolus_undo_stack)
    redo_depth = len(session.bolus_redo_stack)
    return BolusResponse(
        mesh=MeshPayload(**payload_dict),
        volume_ml=round(volume_ml, 3),
        surface_area_cm2=round(surface_area_cm2, 2),
        is_watertight=is_watertight,
        mode=mode,
        can_undo=undo_depth > 0,
        can_redo=redo_depth > 0,
        undo_depth=undo_depth,
        redo_depth=redo_depth,
    )


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/study/phantom/{phantom_type}", response_model=StudySummary)
def load_phantom_study(phantom_type: str) -> StudySummary:
    try:
        data = phantom.generate_phantom(phantom_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    session = session_store.create(**data)
    return _build_study_summary(session)


@app.post("/api/study/upload", response_model=StudySummary)
async def upload_dicom_study(request: Request) -> StudySummary:
    # Support full CT + RTSTRUCT directory uploads with >1000 slices
    form = await request.form(max_files=5000, max_fields=5000)
    uploaded = [
        item
        for item in form.getlist("files")
        if isinstance(item, (UploadFile, StarletteUploadFile))
    ]
    if not uploaded:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    raw_files: list[tuple[str, bytes]] = []
    for f in uploaded:
        content = await f.read()
        raw_files.append((f.filename or "upload.dcm", content))

    try:
        data = loader.load_dicom_files(raw_files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Failed to parse DICOM files: {exc}"
        ) from exc

    session = session_store.create(**data)
    return _build_study_summary(session)


@app.post("/api/study/{session_id}/roles", response_model=StudySummary)
def update_study_roles(session_id: str, roles: RolesConfig) -> StudySummary:
    session = _get_session_or_404(session_id)

    for label, roi in (
        ("body_roi", roles.body_roi),
        ("target_roi", roles.target_roi),
        ("bolus_roi", roles.bolus_roi),
    ):
        if roi is not None and roi not in session.masks_zyx:
            raise HTTPException(
                status_code=400, detail=f"Unknown {label} '{roi}' in study."
            )
    for oar in roles.oar_rois:
        if oar not in session.masks_zyx:
            raise HTTPException(
                status_code=400, detail=f"Unknown OAR '{oar}' in study."
            )

    body_changed = roles.body_roi != session.roles.body_roi
    session.roles = roles
    if body_changed:
        session.skin_sdf_zyx = None
        session.bolus_mask_zyx = None
        session.bolus_mesh = None
        session.bolus_mode = None
        session.bolus_stats = {}
        session.bolus_config = {}
        session.bolus_undo_stack.clear()
        session.bolus_redo_stack.clear()
        _invalidate_bolus_downstream(session)

    session_store.save(session, save_sdf=body_changed, save_arrays=body_changed)
    return _build_study_summary(session)


@app.get("/api/study/{session_id}/slice", response_model=SliceResponse)
def get_mpr_slice(
    session_id: str,
    plane: str = Query(default="axial", pattern="^(axial|sagittal|coronal)$"),
    index: int = Query(default=0, ge=0),
) -> SliceResponse:
    session = _get_session_or_404(session_id)
    try:
        return loader.extract_mpr_slice(session, plane=plane, index=index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/study/{session_id}/bolus", response_model=BolusResponse)
def build_bolus(session_id: str, req: BolusRequest) -> BolusResponse:
    session = _get_session_or_404(session_id)
    mesh_utils, bolus_mod, _, _ = _get_geometry_modules()

    body_roi = session.roles.body_roi
    if not body_roi or body_roi not in session.masks_zyx:
        raise HTTPException(
            status_code=400, detail="A Body ROI must be assigned before creating a bolus."
        )
    body_mask = session.masks_zyx[body_roi]

    if req.mode == "generate":
        target_roi = session.roles.target_roi
        if not target_roi or target_roi not in session.masks_zyx:
            raise HTTPException(
                status_code=400,
                detail="A Target ROI must be assigned before generating a conformal bolus.",
            )
        target_mask = session.masks_zyx[target_roi]
        result = bolus_mod.generate_conformal_bolus(
            body_mask_zyx=body_mask,
            target_mask_zyx=target_mask,
            origin_xyz=session.origin_xyz,
            spacing_xyz=session.spacing_xyz,
            thickness_mm=req.thickness_mm,
            lateral_margin_mm=req.lateral_margin_mm,
            smooth_iters=req.smooth_iters,
            oar_masks_zyx=_oar_masks(session),
            oar_exclusion_mm=req.oar_exclusion_mm,
        )
    elif req.mode == "import":
        bolus_roi = req.bolus_roi or session.roles.bolus_roi
        if not bolus_roi or bolus_roi not in session.masks_zyx:
            raise HTTPException(
                status_code=400,
                detail="Select a valid Eclipse Bolus ROI to import.",
            )
        session.roles.bolus_roi = bolus_roi
        result = bolus_mod.reconstruct_eclipse_bolus(
            bolus_mask_zyx=session.masks_zyx[bolus_roi],
            body_mask_zyx=body_mask,
            origin_xyz=session.origin_xyz,
            spacing_xyz=session.spacing_xyz,
            smooth_iters=req.smooth_iters,
        )
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported bolus mode '{req.mode}'.")

    bolus_mesh = result["mesh"]
    session.bolus_mask_zyx = np.array(result["mask_zyx"], dtype=bool, copy=True)
    session.bolus_mesh = bolus_mesh
    session.skin_sdf_zyx = np.asarray(result["skin_sdf_zyx"], dtype=np.float32)
    session.bolus_mode = req.mode
    session.bolus_smooth_iters = int(req.smooth_iters)
    session.bolus_config = req.model_dump()
    session.bolus_undo_stack.clear()
    session.bolus_redo_stack.clear()

    # Invalidate downstream tubing and mold state
    _invalidate_bolus_downstream(session)

    resp = _build_bolus_response(session, result, req.mode, mesh_utils)
    session_store.save(session, save_sdf=True, save_arrays=True)
    return resp


@app.post("/api/study/{session_id}/bolus/brush", response_model=BolusResponse)
def brush_bolus(session_id: str, req: BolusBrushRequest) -> BolusResponse:
    session = _get_session_or_404(session_id)
    mesh_utils, bolus_mod, _, _ = _get_geometry_modules()

    if session.bolus_mask_zyx is None:
        raise HTTPException(
            status_code=400,
            detail="Generate or import a bolus before editing with the brush.",
        )

    body_roi = session.roles.body_roi
    body_mask = session.masks_zyx.get(body_roi) if body_roi else None
    smooth_iters = (
        int(req.smooth_iters)
        if req.smooth_iters is not None
        else int(session.bolus_smooth_iters)
    )

    try:
        result = bolus_mod.apply_bolus_brush_stroke(
            bolus_mask_zyx=session.bolus_mask_zyx,
            body_mask_zyx=body_mask,
            skin_sdf_zyx=session.skin_sdf_zyx,
            origin_xyz=session.origin_xyz,
            spacing_xyz=session.spacing_xyz,
            plane=req.plane,
            slice_index=req.slice_index,
            points_uv=req.points_uv,
            action=req.action,
            brush_mode=req.brush_mode,
            radius_mm=req.radius_mm,
            clip_to_body=req.clip_to_body,
            smooth_iters=smooth_iters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    session.bolus_undo_stack.append(session.bolus_mask_zyx.copy())
    if len(session.bolus_undo_stack) > MAX_BOLUS_UNDO_DEPTH:
        del session.bolus_undo_stack[:-MAX_BOLUS_UNDO_DEPTH]
    session.bolus_redo_stack.clear()

    session.bolus_mask_zyx = np.array(result["mask_zyx"], dtype=bool, copy=True)
    session.bolus_mesh = result["mesh"]
    _invalidate_bolus_downstream(session)

    mode = session.bolus_mode or "generate"
    resp = _build_bolus_response(session, result, mode, mesh_utils)
    session_store.save(session, save_sdf=False, save_arrays=True)
    return resp


@app.post("/api/study/{session_id}/bolus/undo", response_model=BolusResponse)
def undo_bolus(session_id: str) -> BolusResponse:
    session = _get_session_or_404(session_id)
    mesh_utils, bolus_mod, _, _ = _get_geometry_modules()

    if session.bolus_mask_zyx is None or not session.bolus_undo_stack:
        raise HTTPException(status_code=400, detail="Nothing to undo.")

    candidate_mask = session.bolus_undo_stack[-1]
    try:
        result = bolus_mod.rebuild_bolus_from_mask(
            bolus_mask_zyx=candidate_mask,
            origin_xyz=session.origin_xyz,
            spacing_xyz=session.spacing_xyz,
            smooth_iters=session.bolus_smooth_iters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    restored_mask = session.bolus_undo_stack.pop()
    session.bolus_redo_stack.append(session.bolus_mask_zyx.copy())
    if len(session.bolus_redo_stack) > MAX_BOLUS_UNDO_DEPTH:
        del session.bolus_redo_stack[:-MAX_BOLUS_UNDO_DEPTH]

    session.bolus_mask_zyx = np.array(restored_mask, dtype=bool, copy=True)
    session.bolus_mesh = result["mesh"]
    _invalidate_bolus_downstream(session)

    mode = session.bolus_mode or "generate"
    resp = _build_bolus_response(session, result, mode, mesh_utils)
    session_store.save(session, save_sdf=False, save_arrays=True)
    return resp


@app.post("/api/study/{session_id}/bolus/redo", response_model=BolusResponse)
def redo_bolus(session_id: str) -> BolusResponse:
    session = _get_session_or_404(session_id)
    mesh_utils, bolus_mod, _, _ = _get_geometry_modules()

    if session.bolus_mask_zyx is None or not session.bolus_redo_stack:
        raise HTTPException(status_code=400, detail="Nothing to redo.")

    candidate_mask = session.bolus_redo_stack[-1]
    try:
        result = bolus_mod.rebuild_bolus_from_mask(
            bolus_mask_zyx=candidate_mask,
            origin_xyz=session.origin_xyz,
            spacing_xyz=session.spacing_xyz,
            smooth_iters=session.bolus_smooth_iters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    restored_mask = session.bolus_redo_stack.pop()
    session.bolus_undo_stack.append(session.bolus_mask_zyx.copy())
    if len(session.bolus_undo_stack) > MAX_BOLUS_UNDO_DEPTH:
        del session.bolus_undo_stack[:-MAX_BOLUS_UNDO_DEPTH]

    session.bolus_mask_zyx = np.array(restored_mask, dtype=bool, copy=True)
    session.bolus_mesh = result["mesh"]
    _invalidate_bolus_downstream(session)

    mode = session.bolus_mode or "generate"
    resp = _build_bolus_response(session, result, mode, mesh_utils)
    session_store.save(session, save_sdf=False, save_arrays=True)
    return resp


@app.post("/api/study/{session_id}/tubing/generate", response_model=TubingResponse)
def generate_tubing(session_id: str, req: TubingGenerateRequest) -> TubingResponse:
    session = _get_session_or_404(session_id)
    _, _, tubing_mod, _ = _get_geometry_modules()

    if session.bolus_mask_zyx is None or session.skin_sdf_zyx is None:
        raise HTTPException(
            status_code=400,
            detail="Generate or import a bolus before planning catheter tracks.",
        )
    target_roi = session.roles.target_roi
    if not target_roi or target_roi not in session.masks_zyx:
        raise HTTPException(
            status_code=400,
            detail="A Target ROI must be assigned before generating catheter tracks.",
        )

    config = req.model_dump()
    try:
        result = tubing_mod.generate_surface_tracks(
            bolus_mask_zyx=session.bolus_mask_zyx,
            target_mask_zyx=session.masks_zyx[target_roi],
            skin_sdf_zyx=session.skin_sdf_zyx,
            origin_xyz=session.origin_xyz,
            spacing_xyz=session.spacing_xyz,
            config=config,
            oar_masks_zyx=_oar_masks(session),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    tracks = _renumber_tracks(list(result["tracks"]))
    session.tracks = tracks
    session.tubing_config = config
    session.mean_normal = np.asarray(result["mean_normal"], dtype=np.float64)
    session.tangent_u = np.asarray(result["tangent_u"], dtype=np.float64)
    session.tangent_v = np.asarray(result["tangent_v"], dtype=np.float64)
    session.surface_centroid = np.asarray(result["surface_centroid"], dtype=np.float64)

    # Invalidate stale mold
    had_mold = _clear_mold_state(session)
    session_store.save(session, save_sdf=False, save_arrays=had_mold)

    return TubingResponse(
        tracks=[CatheterTrack(**t) for t in tracks],
        mean_normal=_to_vec3_list(session.mean_normal, [0.0, 0.0, 1.0]),
        tangent_u=_to_vec3_list(session.tangent_u, [1.0, 0.0, 0.0]),
        tangent_v=_to_vec3_list(session.tangent_v, [0.0, 1.0, 0.0]),
        surface_centroid=_to_vec3_list(session.surface_centroid, [0.0, 0.0, 0.0]),
        summary=_compute_tubing_summary(tracks),
    )


@app.put("/api/study/{session_id}/tubing/track/{track_id}", response_model=TrackSingleResponse)
def update_single_track(
    session_id: str, track_id: str, req: TrackUpdateRequest
) -> TrackSingleResponse:
    session = _get_session_or_404(session_id)
    _, _, tubing_mod, _ = _get_geometry_modules()

    if session.bolus_mask_zyx is None or session.skin_sdf_zyx is None:
        raise HTTPException(status_code=400, detail="No active bolus in session.")

    idx = next((i for i, t in enumerate(session.tracks) if t["id"] == track_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail=f"Track '{track_id}' not found.")

    cfg = session.tubing_config
    updated = tubing_mod.refit_track_from_control_points(
        track=session.tracks[idx],
        new_control_points=req.control_points,
        skin_sdf_zyx=session.skin_sdf_zyx,
        bolus_mask_zyx=session.bolus_mask_zyx,
        origin_xyz=session.origin_xyz,
        spacing_xyz=session.spacing_xyz,
        target_depth_mm=float(cfg.get("depth_mm", 5.0)),
        snap_to_depth=req.snap_to_depth,
        min_bend_radius_mm=float(cfg.get("min_bend_radius_mm", 15.0)),
        extension_mm=float(cfg.get("extension_mm", 18.0)),
        oar_masks_zyx=_oar_masks(session),
    )
    session.tracks[idx] = updated
    had_mold = _clear_mold_state(session)
    session_store.save(session, save_sdf=False, save_arrays=had_mold)
    return TrackSingleResponse(
        track=CatheterTrack(**updated),
        summary=_compute_tubing_summary(session.tracks),
    )


@app.post(
    "/api/study/{session_id}/tubing/track/{track_id}/shift",
    response_model=TrackSingleResponse,
)
def shift_track(
    session_id: str, track_id: str, req: TrackShiftRequest
) -> TrackSingleResponse:
    session = _get_session_or_404(session_id)
    _, _, tubing_mod, _ = _get_geometry_modules()

    if session.bolus_mask_zyx is None or session.skin_sdf_zyx is None:
        raise HTTPException(status_code=400, detail="No active bolus in session.")

    idx = next((i for i, t in enumerate(session.tracks) if t["id"] == track_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail=f"Track '{track_id}' not found.")

    cfg = session.tubing_config
    tangent_v = (
        session.tangent_v
        if session.tangent_v is not None
        else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    )
    updated = tubing_mod.shift_single_track(
        track=session.tracks[idx],
        lateral_mm=req.lateral_mm,
        depth_mm=req.depth_mm,
        tangent_v=tangent_v,
        skin_sdf_zyx=session.skin_sdf_zyx,
        bolus_mask_zyx=session.bolus_mask_zyx,
        origin_xyz=session.origin_xyz,
        spacing_xyz=session.spacing_xyz,
        min_bend_radius_mm=float(cfg.get("min_bend_radius_mm", 15.0)),
        extension_mm=float(cfg.get("extension_mm", 18.0)),
        oar_masks_zyx=_oar_masks(session),
    )
    session.tracks[idx] = updated
    had_mold = _clear_mold_state(session)
    session_store.save(session, save_sdf=False, save_arrays=had_mold)
    return TrackSingleResponse(
        track=CatheterTrack(**updated),
        summary=_compute_tubing_summary(session.tracks),
    )


@app.delete("/api/study/{session_id}/tubing/track/{track_id}", response_model=TrackListResponse)
def delete_track(session_id: str, track_id: str) -> TrackListResponse:
    session = _get_session_or_404(session_id)
    before = len(session.tracks)
    session.tracks = [t for t in session.tracks if t["id"] != track_id]
    if len(session.tracks) == before:
        raise HTTPException(status_code=404, detail=f"Track '{track_id}' not found.")
    _renumber_tracks(session.tracks)
    had_mold = _clear_mold_state(session)
    session_store.save(session, save_sdf=False, save_arrays=had_mold)
    return TrackListResponse(
        tracks=[CatheterTrack(**t) for t in session.tracks],
        summary=_compute_tubing_summary(session.tracks),
    )


@app.post("/api/study/{session_id}/tubing/add", response_model=TrackListResponse)
def add_track(session_id: str, req: TrackAddRequest) -> TrackListResponse:
    session = _get_session_or_404(session_id)
    _, _, tubing_mod, _ = _get_geometry_modules()

    if session.bolus_mask_zyx is None or session.skin_sdf_zyx is None:
        raise HTTPException(status_code=400, detail="No active bolus in session.")
    target_roi = session.roles.target_roi
    if not target_roi or target_roi not in session.masks_zyx:
        raise HTTPException(status_code=400, detail="No Target ROI assigned.")

    cfg = session.tubing_config or TubingGenerateRequest().model_dump()
    tracks = tubing_mod.add_custom_track(
        existing_tracks=session.tracks,
        bolus_mask_zyx=session.bolus_mask_zyx,
        target_mask_zyx=session.masks_zyx[target_roi],
        skin_sdf_zyx=session.skin_sdf_zyx,
        origin_xyz=session.origin_xyz,
        spacing_xyz=session.spacing_xyz,
        config=cfg,
        lateral_offset_mm=req.lateral_offset_mm,
        depth_mm=req.depth_mm,
        oar_masks_zyx=_oar_masks(session),
    )
    session.tracks = _renumber_tracks(list(tracks))
    had_mold = _clear_mold_state(session)
    session_store.save(session, save_sdf=False, save_arrays=had_mold)
    return TrackListResponse(
        tracks=[CatheterTrack(**t) for t in session.tracks],
        summary=_compute_tubing_summary(session.tracks),
    )


@app.post("/api/study/{session_id}/tubing/reverse", response_model=TrackReverseResponse)
def reverse_tracks(session_id: str) -> TrackReverseResponse:
    session = _get_session_or_404(session_id)
    _, _, tubing_mod, _ = _get_geometry_modules()

    session.tracks = tubing_mod.reverse_tracks_direction(session.tracks)
    if session.tubing_config:
        session.tubing_config["reverse_direction"] = not bool(
            session.tubing_config.get("reverse_direction", False)
        )
    had_mold = _clear_mold_state(session)
    session_store.save(session, save_sdf=False, save_arrays=had_mold)
    return TrackReverseResponse(tracks=[CatheterTrack(**t) for t in session.tracks])


@app.post("/api/study/{session_id}/mold/generate", response_model=MoldResponse)
def generate_mold(session_id: str, req: MoldGenerateRequest) -> MoldResponse:
    session = _get_session_or_404(session_id)
    mesh_utils, _, _, mold_mod = _get_geometry_modules()

    if (
        session.bolus_mesh is None
        or session.bolus_mask_zyx is None
        or session.skin_sdf_zyx is None
    ):
        raise HTTPException(
            status_code=400,
            detail="Generate or import a bolus before generating the negative mold.",
        )

    mean_normal = (
        session.mean_normal
        if session.mean_normal is not None
        else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    )
    config = req.model_dump()
    result = mold_mod.generate_negative_mold(
        bolus_mesh=session.bolus_mesh,
        bolus_mask_zyx=session.bolus_mask_zyx,
        skin_sdf_zyx=session.skin_sdf_zyx,
        origin_xyz=session.origin_xyz,
        spacing_xyz=session.spacing_xyz,
        tracks=session.tracks,
        mean_normal=mean_normal,
        config=config,
    )

    part_a_mesh = result.get("part_a") or result.get("part_a_mesh")
    part_b_mesh = result.get("part_b") or result.get("part_b_mesh")
    positive_mesh = (
        result.get("positive_bolus")
        or result.get("positive_bolus_mesh")
        or result.get("positive")
    )
    cores_entry_mesh = result.get("tubing_cores_entry")
    cores_exit_mesh = result.get("tubing_cores_exit")

    if part_a_mesh is None or part_b_mesh is None or positive_mesh is None:
        raise HTTPException(
            status_code=500, detail="Mold generation did not return all 3 required meshes."
        )

    explode_dir = _to_vec3_list(
        result.get("explode_direction", mean_normal), [0.0, 0.0, 1.0]
    )
    core_entry_explode_dir = _to_vec3_list(
        result.get("core_entry_explode_direction"), [-1.0, 0.0, 0.0]
    )
    core_exit_explode_dir = _to_vec3_list(
        result.get("core_exit_explode_direction"), [1.0, 0.0, 0.0]
    )

    part_a_payload = mesh_utils.mesh_to_payload(part_a_mesh, "Mold_Part_A_Base", "#3b82f6")
    part_b_payload = mesh_utils.mesh_to_payload(part_b_mesh, "Mold_Part_B_Lid", "#a855f7")
    pos_payload = mesh_utils.mesh_to_payload(
        positive_mesh, "Positive_Bolus_Lumen", "#06b6d4"
    )
    cores_entry_payload = (
        mesh_utils.mesh_to_payload(cores_entry_mesh, "Tubing_Cores_Entry", "#059669")
        if cores_entry_mesh is not None and len(cores_entry_mesh.faces) > 0
        else None
    )
    cores_exit_payload = (
        mesh_utils.mesh_to_payload(cores_exit_mesh, "Tubing_Cores_Exit", "#d97706")
        if cores_exit_mesh is not None and len(cores_exit_mesh.faces) > 0
        else None
    )

    all_watertight = bool(
        result.get(
            "all_watertight",
            part_a_payload["is_watertight"]
            and part_b_payload["is_watertight"]
            and pos_payload["is_watertight"]
            and (cores_entry_payload is None or cores_entry_payload["is_watertight"])
            and (cores_exit_payload is None or cores_exit_payload["is_watertight"]),
        )
    )
    cavity_vol = float(
        result.get("bolus_cavity_volume_ml", pos_payload["volume_ml"])
    )
    stats = dict(result.get("stats", {}))
    stats.setdefault("part_a_volume_ml", part_a_payload["volume_ml"])
    stats.setdefault("part_b_volume_ml", part_b_payload["volume_ml"])
    stats.setdefault("positive_bolus_volume_ml", pos_payload["volume_ml"])
    stats.setdefault("split_mode", req.split_mode)
    stats.setdefault("channel_count", len(session.tracks))
    stats.setdefault("all_watertight", all_watertight)

    session.mold_config = config
    session.part_a_mesh = part_a_mesh
    session.part_b_mesh = part_b_mesh
    session.positive_bolus_mesh = positive_mesh
    session.tubing_cores_entry_mesh = cores_entry_mesh
    session.tubing_cores_exit_mesh = cores_exit_mesh
    session.explode_direction = np.asarray(explode_dir, dtype=np.float64)
    session.core_entry_explode_direction = np.asarray(core_entry_explode_dir, dtype=np.float64)
    session.core_exit_explode_direction = np.asarray(core_exit_explode_dir, dtype=np.float64)
    session.mold_stats = stats
    session_store.save(session, save_sdf=False, save_arrays=True)

    return MoldResponse(
        part_a=MeshPayload(**part_a_payload),
        part_b=MeshPayload(**part_b_payload),
        positive_bolus=MeshPayload(**pos_payload),
        tubing_cores_entry=(
            MeshPayload(**cores_entry_payload) if cores_entry_payload is not None else None
        ),
        tubing_cores_exit=(
            MeshPayload(**cores_exit_payload) if cores_exit_payload is not None else None
        ),
        explode_direction=explode_dir,
        core_entry_explode_direction=core_entry_explode_dir,
        core_exit_explode_direction=core_exit_explode_dir,
        bolus_cavity_volume_ml=round(cavity_vol, 3),
        all_watertight=all_watertight,
        stats=stats,
    )


@app.get("/api/study/{session_id}/export/{artifact}")
def export_artifact(session_id: str, artifact: str) -> Response:
    session = _get_session_or_404(session_id)
    _, _, _, mold_mod = _get_geometry_modules()

    art = artifact.lower().strip()
    if art == "part_a.stl":
        if session.part_a_mesh is None:
            raise HTTPException(status_code=400, detail="Generate the negative mold first.")
        data = mold_mod.export_stl_bytes(session.part_a_mesh)
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="part_a.stl"'},
        )

    if art == "part_b.stl":
        if session.part_b_mesh is None:
            raise HTTPException(status_code=400, detail="Generate the negative mold first.")
        data = mold_mod.export_stl_bytes(session.part_b_mesh)
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="part_b.stl"'},
        )

    if art == "tubing_cores_entry.stl":
        if session.tubing_cores_entry_mesh is None:
            raise HTTPException(
                status_code=400,
                detail="Generate the negative mold with catheter tracks and PLA tubing cores enabled first.",
            )
        data = mold_mod.export_stl_bytes(session.tubing_cores_entry_mesh)
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="tubing_cores_entry.stl"'},
        )

    if art == "tubing_cores_exit.stl":
        if session.tubing_cores_exit_mesh is None:
            raise HTTPException(
                status_code=400,
                detail="Generate the negative mold with catheter tracks and PLA tubing cores enabled first.",
            )
        data = mold_mod.export_stl_bytes(session.tubing_cores_exit_mesh)
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="tubing_cores_exit.stl"'},
        )

    if art == "positive_bolus.stl":
        mesh = session.positive_bolus_mesh or session.bolus_mesh
        if mesh is None:
            raise HTTPException(status_code=400, detail="Generate a bolus or mold first.")
        data = mold_mod.export_stl_bytes(mesh)
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": 'attachment; filename="positive_bolus.stl"'},
        )

    if art == "mold_assembly.3mf":
        if (
            session.part_a_mesh is None
            or session.part_b_mesh is None
            or session.positive_bolus_mesh is None
        ):
            raise HTTPException(status_code=400, detail="Generate the negative mold first.")
        asm_meshes = {
            "part_a_base": session.part_a_mesh,
            "part_b_lid": session.part_b_mesh,
            "positive_bolus": session.positive_bolus_mesh,
        }
        if session.tubing_cores_entry_mesh is not None:
            asm_meshes["tubing_cores_entry"] = session.tubing_cores_entry_mesh
        if session.tubing_cores_exit_mesh is not None:
            asm_meshes["tubing_cores_exit"] = session.tubing_cores_exit_mesh
        data = mold_mod.export_3mf_bytes(asm_meshes)
        return Response(
            content=data,
            media_type="model/3mf",
            headers={"Content-Disposition": 'attachment; filename="mold_assembly.3mf"'},
        )

    if art == "fabrication_bundle.zip":
        if (
            session.part_a_mesh is None
            or session.part_b_mesh is None
            or session.positive_bolus_mesh is None
        ):
            raise HTTPException(status_code=400, detail="Generate the negative mold first.")
        summary = {
            "patient_name": session.patient_name,
            "study_description": session.study_description,
            "roles": session.roles.model_dump(),
            "bolus": session.bolus_stats,
            "tubing_config": session.tubing_config,
            "tubing_summary": _compute_tubing_summary(session.tracks).model_dump(),
            "channels": [
                {
                    "channel_number": t.get("channel_number"),
                    "id": t.get("id"),
                    "active_length_mm": t.get("active_length_mm"),
                    "total_length_mm": t.get("total_length_mm"),
                    "min_bend_radius_mm": t.get("min_bend_radius_mm"),
                    "bend_warning": t.get("bend_warning"),
                    "mean_skin_dist_mm": t.get("mean_skin_dist_mm"),
                    "min_oar_dist_mm": t.get("min_oar_dist_mm"),
                }
                for t in session.tracks
            ],
            "mold_config": session.mold_config,
            "mold_stats": session.mold_stats,
        }
        data = mold_mod.export_zip_bundle(
            session.part_a_mesh,
            session.part_b_mesh,
            session.positive_bolus_mesh,
            summary,
            tubing_cores_entry=session.tubing_cores_entry_mesh,
            tubing_cores_exit=session.tubing_cores_exit_mesh,
        )
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="fabrication_bundle.zip"'},
        )

    raise HTTPException(
        status_code=404,
        detail=(
            f"Unknown artifact '{artifact}'. Expected one of: "
            "part_a.stl, part_b.stl, tubing_cores_entry.stl, tubing_cores_exit.stl, "
            "positive_bolus.stl, mold_assembly.3mf, fabrication_bundle.zip."
        ),
    )
