import { create } from 'zustand';
import { api } from '../api/client';
import type {
  BolusBrushMode,
  BolusBrushTool,
  BolusParams,
  BolusResponse,
  MoldParams,
  MoldResponse,
  PhantomType,
  SavedSessionInfo,
  SessionSnapshotResponse,
  SlicePlane,
  StudyRoles,
  StudySummary,
  TubingParams,
  TubingResponse,
} from '../types/api';

export type WorkflowStep = 1 | 2 | 3 | 4;
export type ViewMode = '3d' | 'split' | '2d';
export type LayerKey =
  | 'body'
  | 'target'
  | 'oars'
  | 'bolus'
  | 'tracks'
  | 'partA'
  | 'partB'
  | 'coresEntry'
  | 'coresExit';

export interface LayerConfig {
  visible: boolean;
  opacity: number;
}

export interface ClippingState {
  enabled: boolean;
  axis: 'x' | 'y' | 'z';
  position: number; // normalized 0..1 across scene bounds
  flip: boolean;
}

export interface MPRState {
  plane: SlicePlane;
  index: number;
  indices: Record<SlicePlane, number>;
  windowWidth: number;
  windowLevel: number;
  refreshToken: number;
}

export interface BolusBrushState {
  tool: BolusBrushTool;
  brushMode: BolusBrushMode;
  radiusMm: number;
  clipToBody: boolean;
}

export interface ToastMessage {
  type: 'success' | 'info' | 'warning';
  message: string;
}

interface PlannerState {
  activeStep: WorkflowStep;
  viewMode: ViewMode;

  study: StudySummary | null;
  bolusParams: BolusParams;
  bolusResult: BolusResponse | null;
  bolusBrush: BolusBrushState;
  bolusEditing: boolean;
  tubingParams: TubingParams;
  tubingResult: TubingResponse | null;
  snapDragToDepth: boolean;
  selectedTrackId: string | null;
  selectedControlPointIndex: number | null;
  moldParams: MoldParams;
  moldResult: MoldResponse | null;
  explodeDistanceMm: number;

  layers: Record<LayerKey, LayerConfig>;
  showTrackLabels: boolean;
  clipping: ClippingState;
  cameraResetCounter: number;
  mpr: MPRState;

  busyAction: string | null;
  error: string | null;
  toast: ToastMessage | null;

  // Persistence & saved projects
  savedSessions: SavedSessionInfo[];
  lastSavedAt: string | null;
  isSaving: boolean;
  restoringSession: boolean;

  // Navigation & UI
  setActiveStep: (step: WorkflowStep) => void;
  setViewMode: (mode: ViewMode) => void;
  clearError: () => void;
  clearToast: () => void;
  showToast: (toast: ToastMessage) => void;

  // 3D Viewer controls
  setLayerVisible: (key: LayerKey, visible: boolean) => void;
  setLayerOpacity: (key: LayerKey, opacity: number) => void;
  setShowTrackLabels: (show: boolean) => void;
  setClipping: (patch: Partial<ClippingState>) => void;
  triggerCameraReset: () => void;
  setExplodeDistanceMm: (mm: number) => void;

  // 2D MPR controls
  setMprPlane: (plane: SlicePlane) => void;
  setMprIndex: (index: number) => void;
  setMprWindowLevel: (windowWidth: number, windowLevel: number) => void;

  // Parameter setters
  setBolusParams: (patch: Partial<BolusParams>) => void;
  setBolusBrush: (patch: Partial<BolusBrushState>) => void;
  setTubingParams: (patch: Partial<TubingParams>) => void;
  setSnapDragToDepth: (snap: boolean) => void;
  selectTrack: (trackId: string | null, cpIndex?: number | null) => void;
  setMoldParams: (patch: Partial<MoldParams>) => void;

  // API actions
  loadPhantom: (phantomType: PhantomType) => Promise<void>;
  uploadStudy: (files: FileList | File[]) => Promise<void>;
  updateRoles: (roles: StudyRoles) => Promise<void>;
  generateBolus: () => Promise<void>;
  applyBolusBrushStroke: (
    plane: SlicePlane,
    sliceIndex: number,
    pointsUv: [number, number][]
  ) => Promise<void>;
  undoBolusEdit: () => Promise<void>;
  redoBolusEdit: () => Promise<void>;
  generateTubing: () => Promise<void>;
  updateTrackControlPoints: (
    trackId: string,
    controlPoints: [number, number, number][]
  ) => Promise<void>;
  shiftTrack: (trackId: string, lateralMm: number, depthMm?: number) => Promise<void>;
  deleteTrack: (trackId: string) => Promise<void>;
  addTrack: (options?: { lateral_offset_mm?: number; depth_mm?: number }) => Promise<void>;
  reverseTubing: () => Promise<void>;
  generateMold: () => Promise<void>;

  // Persistence actions
  fetchSavedSessions: () => Promise<void>;
  restoreLastSession: () => Promise<void>;
  loadSavedSession: (sessionId: string) => Promise<void>;
  saveCurrentSession: () => Promise<void>;
  deleteSavedSession: (sessionId: string) => Promise<void>;
  importProjectFile: (file: File) => Promise<void>;
}

