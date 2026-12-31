import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  Eraser,
  Grid2x2,
  Loader2,
  Paintbrush,
  Redo2,
  SlidersHorizontal,
  Undo2,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { api } from '../api/client';
import { usePlannerStore } from '../store/usePlannerStore';
import type { SlicePlane, SliceResponse } from '../types/api';

interface PlaneViewportTransform {
  zoom: number;
  panX: number;
  panY: number;
}

interface DrawMetrics {
  offsetX: number;
  offsetY: number;
  drawW: number;
  drawH: number;
  scaleX: number;
  scaleY: number;
  width: number;
  height: number;
  sx: number;
  sy: number;
}

interface PendingStroke {
  id: number;
  plane: SlicePlane;
  sliceIndex: number;
  action: 'paint' | 'erase';
  radiusMm: number;
  points: [number, number][];
  readyAtToken: number | null;
}

const DEFAULT_PLANE_TRANSFORMS: Record<SlicePlane, PlaneViewportTransform> = {
  axial: { zoom: 1, panX: 0, panY: 0 },
  sagittal: { zoom: 1, panX: 0, panY: 0 },
  coronal: { zoom: 1, panX: 0, panY: 0 },
};

const MIN_ZOOM = 1.0;
const MAX_ZOOM = 6.0;
const ZOOM_STEP = 1.25;
const MIN_STROKE_STEP_PX = 0.4;

const PLANES: { id: SlicePlane; label: string; short: string }[] = [
  { id: 'axial', label: 'Axial', short: 'AX' },
  { id: 'sagittal', label: 'Sagittal', short: 'SAG' },
  { id: 'coronal', label: 'Coronal', short: 'COR' },
];

const PLANE_ORIENTATION_LABELS: Record<
  SlicePlane,
  { top: string; bottom: string; left: string; right: string }
> = {
  axial: { top: 'A', bottom: 'P', left: 'R', right: 'L' },
  sagittal: { top: 'S', bottom: 'I', left: 'A', right: 'P' },
  coronal: { top: 'S', bottom: 'I', left: 'R', right: 'L' },
};

const WL_PRESETS: { label: string; width: number; level: number }[] = [
  { label: 'Soft Tissue', width: 400, level: 40 },
  { label: 'Bone', width: 1800, level: 400 },
  { label: 'Bolus/Air', width: 1200, level: -300 },
];

function resolveContourColor(role: string, fallbackColor?: string): string {
  switch (role) {
    case 'body':
      return '#D8C3B0';
    case 'target':
      return '#DC2626';
    case 'oar':
      return '#D97706';
    case 'bolus':
      return '#0284C7';
    default:
      return fallbackColor || '#38BDF8';
  }
}

function decodeBase64Int16(base64: string): Int16Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  const view = new DataView(bytes.buffer);
  const count = Math.floor(bytes.byteLength / 2);
  const out = new Int16Array(count);
  for (let i = 0; i < count; i++) {
    out[i] = view.getInt16(i * 2, true);
  }
  return out;
}

function isTextInputElement(el: Element | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  if (el.isContentEditable) return true;
  const tag = el.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') {
    const type = (el as HTMLInputElement).type.toLowerCase();
    return !['range', 'checkbox', 'radio', 'button', 'submit', 'reset'].includes(type);
  }
  return false;
}

function roundUv(val: number): number {
  return Math.round(val * 100) / 100;
}

function formatRadiusLabel(radiusMm: number): string {
  return Math.abs(radiusMm - Math.round(radiusMm)) < 1e-3
    ? String(Math.round(radiusMm))
    : radiusMm.toFixed(1);
}

