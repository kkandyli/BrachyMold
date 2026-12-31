"""Pydantic v2 API schemas for BrachyMold."""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class MeshPayload(BaseModel):
    name: str
    vertices: list[float]  # flat [x0, y0, z0, ...] in DICOM LPS mm
    faces: list[int]       # flat [i0, i1, i2, ...]
    normals: list[float]   # flat [nx0, ny0, nz0, ...]
    color: str
    volume_ml: float
    surface_area_cm2: float
    is_watertight: bool


class ROIInfo(BaseModel):
    name: str
    color: str
    roi_type: str = "ORGAN"
    voxel_count: int = 0


class RolesConfig(BaseModel):
    body_roi: Optional[str] = None
    target_roi: Optional[str] = None
    oar_rois: list[str] = Field(default_factory=list)
    bolus_roi: Optional[str] = None


class StudySummary(BaseModel):
    session_id: str
    patient_name: str
    study_description: str
    dimensions: tuple[int, int, int]       # [nz, ny, nx]
    spacing_mm: tuple[float, float, float] # [dx, dy, dz]
    origin_mm: tuple[float, float, float]  # [x0, y0, z0]
    rois: list[ROIInfo]
    roles: RolesConfig
    structure_meshes: dict[str, MeshPayload] = Field(default_factory=dict)


class SliceContour(BaseModel):
    color: str
    role: str
    polygons: list[list[list[float]]]


class TrackIntersection(BaseModel):
    track_id: str
    channel_number: int
    u: float
    v: float
    bend_warning: bool = False


class SliceResponse(BaseModel):
    plane: Literal["axial", "sagittal", "coronal"]
    index: int
    max_index: int
    slice_pos_mm: float
    width: int
    height: int
    pixel_spacing_mm: tuple[float, float]
    hu_base64_int16: str
    contours: dict[str, SliceContour] = Field(default_factory=dict)
    track_intersections: list[TrackIntersection] = Field(default_factory=list)


class BolusRequest(BaseModel):
    mode: Literal["generate", "import"] = "generate"
    bolus_roi: Optional[str] = None
    thickness_mm: float = Field(default=10.0, ge=2.0, le=40.0)
    lateral_margin_mm: float = Field(default=15.0, ge=0.0, le=60.0)
    smooth_iters: int = Field(default=10, ge=0, le=50)
    oar_exclusion_mm: float = Field(default=0.0, ge=0.0, le=30.0)


class BolusResponse(BaseModel):
    mesh: MeshPayload
    volume_ml: float
    surface_area_cm2: float
    is_watertight: bool
    mode: str
    can_undo: bool = False
    can_redo: bool = False
    undo_depth: int = 0
    redo_depth: int = 0


class BolusBrushRequest(BaseModel):
    plane: Literal["axial", "sagittal", "coronal"]
    slice_index: int = Field(ge=0)
    action: Literal["paint", "erase"] = "paint"
    brush_mode: Literal["2d", "3d"] = "3d"
    radius_mm: float = Field(default=6.0, ge=1.0, le=30.0)
    points_uv: list[list[float]] = Field(min_length=1)
    clip_to_body: bool = True
    smooth_iters: Optional[int] = Field(default=None, ge=0, le=50)


class TubingGenerateRequest(BaseModel):
    spacing_mm: float = Field(default=5.0, ge=2.0, le=25.0)
    depth_mm: float = Field(default=5.0, ge=1.0, le=25.0)
    angle_deg: float = Field(default=0.0, ge=-360.0, le=360.0)
    lateral_offset_mm: float = Field(default=0.0, ge=-50.0, le=50.0)
    coverage_margin_mm: float = Field(default=5.0, ge=0.0, le=30.0)
    catheter_od_mm: float = Field(default=2.0, ge=1.0, le=6.0)
    min_bend_radius_mm: float = Field(default=15.0, ge=5.0, le=50.0)
    extension_mm: float = Field(default=18.0, ge=2.0, le=60.0)
    reverse_direction: bool = False


