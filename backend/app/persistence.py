"""Atomic local disk persistence and portable .bmold project archives for StudySession."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import numpy as np
import trimesh

from .models import RolesConfig

if TYPE_CHECKING:
    from .state import StudySession

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_ALLOWED_ARCHIVE_FILES = frozenset(
    {"meta.json", "study.npz", "sdf.npz", "progress.npz", "meshes.npz"}
)
_MESH_FIELDS = (
    "bolus_mesh",
    "part_a_mesh",
    "part_b_mesh",
    "positive_bolus_mesh",
    "tubing_cores_entry_mesh",
    "tubing_cores_exit_mesh",
)

_LOCKS_GUARD = threading.Lock()
_SESSION_LOCKS: dict[str, threading.Lock] = {}


def get_default_sessions_dir() -> Path:
    env_dir = os.environ.get("BRACHYMOLD_SESSIONS_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path(__file__).resolve().parents[1] / ".sessions").resolve()


def _validate_session_id(session_id: str) -> str:
    sid = str(session_id or "").strip()
    if not _SESSION_ID_RE.match(sid):
        raise ValueError(f"Invalid session_id: {session_id!r}")
    return sid


def _get_lock(session_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _SESSION_LOCKS.get(session_id)
        if lock is None:
            lock = threading.Lock()
            _SESSION_LOCKS[session_id] = lock
        return lock


def _session_dir(sessions_dir: Path, session_id: str) -> Path:
    sid = _validate_session_id(session_id)
    base = sessions_dir.resolve()
    target = (base / sid).resolve()
    if target.parent != base:
        raise ValueError(f"Unsafe session path for session_id: {session_id!r}")
    return target


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _atomic_write_npz(
    path: Path,
    arrays: dict[str, np.ndarray],
    compressed: bool = True,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp_path, "wb") as f:
            if compressed:
                np.savez_compressed(f, **arrays)
            else:
                np.savez(f, **arrays)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _remove_if_exists(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _vec_to_list(val: Any) -> Optional[list[float]]:
    if val is None:
        return None
    arr = np.asarray(val, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        return None
    return [float(x) for x in arr]


def _list_to_vec(val: Any) -> Optional[np.ndarray]:
    if val is None:
        return None
    arr = np.asarray(val, dtype=np.float64).reshape(-1)
    if arr.size == 0:
        return None
    return arr


def _build_meta_dict(session: StudySession) -> dict[str, Any]:
    mask_names = list(session.masks_zyx.keys())
    has_bolus = session.bolus_mesh is not None and session.bolus_mask_zyx is not None
    bolus_vol_raw = session.bolus_stats.get("volume_ml") if session.bolus_stats else None
    bolus_volume_ml = float(bolus_vol_raw) if bolus_vol_raw is not None else None
    has_mold = (
        session.part_a_mesh is not None
        and session.part_b_mesh is not None
        and session.positive_bolus_mesh is not None
    )
    active_step_raw = session.ui_state.get("activeStep", 1) if session.ui_state else 1
    try:
        active_step = int(active_step_raw)
    except (TypeError, ValueError):
        active_step = 1
    active_step = max(1, min(4, active_step))

    return {
        "version": 1,
        "session_id": session.session_id,
        "patient_name": session.patient_name,
        "study_description": session.study_description,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "mask_names": mask_names,
        "roi_meta": session.roi_meta,
        "roles": session.roles.model_dump(),
        "bolus_mode": session.bolus_mode,
        "bolus_stats": dict(session.bolus_stats or {}),
        "bolus_smooth_iters": int(session.bolus_smooth_iters),
        "bolus_config": dict(session.bolus_config or {}),
        "tubing_config": dict(session.tubing_config or {}),
        "tracks": list(session.tracks or []),
        "mean_normal": _vec_to_list(session.mean_normal),
        "tangent_u": _vec_to_list(session.tangent_u),
        "tangent_v": _vec_to_list(session.tangent_v),
        "surface_centroid": _vec_to_list(session.surface_centroid),
        "mold_config": dict(session.mold_config or {}),
        "mold_stats": dict(session.mold_stats or {}),
        "explode_direction": _vec_to_list(session.explode_direction),
        "core_entry_explode_direction": _vec_to_list(session.core_entry_explode_direction),
        "core_exit_explode_direction": _vec_to_list(session.core_exit_explode_direction),
        "ui_state": dict(session.ui_state or {}),
        # Fast-listing summary fields
        "has_bolus": bool(has_bolus),
        "bolus_volume_ml": round(bolus_volume_ml, 3) if bolus_volume_ml is not None else None,
        "channel_count": len(session.tracks or []),
        "has_mold": bool(has_mold),
        "active_step": active_step,
    }


def save_study_arrays(sessions_dir: Path, session: StudySession) -> None:
    sdir = _session_dir(sessions_dir, session.session_id)
    lock = _get_lock(session.session_id)
    with lock:
        arrays: dict[str, np.ndarray] = {
            "ct_hu_zyx": np.asarray(session.ct_hu_zyx, dtype=np.int16),
            "origin_xyz": np.asarray(session.origin_xyz, dtype=np.float64),
            "spacing_xyz": np.asarray(session.spacing_xyz, dtype=np.float64),
        }
        for idx, mask in enumerate(session.masks_zyx.values()):
            arrays[f"mask_{idx}"] = np.asarray(mask, dtype=bool)
        _atomic_write_npz(sdir / "study.npz", arrays, compressed=True)


def save_sdf_array(sessions_dir: Path, session: StudySession) -> None:
    sdir = _session_dir(sessions_dir, session.session_id)
    lock = _get_lock(session.session_id)
    with lock:
        sdf_path = sdir / "sdf.npz"
        if session.skin_sdf_zyx is None:
            _remove_if_exists(sdf_path)
        else:
            _atomic_write_npz(
                sdf_path,
                {"skin_sdf_zyx": np.asarray(session.skin_sdf_zyx, dtype=np.float32)},
                compressed=True,
            )


def _save_progress_and_meshes_locked(
    sdir: Path,
    session: StudySession,
    *,
    save_sdf: bool = False,
    save_arrays: bool = True,
) -> str:
    session.updated_at = datetime.now(timezone.utc).isoformat()
    sdir.mkdir(parents=True, exist_ok=True)

    if save_sdf:
        sdf_path = sdir / "sdf.npz"
        if session.skin_sdf_zyx is None:
            _remove_if_exists(sdf_path)
        else:
            _atomic_write_npz(
                sdf_path,
                {"skin_sdf_zyx": np.asarray(session.skin_sdf_zyx, dtype=np.float32)},
                compressed=True,
            )

    if save_arrays:
        progress_path = sdir / "progress.npz"
        if session.bolus_mask_zyx is None:
            _remove_if_exists(progress_path)
        else:
            prog_arrays: dict[str, np.ndarray] = {
                "bolus_mask_zyx": np.asarray(session.bolus_mask_zyx, dtype=bool),
                "undo_count": np.array(len(session.bolus_undo_stack), dtype=np.int32),
                "redo_count": np.array(len(session.bolus_redo_stack), dtype=np.int32),
            }
            for i, arr in enumerate(session.bolus_undo_stack):
                prog_arrays[f"undo_{i}"] = np.asarray(arr, dtype=bool)
            for i, arr in enumerate(session.bolus_redo_stack):
                prog_arrays[f"redo_{i}"] = np.asarray(arr, dtype=bool)
            _atomic_write_npz(progress_path, prog_arrays, compressed=True)

        meshes_path = sdir / "meshes.npz"
        mesh_arrays: dict[str, np.ndarray] = {}
        for field_name in _MESH_FIELDS:
            mesh = getattr(session, field_name, None)
            if mesh is not None and len(getattr(mesh, "faces", ())) > 0:
                mesh_arrays[f"{field_name}_verts"] = np.asarray(
                    mesh.vertices, dtype=np.float64
                )
                mesh_arrays[f"{field_name}_faces"] = np.asarray(
                    mesh.faces, dtype=np.int32
                )
        if mesh_arrays:
            _atomic_write_npz(meshes_path, mesh_arrays, compressed=True)
        else:
            _remove_if_exists(meshes_path)

    meta = _build_meta_dict(session)
    _atomic_write_json(sdir / "meta.json", meta)
    return session.updated_at


def save_progress_and_meshes(
    sessions_dir: Path,
    session: StudySession,
    *,
    save_sdf: bool = False,
    save_arrays: bool = True,
) -> str:
    sdir = _session_dir(sessions_dir, session.session_id)
    lock = _get_lock(session.session_id)
    with lock:
        return _save_progress_and_meshes_locked(
            sdir,
            session,
            save_sdf=save_sdf,
            save_arrays=save_arrays,
        )


def load_session_from_disk(sessions_dir: Path, session_id: str) -> Optional[StudySession]:
    from .state import StudySession

    try:
        sdir = _session_dir(sessions_dir, session_id)
    except ValueError:
        return None

    meta_path = sdir / "meta.json"
    study_path = sdir / "study.npz"
    if not meta_path.is_file() or not study_path.is_file():
        return None

    lock = _get_lock(session_id)
    with lock:
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)

            with np.load(study_path, allow_pickle=False) as study_npz:
                ct_hu_zyx = np.asarray(study_npz["ct_hu_zyx"], dtype=np.int16)
                origin_xyz = np.asarray(study_npz["origin_xyz"], dtype=np.float64)
                spacing_xyz = np.asarray(study_npz["spacing_xyz"], dtype=np.float64)
                mask_names = list(meta.get("mask_names", []))
                masks_zyx: dict[str, np.ndarray] = {}
                for idx, roi_name in enumerate(mask_names):
                    key = f"mask_{idx}"
                    if key in study_npz.files:
                        masks_zyx[str(roi_name)] = np.asarray(study_npz[key], dtype=bool)

            roles_raw = meta.get("roles") or {}
            roles = RolesConfig(**roles_raw)

            skin_sdf_zyx: Optional[np.ndarray] = None
            sdf_path = sdir / "sdf.npz"
            if sdf_path.is_file():
                with np.load(sdf_path, allow_pickle=False) as sdf_npz:
                    if "skin_sdf_zyx" in sdf_npz.files:
                        skin_sdf_zyx = np.asarray(sdf_npz["skin_sdf_zyx"], dtype=np.float32)

            bolus_mask_zyx: Optional[np.ndarray] = None
            bolus_undo_stack: list[np.ndarray] = []
            bolus_redo_stack: list[np.ndarray] = []
            progress_path = sdir / "progress.npz"
            if progress_path.is_file():
                with np.load(progress_path, allow_pickle=False) as prog_npz:
                    if "bolus_mask_zyx" in prog_npz.files:
                        bolus_mask_zyx = np.asarray(prog_npz["bolus_mask_zyx"], dtype=bool)
                    undo_count = int(prog_npz["undo_count"]) if "undo_count" in prog_npz.files else 0
                    redo_count = int(prog_npz["redo_count"]) if "redo_count" in prog_npz.files else 0
                    for i in range(undo_count):
                        key = f"undo_{i}"
                        if key in prog_npz.files:
                            bolus_undo_stack.append(np.asarray(prog_npz[key], dtype=bool))
                    for i in range(redo_count):
                        key = f"redo_{i}"
                        if key in prog_npz.files:
                            bolus_redo_stack.append(np.asarray(prog_npz[key], dtype=bool))

            loaded_meshes: dict[str, Any] = {name: None for name in _MESH_FIELDS}
            meshes_path = sdir / "meshes.npz"
            if meshes_path.is_file():
                with np.load(meshes_path, allow_pickle=False) as mesh_npz:
                    for field_name in _MESH_FIELDS:
                        vk = f"{field_name}_verts"
                        fk = f"{field_name}_faces"
                        if vk in mesh_npz.files and fk in mesh_npz.files:
                            verts = np.asarray(mesh_npz[vk], dtype=np.float64)
                            faces = np.asarray(mesh_npz[fk], dtype=np.int64)
                            if len(faces) > 0 and len(verts) > 0:
                                loaded_meshes[field_name] = trimesh.Trimesh(
                                    vertices=verts,
                                    faces=faces,
                                    process=False,
                                )

            now_iso = datetime.now(timezone.utc).isoformat()
            return StudySession(
                session_id=str(meta.get("session_id", session_id)),
                patient_name=str(meta.get("patient_name", "Unknown")),
                study_description=str(meta.get("study_description", "")),
                ct_hu_zyx=ct_hu_zyx,
                origin_xyz=origin_xyz,
                spacing_xyz=spacing_xyz,
                masks_zyx=masks_zyx,
                roi_meta=dict(meta.get("roi_meta") or {}),
                roles=roles,
                created_at=str(meta.get("created_at", now_iso)),
                updated_at=str(meta.get("updated_at", now_iso)),
                skin_sdf_zyx=skin_sdf_zyx,
                bolus_mask_zyx=bolus_mask_zyx,
                bolus_mesh=loaded_meshes["bolus_mesh"],
                bolus_mode=meta.get("bolus_mode"),
                bolus_stats=dict(meta.get("bolus_stats") or {}),
                bolus_undo_stack=bolus_undo_stack,
                bolus_redo_stack=bolus_redo_stack,
                bolus_smooth_iters=int(meta.get("bolus_smooth_iters", 10)),
                bolus_config=dict(meta.get("bolus_config") or {}),
                tubing_config=dict(meta.get("tubing_config") or {}),
                tracks=list(meta.get("tracks") or []),
                mean_normal=_list_to_vec(meta.get("mean_normal")),
                tangent_u=_list_to_vec(meta.get("tangent_u")),
                tangent_v=_list_to_vec(meta.get("tangent_v")),
                surface_centroid=_list_to_vec(meta.get("surface_centroid")),
                mold_config=dict(meta.get("mold_config") or {}),
                part_a_mesh=loaded_meshes["part_a_mesh"],
                part_b_mesh=loaded_meshes["part_b_mesh"],
                positive_bolus_mesh=loaded_meshes["positive_bolus_mesh"],
                tubing_cores_entry_mesh=loaded_meshes["tubing_cores_entry_mesh"],
                tubing_cores_exit_mesh=loaded_meshes["tubing_cores_exit_mesh"],
                explode_direction=_list_to_vec(meta.get("explode_direction")),
                core_entry_explode_direction=_list_to_vec(meta.get("core_entry_explode_direction")),
                core_exit_explode_direction=_list_to_vec(meta.get("core_exit_explode_direction")),
                mold_stats=dict(meta.get("mold_stats") or {}),
                ui_state=dict(meta.get("ui_state") or {}),
            )
        except Exception:
            return None


def list_saved_sessions(sessions_dir: Path) -> list[dict[str, Any]]:
    base = sessions_dir.resolve()
    if not base.is_dir():
        return []

    items: list[dict[str, Any]] = []
    for entry in base.iterdir():
        if not entry.is_dir():
            continue
        meta_path = entry / "meta.json"
        study_path = entry / "study.npz"
        if not meta_path.is_file() or not study_path.is_file():
            continue
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            sid = str(meta.get("session_id") or entry.name)
            _validate_session_id(sid)
            items.append(
                {
                    "session_id": sid,
                    "patient_name": str(meta.get("patient_name", "Unknown")),
                    "study_description": str(meta.get("study_description", "")),
                    "created_at": str(meta.get("created_at", "")),
                    "updated_at": str(meta.get("updated_at", "")),
                    "has_bolus": bool(meta.get("has_bolus", False)),
                    "bolus_volume_ml": (
                        float(meta["bolus_volume_ml"])
                        if meta.get("bolus_volume_ml") is not None
                        else None
                    ),
                    "channel_count": int(meta.get("channel_count", len(meta.get("tracks") or []))),
                    "has_mold": bool(meta.get("has_mold", False)),
                    "active_step": int(meta.get("active_step", 1)),
                }
            )
        except Exception:
            continue

    items.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
    return items


def delete_session_dir(sessions_dir: Path, session_id: str) -> bool:
    try:
        sdir = _session_dir(sessions_dir, session_id)
    except ValueError:
        return False
    if not sdir.exists():
        return False
    lock = _get_lock(session_id)
    with lock:
        shutil.rmtree(sdir, ignore_errors=True)
    with _LOCKS_GUARD:
        _SESSION_LOCKS.pop(session_id, None)
    return True


def export_project_bytes(sessions_dir: Path, session: StudySession) -> bytes:
    sdir = _session_dir(sessions_dir, session.session_id)
    lock = _get_lock(session.session_id)
    with lock:
        if not (sdir / "study.npz").is_file():
            arrays: dict[str, np.ndarray] = {
                "ct_hu_zyx": np.asarray(session.ct_hu_zyx, dtype=np.int16),
                "origin_xyz": np.asarray(session.origin_xyz, dtype=np.float64),
                "spacing_xyz": np.asarray(session.spacing_xyz, dtype=np.float64),
            }
            for idx, mask in enumerate(session.masks_zyx.values()):
                arrays[f"mask_{idx}"] = np.asarray(mask, dtype=bool)
            _atomic_write_npz(sdir / "study.npz", arrays, compressed=True)

        _save_progress_and_meshes_locked(
            sdir,
            session,
            save_sdf=True,
            save_arrays=True,
        )

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w") as zf:
            for fname in ("meta.json", "study.npz", "sdf.npz", "progress.npz", "meshes.npz"):
                fpath = sdir / fname
                if fpath.is_file():
                    comp = zipfile.ZIP_DEFLATED if fname == "meta.json" else zipfile.ZIP_STORED
                    zf.write(fpath, arcname=fname, compress_type=comp)
        return buf.getvalue()


def import_project_bytes(sessions_dir: Path, raw_bytes: bytes) -> StudySession:
    if not raw_bytes or not zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        raise ValueError("Invalid .bmold project archive (not a valid ZIP file).")

    new_session_id = str(uuid.uuid4())
    sdir = _session_dir(sessions_dir, new_session_id)
    extracted_names: set[str] = set()

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r") as zf:
            members = [info for info in zf.infolist() if not info.is_dir()]
            for info in members:
                name = info.filename
                if "\\" in name or "/" in name or ".." in name or name not in _ALLOWED_ARCHIVE_FILES:
                    raise ValueError(
                        f"Archive contains unsupported or unsafe entry: {name!r}"
                    )
                extracted_names.add(name)

            if "meta.json" not in extracted_names or "study.npz" not in extracted_names:
                raise ValueError(
                    "Invalid .bmold archive: missing required meta.json or study.npz."
                )

            sdir.mkdir(parents=True, exist_ok=True)
            for info in members:
                data = zf.read(info.filename)
                if info.filename == "meta.json":
                    meta = json.loads(data.decode("utf-8"))
                    meta["session_id"] = new_session_id
                    meta["updated_at"] = datetime.now(timezone.utc).isoformat()
                    _atomic_write_json(sdir / "meta.json", meta)
                else:
                    target = sdir / info.filename
                    tmp_path = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.tmp")
                    try:
                        with open(tmp_path, "wb") as f:
                            f.write(data)
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(tmp_path, target)
                    finally:
                        if tmp_path.exists():
                            try:
                                tmp_path.unlink()
                            except OSError:
                                pass

        loaded = load_session_from_disk(sessions_dir, new_session_id)
        if loaded is None:
            raise ValueError("Failed to load imported .bmold project data.")
        return loaded
    except Exception:
        if sdir.exists():
            shutil.rmtree(sdir, ignore_errors=True)
        raise