const DEFAULT_LAYERS: Record<LayerKey, LayerConfig> = {
  body: { visible: true, opacity: 0.45 },
  target: { visible: true, opacity: 0.72 },
  oars: { visible: true, opacity: 0.65 },
  bolus: { visible: true, opacity: 0.58 },
  tracks: { visible: true, opacity: 1.0 },
  partA: { visible: true, opacity: 0.78 },
  partB: { visible: true, opacity: 0.78 },
  coresEntry: { visible: true, opacity: 1.0 },
  coresExit: { visible: true, opacity: 1.0 },
};

const DEFAULT_BOLUS_PARAMS: BolusParams = {
  mode: 'generate',
  bolus_roi: null,
  thickness_mm: 10.0,
  lateral_margin_mm: 15.0,
  smooth_iters: 10,
  oar_exclusion_mm: 0.0,
};

const DEFAULT_BOLUS_BRUSH: BolusBrushState = {
  tool: 'off',
  brushMode: '3d',
  radiusMm: 6.0,
  clipToBody: true,
};

const DEFAULT_TUBING_PARAMS: TubingParams = {
  spacing_mm: 5.0,
  depth_mm: 5.0,
  angle_deg: 0,
  lateral_offset_mm: 0.0,
  coverage_margin_mm: 5.0,
  catheter_od_mm: 2.0,
  min_bend_radius_mm: 15.0,
  extension_mm: 25.0,
  reverse_direction: false,
};

const DEFAULT_MOLD_PARAMS: MoldParams = {
  wall_thickness_mm: 5.0,
  split_mode: 'clamshell',
  split_depth_mm: 5.0,
  catheter_od_mm: 2.0,
  guide_clearance_mm: 0.6,
  pour_diameter_mm: 10.0,
  vent_diameter_mm: 3.0,
  include_alignment_pins: true,
  pin_diameter_mm: 4.0,
  pin_clearance_mm: 0.45,
  flange_width_mm: 8.0,
  include_tubing_cores: false,
  core_pull_tab_length_mm: 8.0,
};

function getCenterIndex(study: StudySummary, plane: SlicePlane): number {
  const [nz, ny, nx] = study.dimensions;
  if (plane === 'axial') return Math.floor(nz / 2);
  if (plane === 'coronal') return Math.floor(ny / 2);
  return Math.floor(nx / 2);
}

function getInitialIndices(study: StudySummary): Record<SlicePlane, number> {
  return {
    axial: getCenterIndex(study, 'axial'),
    sagittal: getCenterIndex(study, 'sagittal'),
    coronal: getCenterIndex(study, 'coronal'),
  };
}

function formatError(err: unknown): string {
  if (err instanceof Error) return err.message;
  return String(err);
}

// Serializes consecutive bolus brush / undo / redo mutations so rapid strokes
// never race on the backend undo stack and never drop user input.
let bolusEditQueue: Promise<void> = Promise.resolve();
let pendingBolusEditCount = 0;

const ACTIVE_SESSION_STORAGE_KEY = 'brachymold_active_session_v1';
const UI_SYNC_DEBOUNCE_MS = 600;
let uiSyncTimer: number | null = null;

function buildUiStateSnapshot(state: PlannerState): Record<string, unknown> {
  return {
    activeStep: state.activeStep,
    viewMode: state.viewMode,
    bolusParams: state.bolusParams,
    tubingParams: state.tubingParams,
    moldParams: state.moldParams,
    mpr: {
      plane: state.mpr.plane,
      index: state.mpr.index,
      indices: state.mpr.indices,
      windowWidth: state.mpr.windowWidth,
      windowLevel: state.mpr.windowLevel,
    },
    layers: state.layers,
    explodeDistanceMm: state.explodeDistanceMm,
    showTrackLabels: state.showTrackLabels,
    snapDragToDepth: state.snapDragToDepth,
  };
}

function writeLocalSessionPointer(
  sessionId: string,
  uiState: Record<string, unknown>,
  savedAt: string
): void {
  try {
    window.localStorage.setItem(
      ACTIVE_SESSION_STORAGE_KEY,
      JSON.stringify({ sessionId, uiState, savedAt })
    );
  } catch {
    // Ignore storage quota/privacy mode failures
  }
}

