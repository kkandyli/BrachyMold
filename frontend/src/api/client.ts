import type {
  BolusBrushRequest,
  BolusParams,
  BolusResponse,
  CatheterTrack,
  ExportArtifact,
  MoldParams,
  MoldResponse,
  PhantomType,
  SavedSessionInfo,
  SessionSaveResponse,
  SessionSnapshotResponse,
  SlicePlane,
  SliceResponse,
  StudyRoles,
  StudySummary,
  TracksListResponse,
  TrackUpdateResponse,
  TubingParams,
  TubingResponse,
} from '../types/api';

class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail || `Request failed with status ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `HTTP ${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (typeof data?.detail === 'string') {
        detail = data.detail;
      } else if (Array.isArray(data?.detail)) {
        detail = data.detail
          .map((item: { msg?: string; loc?: string[] }) =>
            item.loc ? `${item.loc.join('.')}: ${item.msg}` : item.msg
          )
          .join('; ');
      } else if (data?.message) {
        detail = data.message;
      }
    } catch {
      const text = await res.text().catch(() => '');
      if (text) detail = text.slice(0, 300);
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  async health(): Promise<{ status: string }> {
    const res = await fetch('/api/health');
    return handleResponse<{ status: string }>(res);
  },

  async loadPhantom(phantomType: PhantomType): Promise<StudySummary> {
    const res = await fetch(`/api/study/phantom/${phantomType}`, {
      method: 'POST',
    });
    return handleResponse<StudySummary>(res);
  },

  async uploadStudy(files: FileList | File[]): Promise<StudySummary> {
    const formData = new FormData();
    Array.from(files).forEach((file) => {
      formData.append('files', file);
    });
    const res = await fetch('/api/study/upload', {
      method: 'POST',
      body: formData,
    });
    return handleResponse<StudySummary>(res);
  },

  async updateRoles(sessionId: string, roles: StudyRoles): Promise<StudySummary> {
    const res = await fetch(`/api/study/${sessionId}/roles`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(roles),
    });
    return handleResponse<StudySummary>(res);
  },

  async getSlice(
    sessionId: string,
    plane: SlicePlane,
    index: number,
    signal?: AbortSignal
  ): Promise<SliceResponse> {
    const params = new URLSearchParams({
      plane,
      index: String(Math.max(0, Math.round(index))),
    });
    const res = await fetch(`/api/study/${sessionId}/slice?${params.toString()}`, {
      signal,
    });
    return handleResponse<SliceResponse>(res);
  },

  async generateBolus(sessionId: string, params: BolusParams): Promise<BolusResponse> {
    const res = await fetch(`/api/study/${sessionId}/bolus`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
    return handleResponse<BolusResponse>(res);
  },

  async applyBolusBrush(
    sessionId: string,
    req: BolusBrushRequest
  ): Promise<BolusResponse> {
    const res = await fetch(`/api/study/${sessionId}/bolus/brush`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
    });
    return handleResponse<BolusResponse>(res);
  },

  async undoBolus(sessionId: string): Promise<BolusResponse> {
    const res = await fetch(`/api/study/${sessionId}/bolus/undo`, {
      method: 'POST',
    });
    return handleResponse<BolusResponse>(res);
  },

  async redoBolus(sessionId: string): Promise<BolusResponse> {
    const res = await fetch(`/api/study/${sessionId}/bolus/redo`, {
      method: 'POST',
    });
    return handleResponse<BolusResponse>(res);
  },

  async generateTubing(sessionId: string, params: TubingParams): Promise<TubingResponse> {
    const res = await fetch(`/api/study/${sessionId}/tubing/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
    return handleResponse<TubingResponse>(res);
  },

  async updateTrack(
    sessionId: string,
    trackId: string,
    controlPoints: [number, number, number][],
    snapToDepth: boolean
  ): Promise<TrackUpdateResponse> {
    const res = await fetch(`/api/study/${sessionId}/tubing/track/${trackId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        control_points: controlPoints,
        snap_to_depth: snapToDepth,
      }),
    });
    return handleResponse<TrackUpdateResponse>(res);
  },

  async shiftTrack(
    sessionId: string,
    trackId: string,
    lateralMm: number,
    depthMm: number
  ): Promise<TrackUpdateResponse> {
    const res = await fetch(`/api/study/${sessionId}/tubing/track/${trackId}/shift`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        lateral_mm: lateralMm,
        depth_mm: depthMm,
      }),
    });
    return handleResponse<TrackUpdateResponse>(res);
  },

  async deleteTrack(sessionId: string, trackId: string): Promise<TracksListResponse> {
    const res = await fetch(`/api/study/${sessionId}/tubing/track/${trackId}`, {
      method: 'DELETE',
    });
    return handleResponse<TracksListResponse>(res);
  },

  async addTrack(
    sessionId: string,
    options?: { lateral_offset_mm?: number; depth_mm?: number }
  ): Promise<TracksListResponse> {
    const res = await fetch(`/api/study/${sessionId}/tubing/add`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(options ?? {}),
    });
    return handleResponse<TracksListResponse>(res);
  },

  async reverseTubing(sessionId: string): Promise<{ tracks: CatheterTrack[] }> {
    const res = await fetch(`/api/study/${sessionId}/tubing/reverse`, {
      method: 'POST',
    });
    return handleResponse<{ tracks: CatheterTrack[] }>(res);
  },

  async generateMold(sessionId: string, params: MoldParams): Promise<MoldResponse> {
    const res = await fetch(`/api/study/${sessionId}/mold/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
    return handleResponse<MoldResponse>(res);
  },

  getExportUrl(sessionId: string, artifact: ExportArtifact): string {
    return `/api/study/${sessionId}/export/${artifact}`;
  },

  async listSessions(): Promise<SavedSessionInfo[]> {
    const res = await fetch('/api/sessions');
    return handleResponse<SavedSessionInfo[]>(res);
  },

  async getSessionSnapshot(sessionId: string): Promise<SessionSnapshotResponse> {
    const res = await fetch(`/api/study/${sessionId}/snapshot`);
    return handleResponse<SessionSnapshotResponse>(res);
  },

  async updateUiState(
    sessionId: string,
    uiState: Record<string, unknown>
  ): Promise<SessionSaveResponse> {
    const res = await fetch(`/api/study/${sessionId}/ui-state`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ui_state: uiState }),
    });
    return handleResponse<SessionSaveResponse>(res);
  },

  async saveSession(
    sessionId: string,
    uiState?: Record<string, unknown>
  ): Promise<SessionSaveResponse> {
    const res = await fetch(`/api/study/${sessionId}/save`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ui_state: uiState ?? {} }),
    });
    return handleResponse<SessionSaveResponse>(res);
  },

  async deleteSession(sessionId: string): Promise<{ status: string }> {
    const res = await fetch(`/api/sessions/${sessionId}`, {
      method: 'DELETE',
    });
    return handleResponse<{ status: string }>(res);
  },

  getProjectExportUrl(sessionId: string): string {
    return `/api/study/${sessionId}/export-project`;
  },

  async importProject(file: File): Promise<SessionSnapshotResponse> {
    const formData = new FormData();
    formData.append('file', file);
    const res = await fetch('/api/sessions/import-project', {
      method: 'POST',
      body: formData,
    });
    return handleResponse<SessionSnapshotResponse>(res);
  },
};
