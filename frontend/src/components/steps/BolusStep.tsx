import React, { useEffect } from 'react';
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Droplets,
  Eraser,
  Layers,
  Loader2,
  Maximize2,
  Paintbrush,
  Redo2,
  Undo2,
  Wand2,
} from 'lucide-react';
import { usePlannerStore } from '../../store/usePlannerStore';
import { NumericSlider } from '../NumericSlider';

function isTextInputTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') {
    const type = (target as HTMLInputElement).type.toLowerCase();
    return !['range', 'checkbox', 'radio', 'button', 'submit', 'reset'].includes(type);
  }
  return false;
}

export const BolusStep: React.FC = () => {
  const activeStep = usePlannerStore((s) => s.activeStep);
  const study = usePlannerStore((s) => s.study);
  const bolusParams = usePlannerStore((s) => s.bolusParams);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const bolusBrush = usePlannerStore((s) => s.bolusBrush);
  const bolusEditing = usePlannerStore((s) => s.bolusEditing);
  const busyAction = usePlannerStore((s) => s.busyAction);
  const setBolusParams = usePlannerStore((s) => s.setBolusParams);
  const setBolusBrush = usePlannerStore((s) => s.setBolusBrush);
  const generateBolus = usePlannerStore((s) => s.generateBolus);
  const undoBolusEdit = usePlannerStore((s) => s.undoBolusEdit);
  const redoBolusEdit = usePlannerStore((s) => s.redoBolusEdit);
  const setActiveStep = usePlannerStore((s) => s.setActiveStep);

  const isBusy = busyAction !== null;
  const canUndo = Boolean(bolusResult?.can_undo);
  const canRedo = Boolean(bolusResult?.can_redo);
  const undoDepth = bolusResult?.undo_depth ?? 0;
  const redoDepth = bolusResult?.redo_depth ?? 0;

  // Keyboard shortcuts: Ctrl+Z (Undo) and Ctrl+Y / Ctrl+Shift+Z (Redo) on Step 2
  useEffect(() => {
    if (activeStep !== 2 || !bolusResult) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      if (isTextInputTarget(e.target)) return;
      if (usePlannerStore.getState().busyAction !== null) return;

      const key = e.key.toLowerCase();
      if (key === 'z' && !e.shiftKey) {
        if (usePlannerStore.getState().bolusResult?.can_undo) {
          e.preventDefault();
          void undoBolusEdit();
        }
      } else if ((key === 'y' && !e.shiftKey) || (key === 'z' && e.shiftKey)) {
        if (usePlannerStore.getState().bolusResult?.can_redo) {
          e.preventDefault();
          void redoBolusEdit();
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [activeStep, bolusResult, undoBolusEdit, redoBolusEdit]);

  if (!study) {
    return (
      <div className="rounded-md bg-slate-50 border border-slate-200 p-4 text-center space-y-2.5">
        <p className="text-xs text-slate-600">Load a DICOM study or demo phantom in Step 1 first.</p>
        <button
          type="button"
          onClick={() => setActiveStep(1)}
          className="px-3 py-1.5 rounded-md bg-white hover:bg-slate-100 border border-slate-300 text-xs text-blue-700 font-medium transition-colors"
        >
          Go to Step 1: Data
        </button>
      </div>
    );
  }

  const effectiveBolusRoi = bolusParams.bolus_roi ?? study.roles.bolus_roi ?? '';

  return (
    <div className="divide-y divide-slate-200">
      {/* Mode Toggle */}
      <section className="pb-4 space-y-2">
        <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
          <Layers className="w-3.5 h-3.5 text-slate-500" />
          <span>Bolus Source Mode</span>
        </label>
        <div className="grid grid-cols-2 gap-0.5 bg-slate-100 p-0.5 rounded-md border border-slate-200">
          <button
            type="button"
            disabled={isBusy}
            onClick={() => setBolusParams({ mode: 'generate' })}
            className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
              bolusParams.mode === 'generate'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Generate Conformal
          </button>
          <button
            type="button"
            disabled={isBusy}
            onClick={() =>
              setBolusParams({
                mode: 'import',
                bolus_roi: bolusParams.bolus_roi ?? study.roles.bolus_roi,
              })
            }
            className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
              bolusParams.mode === 'import'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Import Eclipse Bolus
          </button>
        </div>
      </section>

      {/* Parameters + Primary Action */}
      <section className="py-4 space-y-3.5">
        {bolusParams.mode === 'generate' ? (
          <>
            <NumericSlider
              label="Bolus Thickness"
              value={bolusParams.thickness_mm}
              min={5}
              max={25}
              step={0.5}
              unit="mm"
              disabled={isBusy}
              hint="Uniform normal extrusion thickness over target skin footprint"
              onChange={(thickness_mm) => setBolusParams({ thickness_mm })}
            />
            <NumericSlider
              label="Lateral Margin"
              value={bolusParams.lateral_margin_mm}
              min={0}
              max={40}
              step={1}
              unit="mm"
              decimals={0}
              disabled={isBusy}
              hint="Surface expansion margin around projected target boundary"
              onChange={(lateral_margin_mm) => setBolusParams({ lateral_margin_mm })}
            />
            <NumericSlider
              label="OAR Exclusion Buffer"
              value={bolusParams.oar_exclusion_mm}
              min={0}
              max={15}
              step={0.5}
              unit="mm"
              disabled={isBusy}
              hint="Keep bolus footprint clear of selected OARs (e.g. eyes/lips)"
              onChange={(oar_exclusion_mm) => setBolusParams({ oar_exclusion_mm })}
            />
            <NumericSlider
              label="Surface Smoothing"
              value={bolusParams.smooth_iters}
              min={0}
              max={25}
              step={1}
              unit="iter"
              decimals={0}
              disabled={isBusy}
              onChange={(smooth_iters) => setBolusParams({ smooth_iters: Math.round(smooth_iters) })}
            />
          </>
        ) : (
          <>
            <div className="space-y-1">
              <label className="text-xs font-medium text-slate-700">
                Pre-contoured Bolus Structure (RTSTRUCT)
              </label>
              <select
                disabled={isBusy}
                value={effectiveBolusRoi}
                onChange={(e) => setBolusParams({ bolus_roi: e.target.value || null })}
                className="w-full rounded-md bg-white border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-blue-600 focus:ring-1 focus:ring-blue-600/20 focus:outline-none disabled:bg-slate-50"
              >
                <option value="">— Select Bolus ROI —</option>
                {study.rois.map((roi) => (
                  <option key={roi.name} value={roi.name}>
                    {roi.name} ({roi.roi_type})
                  </option>
                ))}
              </select>
              {!effectiveBolusRoi && (
                <p className="text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded px-2 py-1 mt-1.5">
                  Select an existing bolus contour from RTSTRUCT to import.
                </p>
              )}
            </div>
            <NumericSlider
              label="Surface Smoothing"
              value={bolusParams.smooth_iters}
              min={0}
              max={25}
              step={1}
              unit="iter"
              decimals={0}
              disabled={isBusy}
              onChange={(smooth_iters) => setBolusParams({ smooth_iters: Math.round(smooth_iters) })}
            />
          </>
        )}

        {/* Generate / Apply Action */}
        <button
          type="button"
          disabled={isBusy || (bolusParams.mode === 'import' && !effectiveBolusRoi)}
          onClick={() => void generateBolus()}
          className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-md bg-blue-700 hover:bg-blue-800 text-white font-medium text-xs shadow-sm transition-colors disabled:opacity-40"
        >
          <Wand2 className="w-3.5 h-3.5" />
          <span>
            {bolusParams.mode === 'import' ? 'Apply Imported Bolus' : 'Generate Conformal Bolus'}
          </span>
        </button>
      </section>

      {/* Bolus Metrics Readout */}
      {bolusResult && (
        <section className="pt-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Bolus Geometry QA
            </span>
            {bolusResult.is_watertight ? (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium bg-emerald-50 text-emerald-800 border border-emerald-200">
                <CheckCircle2 className="w-3 h-3 text-emerald-600" /> Watertight
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium bg-red-50 text-red-700 border border-red-200">
                <AlertCircle className="w-3 h-3 text-red-600" /> Open Mesh
              </span>
            )}
          </div>

          <div className="grid grid-cols-2 divide-x divide-slate-200 rounded-md border border-slate-200 bg-slate-50 overflow-hidden">
            <div className="p-2.5">
              <div className="flex items-center gap-1 text-[11px] text-slate-500">
                <Droplets className="w-3 h-3 text-blue-700" />
                <span>Silicone Volume</span>
              </div>
              <div className="text-base font-mono font-semibold tabular-nums text-slate-900 mt-0.5">
                {bolusResult.volume_ml.toFixed(1)}{' '}
                <span className="text-xs font-normal text-slate-500">mL</span>
              </div>
            </div>
            <div className="p-2.5">
              <div className="flex items-center gap-1 text-[11px] text-slate-500">
                <Maximize2 className="w-3 h-3 text-blue-700" />
                <span>Surface Area</span>
              </div>
              <div className="text-base font-mono font-semibold tabular-nums text-slate-900 mt-0.5">
                {bolusResult.surface_area_cm2.toFixed(1)}{' '}
                <span className="text-xs font-normal text-slate-500">cm²</span>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* 2D MPR Brush Editor */}
      {bolusResult && (
        <section className="py-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
              <Paintbrush className="w-3.5 h-3.5 text-slate-500" />
              <span>2D MPR Brush Editor</span>
            </span>
            {bolusEditing && (
              <span className="inline-flex items-center gap-1 text-[10px] font-medium text-blue-700">
                <Loader2 className="w-3 h-3 animate-spin" />
                <span>Updating…</span>
              </span>
            )}
          </div>

          {/* 3-way tool segmented control: Off | Paint (+) | Erase (−) */}
          <div className="grid grid-cols-3 gap-0.5 bg-slate-100 p-0.5 rounded-md border border-slate-200">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setBolusBrush({ tool: 'off' })}
              className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
                bolusBrush.tool === 'off'
                  ? 'bg-white text-slate-900 shadow-sm font-semibold'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Off
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setBolusBrush({ tool: 'paint' })}
              className={`flex items-center justify-center gap-1 px-2 py-1.5 rounded text-xs font-medium transition-colors ${
                bolusBrush.tool === 'paint'
                  ? 'bg-emerald-600 text-white shadow-sm font-semibold'
                  : 'text-slate-600 hover:text-emerald-700 hover:bg-emerald-50/70'
              }`}
            >
              <Paintbrush className="w-3 h-3" />
              <span>Paint (+)</span>
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setBolusBrush({ tool: 'erase' })}
              className={`flex items-center justify-center gap-1 px-2 py-1.5 rounded text-xs font-medium transition-colors ${
                bolusBrush.tool === 'erase'
                  ? 'bg-red-600 text-white shadow-sm font-semibold'
                  : 'text-slate-600 hover:text-red-700 hover:bg-red-50/70'
              }`}
            >
              <Eraser className="w-3 h-3" />
              <span>Erase (−)</span>
            </button>
          </div>

          {/* Scope toggle: 3D Sphere | 2D Slice */}
          <div className="space-y-1">
            <span className="text-xs font-medium text-slate-700">Brush Scope</span>
            <div className="grid grid-cols-2 gap-0.5 bg-slate-100 p-0.5 rounded-md border border-slate-200">
              <button
                type="button"
                disabled={isBusy}
                onClick={() => setBolusBrush({ brushMode: '3d' })}
                className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
                  bolusBrush.brushMode === '3d'
                    ? 'bg-white text-slate-900 shadow-sm font-semibold'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                3D Sphere
              </button>
              <button
                type="button"
                disabled={isBusy}
                onClick={() => setBolusBrush({ brushMode: '2d' })}
                className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
                  bolusBrush.brushMode === '2d'
                    ? 'bg-white text-slate-900 shadow-sm font-semibold'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                2D Slice
              </button>
            </div>
          </div>

          {/* Brush Radius Slider */}
          <NumericSlider
            label="Brush Radius"
            value={bolusBrush.radiusMm}
            min={1}
            max={25}
            step={0.5}
            unit="mm"
            decimals={1}
            disabled={isBusy}
            onChange={(radiusMm) => setBolusBrush({ radiusMm })}
          />

          {/* Auto-clip outside Body checkbox */}
          <label className="flex items-start gap-2 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-2 cursor-pointer select-none">
            <input
              type="checkbox"
              disabled={isBusy}
              checked={bolusBrush.clipToBody}
              onChange={(e) => setBolusBrush({ clipToBody: e.target.checked })}
              className="mt-0.5 h-3.5 w-3.5 rounded border-slate-300 text-blue-700 focus:ring-blue-600 cursor-pointer"
            />
            <span className="text-xs text-slate-700 leading-snug">
              Auto-clip outside Body surface
            </span>
          </label>

          {/* Undo / Redo Buttons */}
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={isBusy || bolusEditing || !canUndo}
              onClick={() => void undoBolusEdit()}
              title="Undo bolus edit (Ctrl+Z)"
              className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md bg-white hover:bg-slate-50 border border-slate-300 text-xs font-medium text-slate-700 transition-colors disabled:opacity-40 disabled:hover:bg-white"
            >
              <Undo2 className="w-3.5 h-3.5" />
              <span>Undo</span>
              {undoDepth > 0 && (
                <span className="text-[10px] font-mono tabular-nums text-slate-500">
                  ({undoDepth})
                </span>
              )}
            </button>
            <button
              type="button"
              disabled={isBusy || bolusEditing || !canRedo}
              onClick={() => void redoBolusEdit()}
              title="Redo bolus edit (Ctrl+Y / Ctrl+Shift+Z)"
              className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md bg-white hover:bg-slate-50 border border-slate-300 text-xs font-medium text-slate-700 transition-colors disabled:opacity-40 disabled:hover:bg-white"
            >
              <Redo2 className="w-3.5 h-3.5" />
              <span>Redo</span>
              {redoDepth > 0 && (
                <span className="text-[10px] font-mono tabular-nums text-slate-500">
                  ({redoDepth})
                </span>
              )}
            </button>
          </div>

          {/* Usage Hint */}
          <p className="text-[11px] text-slate-500 leading-snug">
            Paint or erase directly on the 2D MPR slice (Axial, Sagittal, or Coronal). Hold{' '}
            <kbd className="px-1 py-0.5 rounded bg-slate-100 border border-slate-300 font-mono text-[10px] text-slate-700">
              Space
            </kbd>{' '}
            or drag with middle/right mouse button to pan while painting.
          </p>

          <button
            type="button"
            disabled={isBusy || bolusEditing}
            onClick={() => setActiveStep(3)}
            className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-md bg-white hover:bg-slate-50 border border-slate-300 text-blue-700 font-medium text-xs transition-colors disabled:opacity-40"
          >
            <span>Continue to Catheter Tubing</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </section>
      )}
    </div>
  );
};