class CatheterTrack(BaseModel):
    id: str
    channel_number: int
    control_points: list[list[float]]
    points: list[list[float]]
    extended_points: list[list[float]]
    active_length_mm: float
    total_length_mm: float
    min_bend_radius_mm: float
    bend_warning: bool
    high_curvature_indices: list[int] = Field(default_factory=list)
    min_skin_dist_mm: float
    max_skin_dist_mm: float
    mean_skin_dist_mm: float
    min_oar_dist_mm: Optional[float] = None
    locked: bool = False


class TubingSummary(BaseModel):
    channel_count: int
    min_bend_radius_mm: float
    warning_count: int
    mean_skin_dist_mm: float


class TubingResponse(BaseModel):
    tracks: list[CatheterTrack]
    mean_normal: list[float]
    tangent_u: list[float]
    tangent_v: list[float]
    surface_centroid: list[float]
    summary: TubingSummary


class TrackUpdateRequest(BaseModel):
    control_points: list[list[float]]
    snap_to_depth: bool = True


class TrackSingleResponse(BaseModel):
    track: CatheterTrack
    summary: TubingSummary


class TrackShiftRequest(BaseModel):
    lateral_mm: float = 0.0
    depth_mm: float = 0.0


class TrackAddRequest(BaseModel):
    lateral_offset_mm: Optional[float] = None
    depth_mm: Optional[float] = None


class TrackListResponse(BaseModel):
    tracks: list[CatheterTrack]
    summary: TubingSummary


class TrackReverseResponse(BaseModel):
    tracks: list[CatheterTrack]


class MoldGenerateRequest(BaseModel):
    wall_thickness_mm: float = Field(default=5.0, ge=2.0, le=20.0)
    split_mode: Literal["clamshell", "flat"] = "clamshell"
    split_depth_mm: float = Field(default=5.0, ge=1.0, le=25.0)
    catheter_od_mm: float = Field(default=2.0, ge=1.0, le=6.0)
    guide_clearance_mm: float = Field(default=0.6, ge=0.0, le=2.0)
    pour_diameter_mm: float = Field(default=10.0, ge=4.0, le=25.0)
    vent_diameter_mm: float = Field(default=3.0, ge=1.0, le=10.0)
    include_alignment_pins: bool = True
    pin_diameter_mm: float = Field(default=4.0, ge=2.0, le=10.0)
    pin_clearance_mm: float = Field(default=0.45, ge=0.1, le=1.5)
    flange_width_mm: float = Field(default=8.0, ge=2.0, le=25.0)
    include_tubing_cores: bool = False
    core_pull_tab_length_mm: float = Field(default=8.0, ge=0.0, le=20.0)


class MoldResponse(BaseModel):
    part_a: MeshPayload
    part_b: MeshPayload
    positive_bolus: MeshPayload
    tubing_cores_entry: Optional[MeshPayload] = None
    tubing_cores_exit: Optional[MeshPayload] = None
    explode_direction: list[float]
    core_entry_explode_direction: list[float] = Field(default_factory=lambda: [-1.0, 0.0, 0.0])
    core_exit_explode_direction: list[float] = Field(default_factory=lambda: [1.0, 0.0, 0.0])
    bolus_cavity_volume_ml: float
    all_watertight: bool
    stats: dict[str, Any] = Field(default_factory=dict)


class SavedSessionInfo(BaseModel):
    session_id: str
    patient_name: str
    study_description: str
    created_at: str
    updated_at: str
    has_bolus: bool = False
    bolus_volume_ml: Optional[float] = None
    channel_count: int = 0
    has_mold: bool = False
    active_step: int = 1


class UIStateUpdateRequest(BaseModel):
    ui_state: dict[str, Any] = Field(default_factory=dict)


class SessionSaveResponse(BaseModel):
    session_id: str
    saved_at: str


class SessionSnapshotResponse(BaseModel):
    study: StudySummary
    bolus: Optional[BolusResponse] = None
    tubing: Optional[TubingResponse] = None
    mold: Optional[MoldResponse] = None
    ui_state: dict[str, Any] = Field(default_factory=dict)
    saved_at: str
