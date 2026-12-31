export type PhantomType = 'scalp' | 'nose' | 'forearm';
export type SlicePlane = 'axial' | 'sagittal' | 'coronal';
export type BolusMode = 'generate' | 'import';
export type MoldSplitMode = 'clamshell' | 'flat';
export type ExportArtifact =
  | 'part_a.stl'
  | 'part_b.stl'
  | 'tubing_cores_entry.stl'
  | 'tubing_cores_exit.stl'
  | 'positive_bolus.stl'
  | 'mold_assembly.3mf'
  | 'fabrication_bundle.zip';

export interface MeshPayload {
  name: string;
  vertices: number[]; // flat [x0,y0,z0, ...] in mm (LPS)
  faces: number[]; // flat [i0,i1,i2, ...]
  normals: number[]; // flat [nx0,ny0,nz0, ...]
  color: string;
  volume_ml: number;
  surface_area_cm2: number;
  is_watertight: boolean;
}

export interface ROIInfo {
  name: string;
  color: string;
  roi_type: string;
  voxel_count: number;
}

export interface StudyRoles {
  body_roi: string | null;
  target_roi: string | null;
  oar_rois: string[];
  bolus_roi: string | null;
}

export interface StudySummary {
  session_id: string;
  patient_name: string;
  study_description: string;
  dimensions: [number, number, number]; // [nz, ny, nx]
  spacing_mm: [number, number, number]; // [dx, dy, dz]
  origin_mm: [number, number, number]; // [x0, y0, z0]
  rois: ROIInfo[];
  roles: StudyRoles;
  structure_meshes: Record<string, MeshPayload>; // keyed by ROI name
}

export interface SliceContour {
  color: string;
  role: string;
  polygons: number[][][];
}

export interface TrackIntersection {
  track_id: string;
  channel_number: number;
  u: number;
  v: number;
  bend_warning: boolean;
}

export interface SliceResponse {
  plane: SlicePlane;
  index: number;
  max_index: number;
  slice_pos_mm: number;
  width: number;
  height: number;
  pixel_spacing_mm: [number, number];
  hu_base64_int16: string; // base64 little-endian Int16Array of length width*height
  contours: Record<string, SliceContour>;
  track_intersections: TrackIntersection[];
}

export interface BolusParams {
  mode: BolusMode;
  bolus_roi?: string | null;
  thickness_mm: number;
  lateral_margin_mm: number;
  smooth_iters: number;
  oar_exclusion_mm: number;
}

export interface BolusResponse {
  mesh: MeshPayload;
  volume_ml: number;
  surface_area_cm2: number;
  is_watertight: boolean;
  mode: string;
  can_undo?: boolean;
  can_redo?: boolean;
  undo_depth?: number;
  redo_depth?: number;
}

export type BolusBrushTool = 'off' | 'paint' | 'erase';
export type BolusBrushMode = '2d' | '3d';

export interface BolusBrushRequest {
  plane: SlicePlane;
  slice_index: number;
  action: 'paint' | 'erase';
  brush_mode: BolusBrushMode;
  radius_mm: number;
  points_uv: [number, number][];
  clip_to_body: boolean;
  smooth_iters?: number;
}

export interface TubingParams {
  spacing_mm: number;
  depth_mm: number;
  angle_deg: number;
  lateral_offset_mm: number;
  coverage_margin_mm: number;
  catheter_od_mm: number;
  min_bend_radius_mm: number;
  extension_mm: number;
  reverse_direction: boolean;
}

export interface CatheterTrack {
  id: string;
  channel_number: number;
  control_points: [number, number, number][];
  points: [number, number, number][];
  extended_points: [number, number, number][];
  active_length_mm: number;
  total_length_mm: number;
  min_bend_radius_mm: number;
  bend_warning: boolean;
  high_curvature_indices: number[];
  min_skin_dist_mm: number;
  max_skin_dist_mm: number;
  mean_skin_dist_mm: number;
  min_oar_dist_mm: number | null;
  locked: boolean;
}

export interface TubingSummary {
  channel_count: number;
  min_bend_radius_mm: number;
  warning_count: number;
  mean_skin_dist_mm: number;
}

export interface TubingResponse {
  tracks: CatheterTrack[];
  mean_normal: [number, number, number];
  tangent_u: [number, number, number];
  tangent_v: [number, number, number];
  surface_centroid: [number, number, number];
  summary: TubingSummary;
}

export interface TrackUpdateResponse {
  track: CatheterTrack;
  summary: TubingSummary;
}

export interface TracksListResponse {
  tracks: CatheterTrack[];
  summary: TubingSummary;
}

export interface MoldParams {
  wall_thickness_mm: number;
  split_mode: MoldSplitMode;
  split_depth_mm: number;
  catheter_od_mm: number;
  guide_clearance_mm: number;
  pour_diameter_mm: number;
  vent_diameter_mm: number;
  include_alignment_pins: boolean;
  pin_diameter_mm: number;
  pin_clearance_mm: number;
  flange_width_mm: number;
  include_tubing_cores: boolean;
  core_pull_tab_length_mm: number;
}

export interface MoldResponse {
  part_a: MeshPayload;
  part_b: MeshPayload;
  positive_bolus: MeshPayload;
  tubing_cores_entry: MeshPayload | null;
  tubing_cores_exit: MeshPayload | null;
  explode_direction: [number, number, number];
  core_entry_explode_direction: [number, number, number];
  core_exit_explode_direction: [number, number, number];
  bolus_cavity_volume_ml: number;
  all_watertight: boolean;
  stats: Record<string, number | string | boolean>;
}

export interface SavedSessionInfo {
  session_id: string;
  patient_name: string;
  study_description: string;
  created_at: string;
  updated_at: string;
  has_bolus: boolean;
  bolus_volume_ml: number | null;
  channel_count: number;
  has_mold: boolean;
  active_step: number;
}

export interface SessionSaveResponse {
  session_id: string;
  saved_at: string;
}

export interface SessionSnapshotResponse {
  study: StudySummary;
  bolus: BolusResponse | null;
  tubing: TubingResponse | null;
  mold: MoldResponse | null;
  ui_state: Record<string, unknown>;
  saved_at: string;
}