function readLocalSessionPointer(): { sessionId: string } | null {
  try {
    const raw = window.localStorage.getItem(ACTIVE_SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { sessionId?: unknown };
    if (typeof parsed?.sessionId === 'string' && parsed.sessionId.length >= 8) {
      return { sessionId: parsed.sessionId };
    }
    return null;
  } catch {
    return null;
  }
}

function clearLocalSessionPointer(): void {
  try {
    window.localStorage.removeItem(ACTIVE_SESSION_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

function cancelUiStateSync(): void {
  if (uiSyncTimer !== null) {
    window.clearTimeout(uiSyncTimer);
    uiSyncTimer = null;
  }
}

function clampSliceIndex(study: StudySummary, plane: SlicePlane, raw: unknown): number {
  const [nz, ny, nx] = study.dimensions;
  const maxIdx =
    plane === 'axial'
      ? Math.max(0, nz - 1)
      : plane === 'coronal'
        ? Math.max(0, ny - 1)
        : Math.max(0, nx - 1);
  const num = typeof raw === 'number' && Number.isFinite(raw) ? Math.round(raw) : Math.floor((maxIdx + 1) / 2);
  return Math.max(0, Math.min(maxIdx, num));
}

function scheduleUiStateSync(
  get: () => PlannerState,
  set: (partial: Partial<PlannerState>) => void
): void {
  const state = get();
  if (!state.study) return;
  const sessionId = state.study.session_id;
  const uiState = buildUiStateSnapshot(state);
  const nowIso = new Date().toISOString();
  writeLocalSessionPointer(sessionId, uiState, nowIso);

  cancelUiStateSync();
  uiSyncTimer = window.setTimeout(() => {
    uiSyncTimer = null;
    const latest = get();
    if (!latest.study || latest.study.session_id !== sessionId) return;
    const latestUi = buildUiStateSnapshot(latest);
    set({ isSaving: true });
    api
      .updateUiState(sessionId, latestUi)
      .then((res) => {
        if (get().study?.session_id !== sessionId) {
          set({ isSaving: false });
          return;
        }
        writeLocalSessionPointer(sessionId, latestUi, res.saved_at);
        set({ lastSavedAt: res.saved_at, isSaving: false });
      })
      .catch(() => {
        set({ isSaving: false });
      });
  }, UI_SYNC_DEBOUNCE_MS);
}

function mergeLayers(raw: unknown): Record<LayerKey, LayerConfig> {
  const merged: Record<LayerKey, LayerConfig> = { ...DEFAULT_LAYERS };
  if (raw && typeof raw === 'object') {
    const obj = raw as Record<string, Partial<LayerConfig>>;
    (Object.keys(DEFAULT_LAYERS) as LayerKey[]).forEach((key) => {
      const entry = obj[key];
      if (entry && typeof entry === 'object') {
        merged[key] = {
          visible:
            typeof entry.visible === 'boolean'
              ? entry.visible
              : DEFAULT_LAYERS[key].visible,
          opacity:
            typeof entry.opacity === 'number' && Number.isFinite(entry.opacity)
              ? Math.max(0.05, Math.min(1, entry.opacity))
              : DEFAULT_LAYERS[key].opacity,
        };
      }
    });
  }
  return merged;
}

function hydrateFromSnapshot(
  snapshot: SessionSnapshotResponse,
  set: (partial: Partial<PlannerState> | ((s: PlannerState) => Partial<PlannerState>)) => void,
  get: () => PlannerState,
  toastMessage?: string
): void {
  cancelUiStateSync();
  const ui = (snapshot.ui_state || {}) as Record<string, unknown>;
  const study = snapshot.study;

  const rawStep = ui.activeStep;
  const activeStep: WorkflowStep =
    rawStep === 1 || rawStep === 2 || rawStep === 3 || rawStep === 4 ? rawStep : 1;

  const rawView = ui.viewMode;
  const viewMode: ViewMode =
    rawView === '3d' || rawView === 'split' || rawView === '2d' ? rawView : 'split';

  const bolusParams: BolusParams = {
    ...DEFAULT_BOLUS_PARAMS,
    bolus_roi: study.roles.bolus_roi,
    ...(ui.bolusParams && typeof ui.bolusParams === 'object'
      ? (ui.bolusParams as Partial<BolusParams>)
      : {}),
  };

  const tubingParams: TubingParams = {
    ...DEFAULT_TUBING_PARAMS,
    ...(ui.tubingParams && typeof ui.tubingParams === 'object'
      ? (ui.tubingParams as Partial<TubingParams>)
      : {}),
  };

  const moldParams: MoldParams = {
    ...DEFAULT_MOLD_PARAMS,
    ...(ui.moldParams && typeof ui.moldParams === 'object'
      ? (ui.moldParams as Partial<MoldParams>)
      : {}),
  };

  const defaultIndices = getInitialIndices(study);
  const rawMpr = ui.mpr && typeof ui.mpr === 'object' ? (ui.mpr as Record<string, unknown>) : {};
  const plane: SlicePlane =
    rawMpr.plane === 'axial' || rawMpr.plane === 'sagittal' || rawMpr.plane === 'coronal'
      ? rawMpr.plane
      : 'axial';
  const rawIndices =
    rawMpr.indices && typeof rawMpr.indices === 'object'
      ? (rawMpr.indices as Record<string, unknown>)
      : {};
  const indices: Record<SlicePlane, number> = {
    axial: clampSliceIndex(study, 'axial', rawIndices.axial ?? defaultIndices.axial),
    sagittal: clampSliceIndex(study, 'sagittal', rawIndices.sagittal ?? defaultIndices.sagittal),
    coronal: clampSliceIndex(study, 'coronal', rawIndices.coronal ?? defaultIndices.coronal),
  };
  const index = clampSliceIndex(study, plane, rawMpr.index ?? indices[plane]);
  indices[plane] = index;

  const windowWidth =
    typeof rawMpr.windowWidth === 'number' && rawMpr.windowWidth > 0 ? rawMpr.windowWidth : 400;
  const windowLevel =
    typeof rawMpr.windowLevel === 'number' && Number.isFinite(rawMpr.windowLevel)
      ? rawMpr.windowLevel
      : 40;

  const layers = mergeLayers(ui.layers);
  const explodeDistanceMm =
    typeof ui.explodeDistanceMm === 'number' && Number.isFinite(ui.explodeDistanceMm)
      ? Math.max(0, Math.min(50, ui.explodeDistanceMm))
      : 0;
  const showTrackLabels = typeof ui.showTrackLabels === 'boolean' ? ui.showTrackLabels : true;
  const snapDragToDepth = typeof ui.snapDragToDepth === 'boolean' ? ui.snapDragToDepth : true;

  set((state) => ({
    activeStep,
    viewMode,
    study,
    bolusParams,
    bolusResult: snapshot.bolus,
    bolusBrush: { ...DEFAULT_BOLUS_BRUSH },
    bolusEditing: false,
    tubingParams,
    tubingResult: snapshot.tubing,
    snapDragToDepth,
    selectedTrackId: null,
    selectedControlPointIndex: null,
    moldParams,
    moldResult: snapshot.mold,
    explodeDistanceMm,
    layers,
    showTrackLabels,
    cameraResetCounter: state.cameraResetCounter + 1,
    mpr: {
      plane,
      index,
      indices,
      windowWidth,
      windowLevel,
      refreshToken: state.mpr.refreshToken + 1,
    },
    lastSavedAt: snapshot.saved_at,
    isSaving: false,
    busyAction: null,
    error: null,
    ...(toastMessage ? { toast: { type: 'info', message: toastMessage } } : {}),
  }));

  writeLocalSessionPointer(study.session_id, buildUiStateSnapshot(get()), snapshot.saved_at);
}

function recordLocalSave(get: () => PlannerState, set: (partial: Partial<PlannerState>) => void): void {
  const state = get();
  if (!state.study) return;
  const nowIso = new Date().toISOString();
  writeLocalSessionPointer(state.study.session_id, buildUiStateSnapshot(state), nowIso);
  set({ lastSavedAt: nowIso });
}

export const usePlannerStore = create<PlannerState>((set, get) => ({
  activeStep: 1,
  viewMode: 'split',

  study: null,
  bolusParams: { ...DEFAULT_BOLUS_PARAMS },
  bolusResult: null,
  bolusBrush: { ...DEFAULT_BOLUS_BRUSH },
  bolusEditing: false,
  tubingParams: { ...DEFAULT_TUBING_PARAMS },
  tubingResult: null,
  snapDragToDepth: true,
  selectedTrackId: null,
  selectedControlPointIndex: null,
  moldParams: { ...DEFAULT_MOLD_PARAMS },
  moldResult: null,
  explodeDistanceMm: 0,

  layers: { ...DEFAULT_LAYERS },
  showTrackLabels: true,
  clipping: {
    enabled: false,
    axis: 'z',
    position: 0.5,
    flip: false,
  },
  cameraResetCounter: 0,
  mpr: {
    plane: 'axial',
    index: 0,
    indices: { axial: 0, sagittal: 0, coronal: 0 },
    windowWidth: 400,
    windowLevel: 40,
    refreshToken: 0,
  },

  busyAction: null,
  error: null,
  toast: null,

  savedSessions: [],
  lastSavedAt: null,
  isSaving: false,
  restoringSession: false,

  setActiveStep: (step) => {
    set((state) => ({
      activeStep: step,
      bolusBrush:
        step !== 2 && state.bolusBrush.tool !== 'off'
          ? { ...state.bolusBrush, tool: 'off' }
          : state.bolusBrush,
    }));
    scheduleUiStateSync(get, set);
  },
  setViewMode: (mode) => {
    set({ viewMode: mode });
    scheduleUiStateSync(get, set);
  },
  clearError: () => set({ error: null }),
  clearToast: () => set({ toast: null }),
  showToast: (toast) => set({ toast }),

  setLayerVisible: (key, visible) => {
    set((state) => ({
      layers: {
        ...state.layers,
        [key]: { ...state.layers[key], visible },
      },
    }));
    scheduleUiStateSync(get, set);
  },

  setLayerOpacity: (key, opacity) => {
    set((state) => ({
      layers: {
        ...state.layers,
        [key]: { ...state.layers[key], opacity },
      },
    }));
    scheduleUiStateSync(get, set);
  },

  setShowTrackLabels: (show) => {
    set({ showTrackLabels: show });
    scheduleUiStateSync(get, set);
  },

  setClipping: (patch) =>
    set((state) => ({
      clipping: { ...state.clipping, ...patch },
    })),

  triggerCameraReset: () =>
    set((state) => ({ cameraResetCounter: state.cameraResetCounter + 1 })),

  setExplodeDistanceMm: (mm) => {
    set({ explodeDistanceMm: mm });
    scheduleUiStateSync(get, set);
  },

  setMprPlane: (plane) => {
    set((state) => {
      const remembered = state.mpr.indices[plane];
      const nextIndex =
        typeof remembered === 'number'
          ? remembered
          : state.study
            ? getCenterIndex(state.study, plane)
            : 0;
      return {
        mpr: { ...state.mpr, plane, index: nextIndex },
      };
    });
    scheduleUiStateSync(get, set);
  },

  setMprIndex: (index) => {
    set((state) => ({
      mpr: {
        ...state.mpr,
        index,
        indices: {
          ...state.mpr.indices,
          [state.mpr.plane]: index,
        },
      },
    }));
    scheduleUiStateSync(get, set);
  },

  setMprWindowLevel: (windowWidth, windowLevel) => {
    set((state) => ({
      mpr: { ...state.mpr, windowWidth, windowLevel },
    }));
    scheduleUiStateSync(get, set);
  },

  setBolusParams: (patch) => {
    set((state) => ({
      bolusParams: { ...state.bolusParams, ...patch },
    }));
    scheduleUiStateSync(get, set);
  },

  setBolusBrush: (patch) =>
    set((state) => {
      const nextBrush = { ...state.bolusBrush, ...patch };
      const activatingBrush = patch.tool === 'paint' || patch.tool === 'erase';
      const nextViewMode: ViewMode =
        activatingBrush && state.viewMode === '3d' ? 'split' : state.viewMode;
      return {
        bolusBrush: nextBrush,
        viewMode: nextViewMode,
        layers: activatingBrush
          ? {
              ...state.layers,
              bolus: { ...state.layers.bolus, visible: true },
            }
          : state.layers,
      };
    }),

  setTubingParams: (patch) => {
    set((state) => ({
      tubingParams: { ...state.tubingParams, ...patch },
    }));
    scheduleUiStateSync(get, set);
  },

  setSnapDragToDepth: (snap) => {
    set({ snapDragToDepth: snap });
    scheduleUiStateSync(get, set);
  },

  selectTrack: (trackId, cpIndex = null) =>
    set({
      selectedTrackId: trackId,
      selectedControlPointIndex: cpIndex,
    }),

  setMoldParams: (patch) => {
    set((state) => ({
      moldParams: { ...state.moldParams, ...patch },
    }));
    scheduleUiStateSync(get, set);
  },

  loadPhantom: async (phantomType) => {
    set({ busyAction: `Loading ${phantomType} phantom...`, error: null });
    try {
      const study = await api.loadPhantom(phantomType);
      const plane = get().mpr.plane;
      const indices = getInitialIndices(study);
      set((state) => ({
        study,
        bolusParams: {
          ...DEFAULT_BOLUS_PARAMS,
          bolus_roi: study.roles.bolus_roi,
        },
        bolusResult: null,
        bolusBrush: { ...DEFAULT_BOLUS_BRUSH },
        bolusEditing: false,
        tubingResult: null,
        moldResult: null,
        selectedTrackId: null,
        selectedControlPointIndex: null,
        explodeDistanceMm: 0,
        layers: { ...DEFAULT_LAYERS },
        cameraResetCounter: state.cameraResetCounter + 1,
        mpr: {
          ...state.mpr,
          index: indices[plane],
          indices,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
        toast: {
          type: 'success',
          message: `Loaded ${study.patient_name} (${study.rois.length} ROIs)`,
        },
      }));
      recordLocalSave(get, set);
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  uploadStudy: async (files) => {
    const fileCount = files.length;
    set({
      busyAction: `Uploading & parsing ${fileCount} DICOM file${fileCount === 1 ? '' : 's'}...`,
      error: null,
    });
    try {
      const study = await api.uploadStudy(files);
      const plane = get().mpr.plane;
      const indices = getInitialIndices(study);
      set((state) => ({
        study,
        bolusParams: {
          ...DEFAULT_BOLUS_PARAMS,
          bolus_roi: study.roles.bolus_roi,
        },
        bolusResult: null,
        bolusBrush: { ...DEFAULT_BOLUS_BRUSH },
        bolusEditing: false,
        tubingResult: null,
        moldResult: null,
        selectedTrackId: null,
        selectedControlPointIndex: null,
        explodeDistanceMm: 0,
        layers: { ...DEFAULT_LAYERS },
        cameraResetCounter: state.cameraResetCounter + 1,
        mpr: {
          ...state.mpr,
          index: indices[plane],
          indices,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
        toast: {
          type: 'success',
          message: `Imported DICOM study: ${study.patient_name}`,
        },
      }));
      recordLocalSave(get, set);
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  updateRoles: async (roles) => {
    const study = get().study;
    if (!study) return;
    set({ busyAction: 'Updating ROI roles...', error: null });
    try {
      const updated = await api.updateRoles(study.session_id, roles);
      set((state) => ({
        study: updated,
        bolusParams: {
          ...state.bolusParams,
          bolus_roi: updated.roles.bolus_roi,
        },
        mpr: {
          ...state.mpr,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
        toast: { type: 'info', message: 'ROI role assignments updated' },
      }));
      recordLocalSave(get, set);
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  generateBolus: async () => {
    const { study, bolusParams } = get();
    if (!study) return;
    set({
      busyAction:
        bolusParams.mode === 'import'
          ? 'Importing Eclipse bolus mesh...'
          : 'Generating conformal bolus...',
      error: null,
    });
    try {
      const payload: BolusParams = {
        ...bolusParams,
        bolus_roi: bolusParams.bolus_roi ?? study.roles.bolus_roi ?? null,
      };
      const bolusResult = await api.generateBolus(study.session_id, payload);
      set((state) => ({
        bolusResult,
        moldResult: null,
        explodeDistanceMm: 0,
        layers: {
          ...state.layers,
          bolus: { ...state.layers.bolus, visible: true },
        },
        mpr: {
          ...state.mpr,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
        toast: {
          type: 'success',
          message: `Bolus ready: ${bolusResult.volume_ml.toFixed(1)} mL (${bolusResult.surface_area_cm2.toFixed(1)} cm²)`,
        },
      }));
      recordLocalSave(get, set);
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  applyBolusBrushStroke: async (plane, sliceIndex, pointsUv) => {
    const { study, bolusResult, bolusBrush, bolusParams } = get();
    if (!study || !bolusResult || bolusBrush.tool === 'off' || pointsUv.length === 0) {
      return;
    }

    const sessionId = study.session_id;
    const req = {
      plane,
      slice_index: Math.max(0, Math.round(sliceIndex)),
      action: bolusBrush.tool,
      brush_mode: bolusBrush.brushMode,
      radius_mm: bolusBrush.radiusMm,
      points_uv: pointsUv,
      clip_to_body: bolusBrush.clipToBody,
      smooth_iters: Math.max(0, Math.min(50, Math.round(bolusParams.smooth_iters))),
    } as const;

    pendingBolusEditCount += 1;
    set({ bolusEditing: true, error: null });

    const run = bolusEditQueue.then(async () => {
      try {
        const current = get();
        if (!current.study || current.study.session_id !== sessionId || !current.bolusResult) {
          return;
        }
        const updated = await api.applyBolusBrush(sessionId, {
          ...req,
          points_uv: pointsUv,
        });
        if (get().study?.session_id !== sessionId) return;
        set((state) => ({
          bolusResult: updated,
          tubingResult: null,
          moldResult: null,
          selectedTrackId: null,
          selectedControlPointIndex: null,
          explodeDistanceMm: 0,
          layers: {
            ...state.layers,
            bolus: { ...state.layers.bolus, visible: true },
          },
          mpr: {
            ...state.mpr,
            refreshToken: state.mpr.refreshToken + 1,
          },
        }));
        recordLocalSave(get, set);
      } catch (err) {
        if (get().study?.session_id === sessionId) {
          set({ error: formatError(err) });
        }
      } finally {
        pendingBolusEditCount = Math.max(0, pendingBolusEditCount - 1);
        if (pendingBolusEditCount === 0) {
          set({ bolusEditing: false });
        }
      }
    });

    bolusEditQueue = run;
    await run;
  },

  undoBolusEdit: async () => {
    const { study, bolusResult } = get();
    if (!study || !bolusResult) return;
    if (pendingBolusEditCount === 0 && !bolusResult.can_undo) return;

    const sessionId = study.session_id;
    pendingBolusEditCount += 1;
    set({ bolusEditing: true, error: null });

    const run = bolusEditQueue.then(async () => {
      try {
        const current = get();
        if (
          !current.study ||
          current.study.session_id !== sessionId ||
          !current.bolusResult?.can_undo
        ) {
          return;
        }
        const updated = await api.undoBolus(sessionId);
        if (get().study?.session_id !== sessionId) return;
        set((state) => ({
          bolusResult: updated,
          tubingResult: null,
          moldResult: null,
          selectedTrackId: null,
          selectedControlPointIndex: null,
          explodeDistanceMm: 0,
          layers: {
            ...state.layers,
            bolus: { ...state.layers.bolus, visible: true },
          },
          mpr: {
            ...state.mpr,
            refreshToken: state.mpr.refreshToken + 1,
          },
        }));
        recordLocalSave(get, set);
      } catch (err) {
        if (get().study?.session_id === sessionId) {
          set({ error: formatError(err) });
        }
      } finally {
        pendingBolusEditCount = Math.max(0, pendingBolusEditCount - 1);
        if (pendingBolusEditCount === 0) {
          set({ bolusEditing: false });
        }
      }
    });

    bolusEditQueue = run;
    await run;
  },

  redoBolusEdit: async () => {
    const { study, bolusResult } = get();
    if (!study || !bolusResult) return;
    if (pendingBolusEditCount === 0 && !bolusResult.can_redo) return;

    const sessionId = study.session_id;
    pendingBolusEditCount += 1;
    set({ bolusEditing: true, error: null });

    const run = bolusEditQueue.then(async () => {
      try {
        const current = get();
        if (
          !current.study ||
          current.study.session_id !== sessionId ||
          !current.bolusResult?.can_redo
        ) {
          return;
        }
        const updated = await api.redoBolus(sessionId);
        if (get().study?.session_id !== sessionId) return;
        set((state) => ({
          bolusResult: updated,
          tubingResult: null,
          moldResult: null,
          selectedTrackId: null,
          selectedControlPointIndex: null,
          explodeDistanceMm: 0,
          layers: {
            ...state.layers,
            bolus: { ...state.layers.bolus, visible: true },
          },
          mpr: {
            ...state.mpr,
            refreshToken: state.mpr.refreshToken + 1,
          },
        }));
        recordLocalSave(get, set);
      } catch (err) {
        if (get().study?.session_id === sessionId) {
          set({ error: formatError(err) });
        }
      } finally {
        pendingBolusEditCount = Math.max(0, pendingBolusEditCount - 1);
        if (pendingBolusEditCount === 0) {
          set({ bolusEditing: false });
        }
      }
    });

    bolusEditQueue = run;
    await run;
  },

  generateTubing: async () => {
    const { study, tubingParams } = get();
    if (!study) return;
    set({ busyAction: 'Computing surface-parallel catheter tracks...', error: null });
    try {
      const tubingResult = await api.generateTubing(study.session_id, tubingParams);
      set((state) => ({
        tubingResult,
        moldResult: null,
        explodeDistanceMm: 0,
        selectedTrackId: null,
        selectedControlPointIndex: null,
        moldParams: {
          ...state.moldParams,
          split_depth_mm: tubingParams.depth_mm,
          catheter_od_mm: tubingParams.catheter_od_mm,
        },
        layers: {
          ...state.layers,
          tracks: { ...state.layers.tracks, visible: true },
        },
        mpr: {
          ...state.mpr,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
        toast: {
          type: tubingResult.summary.warning_count > 0 ? 'warning' : 'success',
          message:
            tubingResult.summary.warning_count > 0
              ? `Generated ${tubingResult.summary.channel_count} channels (${tubingResult.summary.warning_count} bend radius alert${tubingResult.summary.warning_count > 1 ? 's' : ''})`
              : `Generated ${tubingResult.summary.channel_count} catheter channels — all pass QA`,
        },
      }));
      recordLocalSave(get, set);
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  updateTrackControlPoints: async (trackId, controlPoints) => {
    const { study, snapDragToDepth, tubingResult } = get();
    if (!study || !tubingResult) return;
    set({ busyAction: 'Updating catheter spline...', error: null });
    try {
      const res = await api.updateTrack(
        study.session_id,
        trackId,
        controlPoints,
        snapDragToDepth
      );
      set((state) => ({
        tubingResult: state.tubingResult
          ? {
              ...state.tubingResult,
              tracks: state.tubingResult.tracks.map((t) =>
                t.id === trackId ? res.track : t
              ),
              summary: res.summary,
            }
          : null,
        moldResult: null,
        mpr: {
          ...state.mpr,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
      }));
      recordLocalSave(get, set);
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  shiftTrack: async (trackId, lateralMm, depthMm = 0) => {
    const { study, tubingResult } = get();
    if (!study || !tubingResult) return;
    set({ busyAction: 'Shifting catheter track...', error: null });
    try {
      const res = await api.shiftTrack(study.session_id, trackId, lateralMm, depthMm);
      set((state) => ({
        tubingResult: state.tubingResult
          ? {
              ...state.tubingResult,
              tracks: state.tubingResult.tracks.map((t) =>
                t.id === trackId ? res.track : t
              ),
              summary: res.summary,
            }
          : null,
        moldResult: null,
        mpr: {
          ...state.mpr,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
      }));
      recordLocalSave(get, set);
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  deleteTrack: async (trackId) => {
    const { study, tubingResult, selectedTrackId } = get();
    if (!study || !tubingResult) return;
    set({ busyAction: 'Removing catheter track...', error: null });
    try {
      const res = await api.deleteTrack(study.session_id, trackId);
      set((state) => ({
        tubingResult: state.tubingResult
          ? {
              ...state.tubingResult,
              tracks: res.tracks,
              summary: res.summary,
            }
          : null,
        selectedTrackId: selectedTrackId === trackId ? null : selectedTrackId,
        selectedControlPointIndex:
          selectedTrackId === trackId ? null : state.selectedControlPointIndex,
        moldResult: null,
        mpr: {
          ...state.mpr,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
      }));
      recordLocalSave(get, set);
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  addTrack: async (options) => {
    const { study, tubingResult } = get();
    if (!study || !tubingResult) return;
    set({ busyAction: 'Adding catheter channel...', error: null });
    try {
      const res = await api.addTrack(study.session_id, options);
      const added = res.tracks[res.tracks.length - 1];
      set((state) => ({
        tubingResult: state.tubingResult
          ? {
              ...state.tubingResult,
              tracks: res.tracks,
              summary: res.summary,
            }
          : null,
        selectedTrackId: added ? added.id : state.selectedTrackId,
        selectedControlPointIndex: null,
        moldResult: null,
        mpr: {
          ...state.mpr,
          refreshToken: state.mpr.refreshToken + 1,
        },
        busyAction: null,
        toast: { type: 'info', message: `Added Channel #${added?.channel_number ?? res.tracks.length}` },
      }));
      recordLocalSave(get, set);
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  reverseTubing: async () => {
    const { study, tubingResult } = get();
    if (!study || !tubingResult) return;
    set({ busyAction: 'Flipping entry/exit direction...', error: null });
    try {
      const res = await api.reverseTubing(study.session_id);
      set((state) => ({
        tubingParams: {
          ...state.tubingParams,
          reverse_direction: !state.tubingParams.reverse_direction,
        },
        tubingResult: state.tubingResult
          ? {
              ...state.tubingResult,
              tracks: res.tracks,
            }
          : null,
        moldResult: null,
        busyAction: null,
        toast: { type: 'info', message: 'Flipped catheter entry/exit direction' },
      }));
      recordLocalSave(get, set);
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  generateMold: async () => {
    const { study, moldParams, tubingParams } = get();
    if (!study) return;
    set({
      busyAction: moldParams.include_tubing_cores
        ? 'Generating 2-part mold & apex-split PLA cores...'
        : 'Generating 2-part Ecoflex casting mold...',
      error: null,
    });
    try {
      const reqParams: MoldParams = {
        ...moldParams,
        catheter_od_mm: tubingParams.catheter_od_mm,
      };
      const moldResult = await api.generateMold(study.session_id, reqParams);
      const hasCores = Boolean(moldResult.tubing_cores_entry || moldResult.tubing_cores_exit);
      set((state) => ({
        moldParams: reqParams,
        moldResult,
        layers: {
          ...state.layers,
          partA: { ...state.layers.partA, visible: true },
          partB: { ...state.layers.partB, visible: true },
          coresEntry: { ...state.layers.coresEntry, visible: hasCores },
          coresExit: { ...state.layers.coresExit, visible: hasCores },
          tracks: { ...state.layers.tracks, visible: !hasCores },
          bolus: { ...state.layers.bolus, visible: true, opacity: 0.35 },
        },
        busyAction: null,
        toast: {
          type: moldResult.all_watertight ? 'success' : 'warning',
          message: moldResult.all_watertight
            ? hasCores
              ? `Watertight mold + apex-split PLA cores generated (${moldResult.bolus_cavity_volume_ml.toFixed(1)} mL cavity)`
              : `Watertight 2-part mold ready for 6F catheters & Ecoflex (${moldResult.bolus_cavity_volume_ml.toFixed(1)} mL)`
            : 'Mold generated — check manifold status before slicing',
        },
      }));
      recordLocalSave(get, set);
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  fetchSavedSessions: async () => {
    try {
      const savedSessions = await api.listSessions();
      set({ savedSessions });
    } catch {
      // Non-fatal: keep existing list
    }
  },

  restoreLastSession: async () => {
    const pointer = readLocalSessionPointer();
    if (!pointer) {
      await get().fetchSavedSessions();
      return;
    }
    set({ restoringSession: true });
    try {
      const snapshot = await api.getSessionSnapshot(pointer.sessionId);
      hydrateFromSnapshot(
        snapshot,
        set,
        get,
        `Restored saved session: ${snapshot.study.patient_name}`
      );
    } catch {
      clearLocalSessionPointer();
    } finally {
      set({ restoringSession: false });
      await get().fetchSavedSessions();
    }
  },

  loadSavedSession: async (sessionId) => {
    set({ busyAction: 'Restoring saved project...', error: null });
    try {
      const snapshot = await api.getSessionSnapshot(sessionId);
      hydrateFromSnapshot(
        snapshot,
        set,
        get,
        `Resumed project: ${snapshot.study.patient_name}`
      );
      void get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },

  saveCurrentSession: async () => {
    const { study } = get();
    if (!study) return;
    cancelUiStateSync();
    set({ isSaving: true, error: null });
    try {
      const uiState = buildUiStateSnapshot(get());
      const res = await api.saveSession(study.session_id, uiState);
      writeLocalSessionPointer(study.session_id, uiState, res.saved_at);
      set({
        lastSavedAt: res.saved_at,
        isSaving: false,
        toast: { type: 'success', message: 'Progress saved' },
      });
      void get().fetchSavedSessions();
    } catch (err) {
      set({ isSaving: false, error: formatError(err) });
    }
  },

  deleteSavedSession: async (sessionId) => {
    set({ error: null });
    try {
      await api.deleteSession(sessionId);
      const activeId = get().study?.session_id;
      if (activeId === sessionId) {
        cancelUiStateSync();
        clearLocalSessionPointer();
        set((state) => ({
          study: null,
          bolusResult: null,
          bolusBrush: { ...DEFAULT_BOLUS_BRUSH },
          bolusEditing: false,
          tubingResult: null,
          moldResult: null,
          selectedTrackId: null,
          selectedControlPointIndex: null,
          explodeDistanceMm: 0,
          activeStep: 1,
          lastSavedAt: null,
          mpr: {
            ...state.mpr,
            refreshToken: state.mpr.refreshToken + 1,
          },
          toast: { type: 'info', message: 'Deleted saved project' },
        }));
      } else {
        set({ toast: { type: 'info', message: 'Deleted saved project' } });
      }
      await get().fetchSavedSessions();
    } catch (err) {
      set({ error: formatError(err) });
    }
  },

  importProjectFile: async (file) => {
    set({ busyAction: `Importing ${file.name}...`, error: null });
    try {
      const snapshot = await api.importProject(file);
      hydrateFromSnapshot(
        snapshot,
        set,
        get,
        `Imported project: ${snapshot.study.patient_name}`
      );
      await get().fetchSavedSessions();
    } catch (err) {
      set({ busyAction: null, error: formatError(err) });
    }
  },
}));