function drawStrokePreview(
  ctx: CanvasRenderingContext2D,
  metrics: DrawMetrics,
  points: [number, number][],
  radiusMm: number,
  action: 'paint' | 'erase'
) {
  if (points.length === 0) return;
  const rx = (radiusMm / metrics.sx) * metrics.scaleX;
  const ry = (radiusMm / metrics.sy) * metrics.scaleY;
  if (rx <= 0 || ry <= 0) return;

  const fillRgba =
    action === 'paint'
      ? 'rgba(16, 185, 129, 0.36)'
      : 'rgba(239, 68, 68, 0.36)';

  ctx.save();
  ctx.beginPath();
  ctx.rect(metrics.offsetX, metrics.offsetY, metrics.drawW, metrics.drawH);
  ctx.clip();

  if (points.length === 1) {
    const cx = metrics.offsetX + points[0][0] * metrics.scaleX;
    const cy = metrics.offsetY + points[0][1] * metrics.scaleY;
    ctx.fillStyle = fillRgba;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    ctx.fill();
  } else {
    const aspect = ry / rx;
    ctx.scale(1, aspect);
    ctx.strokeStyle = fillRgba;
    ctx.lineWidth = rx * 2;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    for (let i = 0; i < points.length; i++) {
      const px = metrics.offsetX + points[i][0] * metrics.scaleX;
      const py = (metrics.offsetY + points[i][1] * metrics.scaleY) / aspect;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.stroke();
  }

  ctx.restore();
}

export const MPRViewer2D: React.FC = () => {
  const study = usePlannerStore((s) => s.study);
  const mpr = usePlannerStore((s) => s.mpr);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const bolusBrush = usePlannerStore((s) => s.bolusBrush);
  const bolusEditing = usePlannerStore((s) => s.bolusEditing);
  const busyAction = usePlannerStore((s) => s.busyAction);
  const selectedTrackId = usePlannerStore((s) => s.selectedTrackId);
  const setMprPlane = usePlannerStore((s) => s.setMprPlane);
  const setMprIndex = usePlannerStore((s) => s.setMprIndex);
  const setMprWindowLevel = usePlannerStore((s) => s.setMprWindowLevel);
  const setBolusBrush = usePlannerStore((s) => s.setBolusBrush);
  const applyBolusBrushStroke = usePlannerStore((s) => s.applyBolusBrushStroke);
  const undoBolusEdit = usePlannerStore((s) => s.undoBolusEdit);
  const redoBolusEdit = usePlannerStore((s) => s.redoBolusEdit);

  const [sliceData, setSliceData] = useState<SliceResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [canvasSize, setCanvasSize] = useState({ width: 400, height: 400 });
  const [planeTransforms, setPlaneTransforms] = useState<
    Record<SlicePlane, PlaneViewportTransform>
  >(DEFAULT_PLANE_TRANSFORMS);
  const [isPanning, setIsPanning] = useState(false);
  const [isSpacePressed, setIsSpacePressed] = useState(false);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const overlayCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const panStartRef = useRef<{
    clientX: number;
    clientY: number;
    panX: number;
    panY: number;
  } | null>(null);
  const isPanningRef = useRef(false);
  const isSpacePressedRef = useRef(false);
  const suppressContextMenuRef = useRef(false);

  // Brush drawing refs (kept out of React state for 60 FPS live preview)
  const cursorCanvasPosRef = useRef<{ x: number; y: number } | null>(null);
  const isDrawingRef = useRef(false);
  const activeStrokeMetaRef = useRef<{
    plane: SlicePlane;
    sliceIndex: number;
    action: 'paint' | 'erase';
    radiusMm: number;
  } | null>(null);
  const strokePointsRef = useRef<[number, number][]>([]);
  const pendingStrokesRef = useRef<PendingStroke[]>([]);
  const nextStrokeIdRef = useRef(1);
  const lastLoadedRefreshTokenRef = useRef(0);

  const activeTransform = planeTransforms[mpr.plane];
  const isBrushActive = Boolean(study && bolusResult && bolusBrush.tool !== 'off');
  const isBusy = busyAction !== null;
  const canUndo = Boolean(bolusResult?.can_undo);
  const canRedo = Boolean(bolusResult?.can_redo);
  const undoDepth = bolusResult?.undo_depth ?? 0;
  const redoDepth = bolusResult?.redo_depth ?? 0;

  // Reset per-plane zoom/pan and pending brush previews when a different study loads
  useEffect(() => {
    setPlaneTransforms({
      axial: { zoom: 1, panX: 0, panY: 0 },
      sagittal: { zoom: 1, panX: 0, panY: 0 },
      coronal: { zoom: 1, panX: 0, panY: 0 },
    });
    isDrawingRef.current = false;
    activeStrokeMetaRef.current = null;
    strokePointsRef.current = [];
    pendingStrokesRef.current = [];
  }, [study?.session_id]);

  // Clear pending strokes when bolus is cleared
  useEffect(() => {
    if (!bolusResult) {
      isDrawingRef.current = false;
      activeStrokeMetaRef.current = null;
      strokePointsRef.current = [];
      pendingStrokesRef.current = [];
    }
  }, [bolusResult]);

  // Track Spacebar for panning while brush tool is active
  useEffect(() => {
    if (!isBrushActive) {
      isSpacePressedRef.current = false;
      setIsSpacePressed(false);
      return;
    }

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.code !== 'Space') return;
      if (isTextInputElement(document.activeElement)) return;
      e.preventDefault();
      if (!isSpacePressedRef.current) {
        isSpacePressedRef.current = true;
        setIsSpacePressed(true);
      }
    };

    const handleKeyUp = (e: KeyboardEvent) => {
      if (e.code !== 'Space') return;
      if (isSpacePressedRef.current) {
        isSpacePressedRef.current = false;
        setIsSpacePressed(false);
      }
    };

    const handleWindowBlur = () => {
      if (isSpacePressedRef.current) {
        isSpacePressedRef.current = false;
        setIsSpacePressed(false);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('keyup', handleKeyUp);
    window.addEventListener('blur', handleWindowBlur);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('keyup', handleKeyUp);
      window.removeEventListener('blur', handleWindowBlur);
    };
  }, [isBrushActive]);

  const updateCurrentTransform = useCallback(
    (updater: (prev: PlaneViewportTransform) => PlaneViewportTransform) => {
      const plane = mpr.plane;
      setPlaneTransforms((prev) => ({
        ...prev,
        [plane]: updater(prev[plane]),
      }));
    },
    [mpr.plane]
  );

  const clampPan = useCallback(
    (panX: number, panY: number, zoom: number) => {
      if (zoom <= 1.001) return { panX: 0, panY: 0 };
      const maxPanX = canvasSize.width * (zoom - 1) * 0.65;
      const maxPanY = canvasSize.height * (zoom - 1) * 0.65;
      return {
        panX: Math.max(-maxPanX, Math.min(maxPanX, panX)),
        panY: Math.max(-maxPanY, Math.min(maxPanY, panY)),
      };
    },
    [canvasSize.width, canvasSize.height]
  );

  const applyZoom = useCallback(
    (nextZoomRaw: number) => {
      const nextZoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(nextZoomRaw.toFixed(2))));
      updateCurrentTransform((prev) => {
        if (nextZoom <= 1.001) {
          return { zoom: 1, panX: 0, panY: 0 };
        }
        const ratio = nextZoom / Math.max(prev.zoom, 1e-3);
        const clamped = clampPan(prev.panX * ratio, prev.panY * ratio, nextZoom);
        return { zoom: nextZoom, ...clamped };
      });
    },
    [updateCurrentTransform, clampPan]
  );

  const handleZoomIn = () => applyZoom(activeTransform.zoom * ZOOM_STEP);
  const handleZoomOut = () => applyZoom(activeTransform.zoom / ZOOM_STEP);
  const handleZoomReset = () =>
    updateCurrentTransform(() => ({ zoom: 1, panX: 0, panY: 0 }));

  const maxIndex = useMemo(() => {
    if (sliceData && sliceData.plane === mpr.plane) return sliceData.max_index;
    if (!study) return 0;
    const [nz, ny, nx] = study.dimensions;
    if (mpr.plane === 'axial') return Math.max(0, nz - 1);
    if (mpr.plane === 'coronal') return Math.max(0, ny - 1);
    return Math.max(0, nx - 1);
  }, [study, sliceData, mpr.plane]);

  // Observe container resize so canvases stay sharp at devicePixelRatio
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const observer = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.max(100, Math.floor(entry.contentRect.width));
        const h = Math.max(100, Math.floor(entry.contentRect.height));
        setCanvasSize({ width: w, height: h });
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Fetch slice whenever study, plane, index, or refreshToken changes
  useEffect(() => {
    if (!study) {
      setSliceData(null);
      setFetchError(null);
      return;
    }

    const controller = new AbortController();
    const fetchToken = mpr.refreshToken;
    setLoading(true);
    setFetchError(null);

    api
      .getSlice(study.session_id, mpr.plane, mpr.index, controller.signal)
      .then((res) => {
        lastLoadedRefreshTokenRef.current = Math.max(
          lastLoadedRefreshTokenRef.current,
          fetchToken
        );
        pendingStrokesRef.current = pendingStrokesRef.current.filter(
          (entry) => entry.readyAtToken === null || entry.readyAtToken > fetchToken
        );
        setSliceData(res);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        setFetchError(err instanceof Error ? err.message : 'Failed to load CT slice');
        setLoading(false);
      });

    return () => controller.abort();
  }, [study, mpr.plane, mpr.index, mpr.refreshToken]);

  // Decode HU buffer only when sliceData changes
  const huData = useMemo(() => {
    if (!sliceData?.hu_base64_int16) return null;
    try {
      return decodeBase64Int16(sliceData.hu_base64_int16);
    } catch {
      return null;
    }
  }, [sliceData]);

  // Pre-build native-resolution grayscale CT offscreen canvas
  const ctOffscreenCanvas = useMemo(() => {
    if (!sliceData || !huData || sliceData.width <= 0 || sliceData.height <= 0) {
      return null;
    }
    const { width, height } = sliceData;
    const offscreen = document.createElement('canvas');
    offscreen.width = width;
    offscreen.height = height;
    const offCtx = offscreen.getContext('2d');
    if (!offCtx) return null;

    const img = offCtx.createImageData(width, height);
    const data = img.data;
    const low = mpr.windowLevel - mpr.windowWidth / 2;
    const invRange = mpr.windowWidth > 1e-3 ? 255 / mpr.windowWidth : 1;

    const total = Math.min(width * height, huData.length);
    for (let i = 0; i < total; i++) {
      let val = (huData[i] - low) * invRange;
      if (val < 0) val = 0;
      else if (val > 255) val = 255;
      const g = val | 0;
      const p = i * 4;
      data[p] = g;
      data[p + 1] = g;
      data[p + 2] = g;
      data[p + 3] = 255;
    }
    offCtx.putImageData(img, 0, 0);
    return offscreen;
  }, [sliceData, huData, mpr.windowWidth, mpr.windowLevel]);

  // Exact shared metrics for rendering AND screen <-> slice (u, v) mapping
  const drawMetrics = useMemo<DrawMetrics | null>(() => {
    if (!sliceData || sliceData.width <= 0 || sliceData.height <= 0) return null;
    const { width, height, pixel_spacing_mm } = sliceData;
    const sx = pixel_spacing_mm[0] > 0 ? pixel_spacing_mm[0] : 1;
    const sy = pixel_spacing_mm[1] > 0 ? pixel_spacing_mm[1] : 1;

    const pad = 22;
    const availW = Math.max(20, canvasSize.width - pad * 2);
    const availH = Math.max(20, canvasSize.height - pad * 2);
    const physW = width * sx;
    const physH = height * sy;
    const fitScale = Math.min(availW / physW, availH / physH) * activeTransform.zoom;
    const drawW = physW * fitScale;
    const drawH = physH * fitScale;
    const offsetX = (canvasSize.width - drawW) / 2 + activeTransform.panX;
    const offsetY = (canvasSize.height - drawH) / 2 + activeTransform.panY;
    const scaleX = drawW / width;
    const scaleY = drawH / height;

    return {
      offsetX,
      offsetY,
      drawW,
      drawH,
      scaleX,
      scaleY,
      width,
      height,
      sx,
      sy,
    };
  }, [
    sliceData,
    canvasSize.width,
    canvasSize.height,
    activeTransform.zoom,
    activeTransform.panX,
    activeTransform.panY,
  ]);

  // Draw CT grayscale + RTSTRUCT contours + catheter track intersections
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.floor(canvasSize.width * dpr);
    canvas.height = Math.floor(canvasSize.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Authentic diagnostic radiology pure black canvas
    ctx.fillStyle = '#000000';
    ctx.fillRect(0, 0, canvasSize.width, canvasSize.height);

    if (!sliceData || !ctOffscreenCanvas || !drawMetrics) return;

    const { offsetX, offsetY, drawW, drawH, scaleX, scaleY } = drawMetrics;

    // Draw CT slice
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(ctOffscreenCanvas, offsetX, offsetY, drawW, drawH);

    // Subtle hairline border around CT FOV
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.22)';
    ctx.lineWidth = 1;
    ctx.strokeRect(offsetX, offsetY, drawW, drawH);

    // Draw RTSTRUCT contours
    Object.entries(sliceData.contours).forEach(([, contour]) => {
      if (!contour.polygons || contour.polygons.length === 0) return;
      ctx.save();
      ctx.strokeStyle = resolveContourColor(contour.role, contour.color);
      ctx.lineWidth = contour.role === 'target' || contour.role === 'bolus' ? 1.8 : 1.3;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';

      if (contour.role === 'bolus') {
        ctx.fillStyle = 'rgba(2, 132, 199, 0.16)';
      } else if (contour.role === 'target') {
        ctx.fillStyle = 'rgba(220, 38, 38, 0.16)';
      }

      for (const poly of contour.polygons) {
        if (!poly || poly.length < 2) continue;
        ctx.beginPath();
        for (let i = 0; i < poly.length; i++) {
          const px = offsetX + poly[i][0] * scaleX;
          const py = offsetY + poly[i][1] * scaleY;
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.closePath();
        if (contour.role === 'bolus' || contour.role === 'target') {
          ctx.fill();
        }
        ctx.stroke();
      }
      ctx.restore();
    });

    // Draw Catheter Track Intersections as crisp thin crosshairs + haloed #channel text
    for (const hit of sliceData.track_intersections) {
      const cx = offsetX + hit.u * scaleX;
      const cy = offsetY + hit.v * scaleY;
      const isSelected = selectedTrackId === hit.track_id;
      const color = hit.bend_warning ? '#EF4444' : isSelected ? '#FACC15' : '#38BDF8';

      ctx.save();
      // Subtle dark backdrop stroke for legibility over high-HU bone
      ctx.strokeStyle = 'rgba(0, 0, 0, 0.72)';
      ctx.lineWidth = isSelected ? 3.2 : 2.6;
      ctx.beginPath();
      ctx.arc(cx, cy, 5, 0, Math.PI * 2);
      ctx.stroke();

      // Crisp thin crosshair circle
      ctx.strokeStyle = color;
      ctx.lineWidth = isSelected ? 1.8 : 1.3;
      ctx.beginPath();
      ctx.arc(cx, cy, 5, 0, Math.PI * 2);
      ctx.stroke();

      // Fine crosshair ticks
      ctx.beginPath();
      ctx.moveTo(cx - 8.5, cy);
      ctx.lineTo(cx - 3.2, cy);
      ctx.moveTo(cx + 3.2, cy);
      ctx.lineTo(cx + 8.5, cy);
      ctx.moveTo(cx, cy - 8.5);
      ctx.lineTo(cx, cy - 3.2);
      ctx.moveTo(cx, cy + 3.2);
      ctx.lineTo(cx, cy + 8.5);
      ctx.stroke();

      // Pinpoint center dot
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(cx, cy, 1.4, 0, Math.PI * 2);
      ctx.fill();

      // Neat channel label with dark text halo (no boxy background)
      const label = `#${hit.channel_number}`;
      ctx.font = '600 10px ui-monospace, SFMono-Regular, Menlo, monospace';
      ctx.lineJoin = 'round';
      ctx.lineWidth = 3;
      ctx.strokeStyle = 'rgba(0, 0, 0, 0.88)';
      ctx.strokeText(label, cx + 7.5, cy - 6);
      ctx.fillStyle = color;
      ctx.fillText(label, cx + 7.5, cy - 6);
      ctx.restore();
    }
  }, [sliceData, ctOffscreenCanvas, drawMetrics, canvasSize, selectedTrackId]);

  // Draw 60 FPS interactive brush stroke preview + live physical-radius brush cursor
  const drawBrushOverlay = useCallback(() => {
    const overlay = overlayCanvasRef.current;
    if (!overlay) return;
    const ctx = overlay.getContext('2d');
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const targetW = Math.floor(canvasSize.width * dpr);
    const targetH = Math.floor(canvasSize.height * dpr);
    if (overlay.width !== targetW || overlay.height !== targetH) {
      overlay.width = targetW;
      overlay.height = targetH;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, canvasSize.width, canvasSize.height);

    if (!drawMetrics || !sliceData) return;

    // 1. Render any in-flight committed strokes for the currently displayed slice
    for (const pending of pendingStrokesRef.current) {
      if (pending.plane === sliceData.plane && pending.sliceIndex === sliceData.index) {
        drawStrokePreview(
          ctx,
          drawMetrics,
          pending.points,
          pending.radiusMm,
          pending.action
        );
      }
    }

    // 2. Render active stroke being dragged right now
    if (isDrawingRef.current && activeStrokeMetaRef.current && strokePointsRef.current.length > 0) {
      const meta = activeStrokeMetaRef.current;
      if (meta.plane === sliceData.plane && meta.sliceIndex === sliceData.index) {
        drawStrokePreview(
          ctx,
          drawMetrics,
          strokePointsRef.current,
          meta.radiusMm,
          meta.action
        );
      }
    }

    // 3. Render live physical-radius brush cursor ellipse
    const cursorPos = cursorCanvasPosRef.current;
    if (
      isBrushActive &&
      bolusBrush.tool !== 'off' &&
      !isPanningRef.current &&
      !isSpacePressedRef.current &&
      cursorPos
    ) {
      const rx = (bolusBrush.radiusMm / drawMetrics.sx) * drawMetrics.scaleX;
      const ry = (bolusBrush.radiusMm / drawMetrics.sy) * drawMetrics.scaleY;
      if (rx > 0 && ry > 0) {
        const color = bolusBrush.tool === 'paint' ? '#10b981' : '#ef4444';
        const tint =
          bolusBrush.tool === 'paint'
            ? 'rgba(16, 185, 129, 0.14)'
            : 'rgba(239, 68, 68, 0.14)';

        ctx.save();
        ctx.fillStyle = tint;
        ctx.beginPath();
        ctx.ellipse(cursorPos.x, cursorPos.y, rx, ry, 0, 0, Math.PI * 2);
        ctx.fill();

        // Dark halo for visibility over bright bone and dark air
        ctx.strokeStyle = 'rgba(0, 0, 0, 0.72)';
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.ellipse(cursorPos.x, cursorPos.y, rx, ry, 0, 0, Math.PI * 2);
        ctx.stroke();

        // Crisp brush radius ring
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.ellipse(cursorPos.x, cursorPos.y, rx, ry, 0, 0, Math.PI * 2);
        ctx.stroke();

        // Center pinpoint dot
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(cursorPos.x, cursorPos.y, 1.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }
  }, [
    canvasSize.width,
    canvasSize.height,
    drawMetrics,
    sliceData,
    isBrushActive,
    bolusBrush.tool,
    bolusBrush.radiusMm,
  ]);

  // Redraw overlay whenever metrics, slice, brush settings, or pan/space state changes
  useEffect(() => {
    drawBrushOverlay();
  }, [drawBrushOverlay, isPanning, isSpacePressed]);

  const getCanvasPoint = (e: React.MouseEvent<HTMLDivElement>): { x: number; y: number } | null => {
    const el = canvasRef.current ?? containerRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    return {
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
    };
  };

  const canvasToSliceUv = (
    canvasPos: { x: number; y: number },
    metrics: DrawMetrics
  ): [number, number] => {
    const u = (canvasPos.x - metrics.offsetX) / metrics.scaleX;
    const v = (canvasPos.y - metrics.offsetY) / metrics.scaleY;
    return [u, v];
  };

  const finishBrushStroke = useCallback(() => {
    if (!isDrawingRef.current) return;
    isDrawingRef.current = false;

    const meta = activeStrokeMetaRef.current;
    const points = strokePointsRef.current;
    activeStrokeMetaRef.current = null;
    strokePointsRef.current = [];

    if (!meta || points.length === 0) {
      drawBrushOverlay();
      return;
    }

    const strokeId = nextStrokeIdRef.current++;
    const pendingEntry: PendingStroke = {
      id: strokeId,
      plane: meta.plane,
      sliceIndex: meta.sliceIndex,
      action: meta.action,
      radiusMm: meta.radiusMm,
      points,
      readyAtToken: null,
    };
    pendingStrokesRef.current = [...pendingStrokesRef.current, pendingEntry];
    drawBrushOverlay();

    const tokenBefore = usePlannerStore.getState().mpr.refreshToken;
    void applyBolusBrushStroke(meta.plane, meta.sliceIndex, points).then(() => {
      const tokenAfter = usePlannerStore.getState().mpr.refreshToken;
      if (tokenAfter > tokenBefore) {
        if (lastLoadedRefreshTokenRef.current >= tokenAfter) {
          pendingStrokesRef.current = pendingStrokesRef.current.filter(
            (entry) => entry.id !== strokeId
          );
        } else {
          pendingStrokesRef.current = pendingStrokesRef.current.map((entry) =>
            entry.id === strokeId ? { ...entry, readyAtToken: tokenAfter } : entry
          );
        }
      } else {
        // Error or no-op: remove preview immediately
        pendingStrokesRef.current = pendingStrokesRef.current.filter(
          (entry) => entry.id !== strokeId
        );
      }
      drawBrushOverlay();
    });
  }, [applyBolusBrushStroke, drawBrushOverlay]);

  // Non-passive wheel listener so Ctrl+Wheel zooms smoothly without browser page zoom
  const wheelHandlerRef = useRef<(e: WheelEvent) => void>(() => {});
  wheelHandlerRef.current = (e: WheelEvent) => {
    if (!study) return;
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) {
      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      applyZoom(activeTransform.zoom * factor);
      return;
    }
    if (isDrawingRef.current) {
      finishBrushStroke();
    }
    const delta = e.deltaY > 0 ? 1 : -1;
    const next = Math.min(maxIndex, Math.max(0, mpr.index + delta));
    if (next !== mpr.index) {
      setMprIndex(next);
    }
  };

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => wheelHandlerRef.current(e);
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  const startPanning = (e: React.MouseEvent<HTMLDivElement>) => {
    if (activeTransform.zoom <= 1.001) return;
    isPanningRef.current = true;
    setIsPanning(true);
    panStartRef.current = {
      clientX: e.clientX,
      clientY: e.clientY,
      panX: activeTransform.panX,
      panY: activeTransform.panY,
    };
  };

  const stopPanning = () => {
    if (isPanningRef.current) {
      isPanningRef.current = false;
      setIsPanning(false);
    }
    panStartRef.current = null;
  };

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!study) return;

    // Middle-click or Right-click drag: always pan (and suppress browser auto-scroll / menu)
    if (e.button === 1 || e.button === 2) {
      if (e.button === 1) e.preventDefault();
      if (e.button === 2) suppressContextMenuRef.current = true;
      startPanning(e);
      drawBrushOverlay();
      return;
    }

    if (e.button !== 0) return;

    // Brush mode active & Space NOT held -> begin paint/erase stroke
    if (
      isBrushActive &&
      bolusBrush.tool !== 'off' &&
      !isSpacePressedRef.current &&
      !isBusy &&
      drawMetrics &&
      sliceData
    ) {
      const pos = getCanvasPoint(e);
      if (!pos) return;
      cursorCanvasPosRef.current = pos;

      const [u, v] = canvasToSliceUv(pos, drawMetrics);
      const padU = bolusBrush.radiusMm / drawMetrics.sx;
      const padV = bolusBrush.radiusMm / drawMetrics.sy;
      if (
        u < -padU ||
        u > drawMetrics.width + padU ||
        v < -padV ||
        v > drawMetrics.height + padV
      ) {
        return;
      }

      e.preventDefault();
      isDrawingRef.current = true;
      activeStrokeMetaRef.current = {
        plane: sliceData.plane,
        sliceIndex: sliceData.index,
        action: bolusBrush.tool,
        radiusMm: bolusBrush.radiusMm,
      };
      strokePointsRef.current = [[roundUv(u), roundUv(v)]];
      drawBrushOverlay();
      return;
    }

    // Otherwise (brush off OR Space + Left-drag): pan when zoomed
    startPanning(e);
    drawBrushOverlay();
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const pos = getCanvasPoint(e);
    if (pos) {
      cursorCanvasPosRef.current = pos;
    }

    if (isPanningRef.current && panStartRef.current) {
      const dx = e.clientX - panStartRef.current.clientX;
      const dy = e.clientY - panStartRef.current.clientY;
      const clamped = clampPan(
        panStartRef.current.panX + dx,
        panStartRef.current.panY + dy,
        activeTransform.zoom
      );
      updateCurrentTransform((prev) => ({ ...prev, ...clamped }));
      return;
    }

    if (isDrawingRef.current && pos && drawMetrics) {
      const [u, v] = canvasToSliceUv(pos, drawMetrics);
      const pts = strokePointsRef.current;
      const last = pts[pts.length - 1];
      if (!last || Math.hypot(u - last[0], v - last[1]) >= MIN_STROKE_STEP_PX) {
        pts.push([roundUv(u), roundUv(v)]);
      }
      drawBrushOverlay();
      return;
    }

    if (isBrushActive) {
      drawBrushOverlay();
    }
  };

  const handleMouseUp = () => {
    if (isDrawingRef.current) {
      finishBrushStroke();
    }
    stopPanning();
    drawBrushOverlay();
  };

  const handleMouseLeave = () => {
    if (isDrawingRef.current) {
      finishBrushStroke();
    }
    stopPanning();
    cursorCanvasPosRef.current = null;
    drawBrushOverlay();
  };

  const handleContextMenu = (e: React.MouseEvent<HTMLDivElement>) => {
    if (isBrushActive || suppressContextMenuRef.current) {
      e.preventDefault();
      suppressContextMenuRef.current = false;
    }
  };

  const contourList = sliceData ? Object.entries(sliceData.contours) : [];
  const hitCount = sliceData?.track_intersections.length ?? 0;
  const edgeLabels = PLANE_ORIENTATION_LABELS[sliceData?.plane ?? mpr.plane];

  const viewportCursorClass = isPanning
    ? 'cursor-grabbing'
    : isBrushActive
      ? isSpacePressed
        ? 'cursor-grab'
        : 'cursor-crosshair'
      : activeTransform.zoom > 1.001
        ? 'cursor-grab'
        : '';

  return (
    <div className="flex flex-col h-full w-full bg-white border-l border-slate-200 select-none overflow-hidden">
      {/* Top MPR Toolbar (Light Clinical Chrome) */}
      <div className="shrink-0 bg-white border-b border-slate-200">
        <div className="px-3 py-2 flex flex-wrap items-center justify-between gap-2">
          {/* Plane Switcher Segmented Tabs */}
          <div className="flex items-center bg-slate-100 p-0.5 rounded-md border border-slate-200">
            {PLANES.map((p) => {
              const active = mpr.plane === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  disabled={!study}
                  onClick={() => setMprPlane(p.id)}
                  className={`px-2.5 py-1 rounded text-[11px] font-medium transition-all ${
                    active
                      ? 'bg-white text-slate-900 shadow-sm font-semibold'
                      : 'text-slate-600 hover:text-slate-900'
                  } disabled:opacity-40`}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          {/* Zoom Controls + Window/Level Presets */}
          <div className="flex flex-wrap items-center gap-2">
            {/* 2D MPR Zoom Button Group */}
            <div className="flex items-center rounded-md border border-slate-200 bg-slate-50 overflow-hidden divide-x divide-slate-200">
              <button
                type="button"
                disabled={!study || activeTransform.zoom <= MIN_ZOOM}
                onClick={handleZoomOut}
                title="Zoom Out (Ctrl + Scroll)"
                className="p-1 text-slate-600 hover:bg-white hover:text-slate-900 transition-colors disabled:opacity-35"
              >
                <ZoomOut className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                disabled={
                  !study ||
                  (activeTransform.zoom === 1 &&
                    activeTransform.panX === 0 &&
                    activeTransform.panY === 0)
                }
                onClick={handleZoomReset}
                title="Reset Zoom & Pan (Double-click image)"
                className="px-1.5 py-0.5 text-[10px] font-mono font-semibold tabular-nums text-slate-700 hover:bg-white hover:text-blue-700 transition-colors disabled:opacity-50 min-w-[40px] text-center"
              >
                {Math.round(activeTransform.zoom * 100)}%
              </button>
              <button
                type="button"
                disabled={!study || activeTransform.zoom >= MAX_ZOOM}
                onClick={handleZoomIn}
                title="Zoom In (Ctrl + Scroll)"
                className="p-1 text-slate-600 hover:bg-white hover:text-slate-900 transition-colors disabled:opacity-35"
              >
                <ZoomIn className="w-3.5 h-3.5" />
              </button>
            </div>

            {/* Window/Level Presets */}
            <div className="flex items-center gap-1">
              <SlidersHorizontal className="w-3 h-3 text-slate-400 mr-0.5 hidden sm:inline" />
              {WL_PRESETS.map((preset) => {
                const active =
                  mpr.windowWidth === preset.width && mpr.windowLevel === preset.level;
                return (
                  <button
                    key={preset.label}
                    type="button"
                    disabled={!study}
                    onClick={() => setMprWindowLevel(preset.width, preset.level)}
                    title={`W ${preset.width} / L ${preset.level}`}
                    className={`px-2 py-1 rounded text-[10px] font-medium border transition-colors ${
                      active
                        ? 'bg-blue-50 border-blue-200 text-blue-700 font-semibold'
                        : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50 hover:text-slate-900 hover:border-slate-300'
                    } disabled:opacity-40`}
                  >
                    {preset.label}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Compact Active-Brush Pill Bar */}
        {isBrushActive && (
          <div
            className={`px-3 py-1.5 border-t flex flex-wrap items-center justify-between gap-2 ${
              bolusBrush.tool === 'paint'
                ? 'bg-emerald-50/80 border-emerald-200/80'
                : 'bg-red-50/80 border-red-200/80'
            }`}
          >
            <div className="flex items-center gap-2 min-w-0">
              <span
                className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                  bolusBrush.tool === 'paint'
                    ? 'bg-emerald-600 text-white border-emerald-700'
                    : 'bg-red-600 text-white border-red-700'
                }`}
              >
                {bolusBrush.tool === 'paint' ? (
                  <Paintbrush className="w-3 h-3" />
                ) : (
                  <Eraser className="w-3 h-3" />
                )}
                <span>
                  {bolusBrush.tool === 'paint' ? 'Paint' : 'Erase'} ·{' '}
                  {formatRadiusLabel(bolusBrush.radiusMm)} mm ·{' '}
                  {bolusBrush.brushMode.toUpperCase()}
                </span>
              </span>

              {bolusEditing && (
                <span className="inline-flex items-center gap-1 text-[10px] font-medium text-slate-600">
                  <Loader2 className="w-3 h-3 animate-spin text-blue-700" />
                  <span>Sync</span>
                </span>
              )}
            </div>

            <div className="flex items-center gap-1">
              <button
                type="button"
                disabled={isBusy || bolusEditing || !canUndo}
                onClick={() => void undoBolusEdit()}
                title="Undo (Ctrl+Z)"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-white hover:bg-slate-50 border border-slate-300 text-[11px] font-medium text-slate-700 transition-colors disabled:opacity-40"
              >
                <Undo2 className="w-3 h-3" />
                <span>Undo</span>
                {undoDepth > 0 && (
                  <span className="font-mono text-[10px] text-slate-500">({undoDepth})</span>
                )}
              </button>
              <button
                type="button"
                disabled={isBusy || bolusEditing || !canRedo}
                onClick={() => void redoBolusEdit()}
                title="Redo (Ctrl+Y)"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-white hover:bg-slate-50 border border-slate-300 text-[11px] font-medium text-slate-700 transition-colors disabled:opacity-40"
              >
                <Redo2 className="w-3 h-3" />
                <span>Redo</span>
                {redoDepth > 0 && (
                  <span className="font-mono text-[10px] text-slate-500">({redoDepth})</span>
                )}
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() => setBolusBrush({ tool: 'off' })}
                title="Finish brushing and return to pan/inspect mode"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-900 text-white text-[11px] font-medium transition-colors disabled:opacity-40"
              >
                <Check className="w-3 h-3" />
                <span>Done</span>
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Main Pure-Black Diagnostic CT Viewport Well */}
      <div
        ref={containerRef}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseLeave}
        onContextMenu={handleContextMenu}
        onDoubleClick={() => {
          if (study && !isBrushActive && activeTransform.zoom > 1) handleZoomReset();
        }}
        className={`relative flex-1 min-h-0 w-full bg-black overflow-hidden ${viewportCursorClass}`}
      >
        <canvas ref={canvasRef} className="block w-full h-full" />
        <canvas
          ref={overlayCanvasRef}
          className="absolute inset-0 block w-full h-full pointer-events-none"
        />

        {/* Empty State */}
        {!study && (
          <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
            <div className="text-center px-4">
              <Grid2x2 className="w-7 h-7 text-slate-500 mx-auto mb-1.5" />
              <p className="text-xs font-medium text-slate-400">
                2D Multiplanar CT + Contour Viewer
              </p>
            </div>
          </div>
        )}

        {/* Top-Left DICOM Corner Annotation */}
        {study && sliceData && (
          <div className="absolute top-2 left-2.5 pointer-events-none font-mono text-[11px] leading-tight text-slate-200/90 [text-shadow:0_1px_2px_rgba(0,0,0,0.95)]">
            <span className="font-semibold tracking-wide uppercase">{sliceData.plane}</span>
            <span className="mx-1.5 text-slate-400">·</span>
            <span>
              Slice {sliceData.index + 1} / {sliceData.max_index + 1}
            </span>
            <span className="mx-1.5 text-slate-400">·</span>
            <span>{sliceData.slice_pos_mm.toFixed(1)} mm</span>
          </div>
        )}

        {/* Top-Right DICOM Window/Level, Zoom & Sync Annotation */}
        {study && (
          <div className="absolute top-2 right-2.5 pointer-events-none flex flex-col items-end gap-0.5 font-mono text-[11px] leading-tight text-slate-200/90 [text-shadow:0_1px_2px_rgba(0,0,0,0.95)]">
            <div>
              W {mpr.windowWidth} / L {mpr.windowLevel}
            </div>
            {activeTransform.zoom > 1.001 && (
              <div className="text-[10px] text-sky-300">
                Zoom {activeTransform.zoom.toFixed(2)}×
              </div>
            )}
            {(loading || bolusEditing) && (
              <div className="flex items-center gap-1 text-[10px] text-sky-400">
                <Loader2 className="w-3 h-3 animate-spin" />
                <span>Sync</span>
              </div>
            )}
          </div>
        )}

        {/* Anatomical Orientation Edge Labels (A / P / L / R / S / I) */}
        {study && sliceData && (
          <>
            <span className="absolute top-7 left-1/2 -translate-x-1/2 pointer-events-none font-mono text-[10px] font-semibold text-slate-400/85 [text-shadow:0_1px_2px_rgba(0,0,0,0.95)]">
              {edgeLabels.top}
            </span>
            <span className="absolute bottom-1.5 left-1/2 -translate-x-1/2 pointer-events-none font-mono text-[10px] font-semibold text-slate-400/85 [text-shadow:0_1px_2px_rgba(0,0,0,0.95)]">
              {edgeLabels.bottom}
            </span>
            <span className="absolute left-2 top-1/2 -translate-y-1/2 pointer-events-none font-mono text-[10px] font-semibold text-slate-400/85 [text-shadow:0_1px_2px_rgba(0,0,0,0.95)]">
              {edgeLabels.left}
            </span>
            <span className="absolute right-2 top-1/2 -translate-y-1/2 pointer-events-none font-mono text-[10px] font-semibold text-slate-400/85 [text-shadow:0_1px_2px_rgba(0,0,0,0.95)]">
              {edgeLabels.right}
            </span>
          </>
        )}

        {/* Fetch Error Overlay */}
        {fetchError && (
          <div className="absolute inset-x-4 bottom-4 rounded-md bg-red-950/90 border border-red-500/60 px-3 py-2 text-xs text-red-100 shadow-lg">
            {fetchError}
          </div>
        )}
      </div>

      {/* Bottom Legend & Slice Scrubber Bar (Light Clinical Chrome) */}
      <div className="shrink-0 bg-white border-t border-slate-200 text-slate-700">
        {study && (contourList.length > 0 || hitCount > 0) && (
          <div className="px-3 pt-2 pb-1 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 min-w-0">
              {contourList.map(([name, info]) => (
                <span
                  key={name}
                  className="inline-flex items-center gap-1.5 text-[11px] font-medium text-slate-700"
                >
                  <span
                    className="w-2.5 h-2.5 rounded-sm shrink-0 ring-1 ring-black/15"
                    style={{ backgroundColor: resolveContourColor(info.role, info.color) }}
                  />
                  <span className="truncate max-w-[140px]">{name}</span>
                </span>
              ))}
            </div>

            {hitCount > 0 && (
              <span className="inline-flex items-center px-2 py-0.5 rounded-full bg-blue-50 text-blue-800 border border-blue-200 text-[10px] font-mono font-medium shrink-0">
                {hitCount} catheter hit{hitCount > 1 ? 's' : ''}
              </span>
            )}
          </div>
        )}

        <div className="px-3 py-2 flex items-center gap-3">
          <span className="text-[11px] font-mono font-medium text-slate-500 shrink-0">Slice</span>
          <input
            type="range"
            min={0}
            max={Math.max(0, maxIndex)}
            step={1}
            disabled={!study || maxIndex <= 0}
            value={Math.min(maxIndex, mpr.index)}
            onChange={(e) => setMprIndex(parseInt(e.target.value, 10))}
            className="clinical-slider flex-1 disabled:opacity-35"
          />
          <span className="text-[11px] font-mono font-semibold text-slate-700 w-16 text-right shrink-0">
            {study ? `${Math.min(maxIndex, mpr.index) + 1}/${maxIndex + 1}` : '—'}
          </span>
        </div>
      </div>
    </div>
  );
};
