import React from 'react';
import {
  AlertTriangle,
  ArrowLeftRight,
  ArrowRight,
  CheckCircle2,
  GitBranch,
  Minus,
  Plus,
  Trash2,
} from 'lucide-react';
import { usePlannerStore } from '../../store/usePlannerStore';
import { AngleDial } from '../AngleDial';
import { NumericSlider } from '../NumericSlider';

export const TubingStep: React.FC = () => {
  const study = usePlannerStore((s) => s.study);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const tubingParams = usePlannerStore((s) => s.tubingParams);
  const tubingResult = usePlannerStore((s) => s.tubingResult);
  const snapDragToDepth = usePlannerStore((s) => s.snapDragToDepth);
  const selectedTrackId = usePlannerStore((s) => s.selectedTrackId);
  const busyAction = usePlannerStore((s) => s.busyAction);

  const setTubingParams = usePlannerStore((s) => s.setTubingParams);
  const setSnapDragToDepth = usePlannerStore((s) => s.setSnapDragToDepth);
  const selectTrack = usePlannerStore((s) => s.selectTrack);
  const generateTubing = usePlannerStore((s) => s.generateTubing);
  const shiftTrack = usePlannerStore((s) => s.shiftTrack);
  const deleteTrack = usePlannerStore((s) => s.deleteTrack);
  const addTrack = usePlannerStore((s) => s.addTrack);
  const reverseTubing = usePlannerStore((s) => s.reverseTubing);
  const setActiveStep = usePlannerStore((s) => s.setActiveStep);

  const isBusy = busyAction !== null;

  if (!study || !bolusResult) {
    return (
      <div className="rounded-md bg-slate-50 border border-slate-200 p-4 text-center space-y-2.5">
        <p className="text-xs text-slate-600">
          {!study
            ? 'Load a study in Step 1 first.'
            : 'Generate or import a bolus in Step 2 before planning catheter tracks.'}
        </p>
        <button
          type="button"
          onClick={() => setActiveStep(!study ? 1 : 2)}
          className="px-3 py-1.5 rounded-md bg-white hover:bg-slate-100 border border-slate-300 text-xs text-blue-700 font-medium transition-colors"
        >
          Go to Step {!study ? '1: Data' : '2: Bolus'}
        </button>
      </div>
    );
  }

  return (
    <div className="divide-y divide-slate-200">
      {/* Geometry & Catheter Parameters */}
      <section className="pb-4 space-y-3">
        <NumericSlider
          label="Track Spacing"
          value={tubingParams.spacing_mm}
          min={3}
          max={15}
          step={0.5}
          unit="mm"
          disabled={isBusy}
          onChange={(spacing_mm) => setTubingParams({ spacing_mm })}
        />
        <NumericSlider
          label="Depth from Skin"
          value={tubingParams.depth_mm}
          min={2}
          max={15}
          step={0.5}
          unit="mm"
          disabled={isBusy}
          hint="Target standoff distance from body surface to catheter center"
          onChange={(depth_mm) => setTubingParams({ depth_mm })}
        />
        <AngleDial
          value={tubingParams.angle_deg}
          disabled={isBusy}
          onChange={(angle_deg) => setTubingParams({ angle_deg })}
        />
        <NumericSlider
          label="Lateral Shift"
          value={tubingParams.lateral_offset_mm}
          min={-20}
          max={20}
          step={0.5}
          unit="mm"
          disabled={isBusy}
          onChange={(lateral_offset_mm) => setTubingParams({ lateral_offset_mm })}
        />
        <NumericSlider
          label="Coverage Margin"
          value={tubingParams.coverage_margin_mm}
          min={0}
          max={20}
          step={1}
          unit="mm"
          decimals={0}
          disabled={isBusy}
          onChange={(coverage_margin_mm) => setTubingParams({ coverage_margin_mm })}
        />
        <div className="grid grid-cols-1 gap-3 pt-3 border-t border-slate-200">
          <NumericSlider
            label="Catheter OD"
            value={tubingParams.catheter_od_mm}
            min={1.5}
            max={4.0}
            step={0.1}
            unit="mm"
            disabled={isBusy}
            onChange={(catheter_od_mm) => setTubingParams({ catheter_od_mm })}
          />
          <NumericSlider
            label="Min Bend Radius Alert"
            value={tubingParams.min_bend_radius_mm}
            min={10}
            max={30}
            step={1}
            unit="mm"
            decimals={0}
            disabled={isBusy}
            hint="Flag channels tighter than afterloader source cable minimum"
            onChange={(min_bend_radius_mm) => setTubingParams({ min_bend_radius_mm })}
          />
        </div>
      </section>

      {/* Primary Action Buttons & Drag Option */}
      <section className="py-4 space-y-2.5">
        <div className="flex gap-2">
          <button
            type="button"
            disabled={isBusy}
            onClick={() => void generateTubing()}
            className="flex-1 flex items-center justify-center gap-1.5 px-3 py-2 rounded-md bg-blue-700 hover:bg-blue-800 text-white font-medium text-xs shadow-sm transition-colors disabled:opacity-40"
          >
            <GitBranch className="w-3.5 h-3.5" />
            <span>Generate Tracks</span>
          </button>
          <button
            type="button"
            disabled={isBusy || !tubingResult || tubingResult.tracks.length === 0}
            onClick={() => void reverseTubing()}
            title="Flip catheter entry/exit end"
            className="flex items-center justify-center gap-1.5 px-2.5 py-2 rounded-md bg-white hover:bg-slate-50 border border-slate-300 text-slate-700 text-xs font-medium transition-colors disabled:opacity-40"
          >
            <ArrowLeftRight className="w-3.5 h-3.5 text-blue-700" />
            <span>Flip</span>
          </button>
        </div>

        {/* Snap Drag to Skin Depth */}
        <label className="flex items-start gap-2 rounded-md bg-slate-50 border border-slate-200 px-2.5 py-2 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={snapDragToDepth}
            onChange={(e) => setSnapDragToDepth(e.target.checked)}
            className="mt-0.5 rounded border-slate-300 accent-blue-700 focus:ring-blue-600/30"
          />
          <span className="text-xs text-slate-600 leading-snug">
            <span className="font-medium text-slate-900 block">Snap Drag to Skin Depth</span>
            <span className="text-[11px] text-slate-500">
              Click any catheter in 3D to drag its control points while preserving standoff depth.
            </span>
          </span>
        </label>
      </section>

      {/* Interactive Channel QA Table */}
      {tubingResult && (
        <section className="pt-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Channel QA Table ({tubingResult.tracks.length})
            </span>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void addTrack()}
              className="inline-flex items-center gap-1 px-2 py-1 rounded bg-blue-50 hover:bg-blue-100 border border-blue-200 text-blue-800 text-[11px] font-medium transition-colors disabled:opacity-40"
            >
              <Plus className="w-3 h-3" />
              <span>Add Track</span>
            </button>
          </div>

          <div className="rounded-md border border-slate-200 bg-white overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-200 bg-slate-50 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    <th className="py-1.5 px-2">#</th>
                    <th className="py-1.5 px-1.5">Len</th>
                    <th className="py-1.5 px-1.5">R_min</th>
                    <th className="py-1.5 px-1.5">Skin</th>
                    <th className="py-1.5 px-2 text-right">Adjust</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 text-[11px] tabular-nums">
                  {tubingResult.tracks.map((track) => {
                    const isSelected = selectedTrackId === track.id;
                    const rText =
                      track.min_bend_radius_mm >= 999
                        ? '>999'
                        : track.min_bend_radius_mm.toFixed(1);
                    return (
                      <tr
                        key={track.id}
                        onClick={() =>
                          selectTrack(
                            isSelected ? null : track.id,
                            isSelected ? null : Math.floor(track.control_points.length / 2)
                          )
                        }
                        className={`cursor-pointer transition-colors ${
                          isSelected
                            ? 'bg-blue-50 text-slate-900'
                            : 'bg-white hover:bg-slate-50 text-slate-700'
                        }`}
                      >
                        <td className="py-1.5 px-2 font-mono font-semibold text-blue-700">
                          #{track.channel_number}
                        </td>
                        <td className="py-1.5 px-1.5 font-mono text-slate-800">
                          {track.active_length_mm.toFixed(0)}
                          <span className="text-[9px] text-slate-400 ml-0.5">mm</span>
                        </td>
                        <td className="py-1.5 px-1.5">
                          <span
                            className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded font-mono text-[10px] font-medium border ${
                              track.bend_warning
                                ? 'bg-red-50 text-red-700 border-red-200'
                                : 'bg-emerald-50 text-emerald-800 border-emerald-200'
                            }`}
                          >
                            {track.bend_warning ? (
                              <AlertTriangle className="w-2.5 h-2.5 shrink-0" />
                            ) : (
                              <CheckCircle2 className="w-2.5 h-2.5 shrink-0" />
                            )}
                            {rText}
                          </span>
                        </td>
                        <td className="py-1.5 px-1.5 font-mono text-slate-800">
                          {track.mean_skin_dist_mm.toFixed(1)}
                        </td>
                        <td
                          className="py-1.5 px-1.5 text-right"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <div className="inline-flex items-center gap-0.5">
                            <button
                              type="button"
                              disabled={isBusy}
                              title="Shift track -1.0 mm laterally"
                              onClick={() => void shiftTrack(track.id, -1.0, 0)}
                              className="p-1 rounded bg-white hover:bg-slate-100 border border-slate-300 text-slate-600 hover:text-slate-900 transition-colors disabled:opacity-40"
                            >
                              <Minus className="w-2.5 h-2.5" />
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              title="Shift track +1.0 mm laterally"
                              onClick={() => void shiftTrack(track.id, 1.0, 0)}
                              className="p-1 rounded bg-white hover:bg-slate-100 border border-slate-300 text-slate-600 hover:text-slate-900 transition-colors disabled:opacity-40"
                            >
                              <Plus className="w-2.5 h-2.5" />
                            </button>
                            <button
                              type="button"
                              disabled={isBusy}
                              title="Delete channel"
                              onClick={() => void deleteTrack(track.id)}
                              className="p-1 rounded bg-white hover:bg-red-50 border border-slate-300 hover:border-red-200 text-slate-500 hover:text-red-700 ml-0.5 transition-colors disabled:opacity-40"
                            >
                              <Trash2 className="w-2.5 h-2.5" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                  {tubingResult.tracks.length === 0 && (
                    <tr>
                      <td colSpan={5} className="py-4 text-center text-slate-500 text-xs">
                        No catheter tracks. Click &ldquo;Generate Tracks&rdquo; or &ldquo;Add Track&rdquo;.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {tubingResult.tracks.length > 0 && (
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setActiveStep(4)}
              className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-md bg-white hover:bg-slate-50 border border-slate-300 text-blue-700 font-medium text-xs transition-colors"
            >
              <span>Continue to Negative Mold &amp; Export</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          )}
        </section>
      )}
    </div>
  );
};
