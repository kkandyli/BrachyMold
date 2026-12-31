"""In-memory session store with automatic atomic local disk persistence."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

from . import persistence
from .models import RolesConfig

MAX_BOLUS_UNDO_DEPTH = 25


@dataclass
class StudySession:
    session_id: str
    patient_name: str
    study_description: str
    ct_hu_zyx: np.ndarray              # shape (nz, ny, nx), int16 or float32 HU
    origin_xyz: np.ndarray             # shape (3,), float64 [x0, y0, z0] in DICOM LPS mm
    spacing_xyz: np.ndarray            # shape (3,), float64 [dx, dy, dz] in mm
    masks_zyx: dict[str, np.ndarray]   # roi_name -> bool array (nz, ny, nx)
    roi_meta: dict[str, dict[str, Any]]  # roi_name -> {color, roi_type}
    roles: RolesConfig = field(default_factory=RolesConfig)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    # Cached 3D meshes for structures (roi_name -> trimesh.Trimesh or MeshPayload dict)
    structure_meshes: dict[str, dict[str, Any]] = field(default_factory=dict)

    # Step 2: Bolus & skin SDF state
    skin_sdf_zyx: Optional[np.ndarray] = None
    bolus_mask_zyx: Optional[np.ndarray] = None
    bolus_mesh: Any = None             # trimesh.Trimesh
    bolus_mode: Optional[str] = None
    bolus_stats: dict[str, Any] = field(default_factory=dict)
    bolus_undo_stack: list[np.ndarray] = field(default_factory=list)
    bolus_redo_stack: list[np.ndarray] = field(default_factory=list)
    bolus_smooth_iters: int = 10
    bolus_config: dict[str, Any] = field(default_factory=dict)

    # Step 3: Catheter tracks state
    tubing_config: dict[str, Any] = field(default_factory=dict)
    tracks: list[dict[str, Any]] = field(default_factory=list)
    mean_normal: Optional[np.ndarray] = None
    tangent_u: Optional[np.ndarray] = None
    tangent_v: Optional[np.ndarray] = None
    surface_centroid: Optional[np.ndarray] = None

    # Step 4: Mold state
    mold_config: dict[str, Any] = field(default_factory=dict)
    part_a_mesh: Any = None            # trimesh.Trimesh
    part_b_mesh: Any = None            # trimesh.Trimesh
    positive_bolus_mesh: Any = None    # trimesh.Trimesh
    tubing_cores_entry_mesh: Any = None  # trimesh.Trimesh
    tubing_cores_exit_mesh: Any = None   # trimesh.Trimesh
    explode_direction: Optional[np.ndarray] = None
    core_entry_explode_direction: Optional[np.ndarray] = None
    core_exit_explode_direction: Optional[np.ndarray] = None
    mold_stats: dict[str, Any] = field(default_factory=dict)

    # Frontend UI snapshot persisted in meta.json
    ui_state: dict[str, Any] = field(default_factory=dict)


class SessionStore:
    """In-memory registry of active StudySession objects backed by disk persistence."""

    def __init__(self, max_sessions: int = 16, sessions_dir: Optional[Path] = None) -> None:
        self._sessions: dict[str, StudySession] = {}
        self._order: list[str] = []
        self._max_sessions = max_sessions
        self._sessions_dir: Path = (
            sessions_dir.resolve() if sessions_dir else persistence.get_default_sessions_dir()
        )

    def set_sessions_dir(self, path: Path) -> None:
        self._sessions.clear()
        self._order.clear()
        self._sessions_dir = Path(path).resolve()

    def _cache(self, session: StudySession) -> None:
        sid = session.session_id
        self._sessions[sid] = session
        if sid in self._order:
            self._order.remove(sid)
        self._order.append(sid)
        while len(self._order) > self._max_sessions:
            oldest = self._order.pop(0)
            # Evict only from RAM cache; disk copy remains intact for reload.
            self._sessions.pop(oldest, None)

    def create(
        self,
        *,
        patient_name: str,
        study_description: str,
        ct_hu_zyx: np.ndarray,
        origin_xyz: np.ndarray,
        spacing_xyz: np.ndarray,
        masks_zyx: dict[str, np.ndarray],
        roi_meta: dict[str, dict[str, Any]],
        roles: Optional[RolesConfig] = None,
    ) -> StudySession:
        session_id = str(uuid.uuid4())
        session = StudySession(
            session_id=session_id,
            patient_name=patient_name,
            study_description=study_description,
            ct_hu_zyx=np.asarray(ct_hu_zyx, dtype=np.int16),
            origin_xyz=np.asarray(origin_xyz, dtype=np.float64),
            spacing_xyz=np.asarray(spacing_xyz, dtype=np.float64),
            masks_zyx={k: np.asarray(v, dtype=bool) for k, v in masks_zyx.items()},
            roi_meta=roi_meta,
            roles=roles or RolesConfig(),
        )
        self._cache(session)
        persistence.save_study_arrays(self._sessions_dir, session)
        persistence.save_progress_and_meshes(
            self._sessions_dir, session, save_sdf=False, save_arrays=False
        )
        return session

    def get(self, session_id: str) -> Optional[StudySession]:
        session = self._sessions.get(session_id)
        if session is not None:
            return session
        loaded = persistence.load_session_from_disk(self._sessions_dir, session_id)
        if loaded is not None:
            self._cache(loaded)
        return loaded

    def save(
        self,
        session: StudySession,
        *,
        save_sdf: bool = False,
        save_arrays: bool = True,
    ) -> str:
        return persistence.save_progress_and_meshes(
            self._sessions_dir,
            session,
            save_sdf=save_sdf,
            save_arrays=save_arrays,
        )

    def save_ui_state(self, session: StudySession, ui_state: dict[str, Any]) -> str:
        if ui_state:
            session.ui_state.update(ui_state)
        return persistence.save_progress_and_meshes(
            self._sessions_dir,
            session,
            save_sdf=False,
            save_arrays=False,
        )

    def delete(self, session_id: str) -> bool:
        existed_in_ram = self._sessions.pop(session_id, None) is not None
        if session_id in self._order:
            self._order.remove(session_id)
        existed_on_disk = persistence.delete_session_dir(self._sessions_dir, session_id)
        return existed_in_ram or existed_on_disk

    def list_saved(self) -> list[dict[str, Any]]:
        return persistence.list_saved_sessions(self._sessions_dir)

    def export_project(self, session: StudySession) -> bytes:
        return persistence.export_project_bytes(self._sessions_dir, session)

    def import_project(self, raw_bytes: bytes) -> StudySession:
        session = persistence.import_project_bytes(self._sessions_dir, raw_bytes)
        self._cache(session)
        return session

    def list_ids(self) -> list[str]:
        return list(self._sessions.keys())


session_store = SessionStore()
