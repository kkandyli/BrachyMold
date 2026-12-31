import React from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Droplets,
  GitBranch,
  Layers,
  ShieldCheck,
} from 'lucide-react';
import { usePlannerStore } from '../store/usePlannerStore';

export const StatusBar: React.FC = () => {
  const study = usePlannerStore((s) => s.study);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const tubingResult = usePlannerStore((s) => s.tubingResult);
  const tubingParams = usePlannerStore((s) => s.tubingParams);
  const moldResult = usePlannerStore((s) => s.moldResult);

  const volumeMl = moldResult?.bolus_cavity_volume_ml ?? bolusResult?.volume_ml ?? null;
  const channelCount = tubingResult?.summary.channel_count ?? null;
  const minBendRadius = tubingResult?.summary.min_bend_radius_mm ?? null;
  const warningCount = tubingResult?.summary.warning_count ?? 0;

  const bendWarn =
    minBendRadius !== null &&
    (warningCount > 0 || minBendRadius < tubingParams.min_bend_radius_mm);

  const manifoldStatus = moldResult
    ? moldResult.all_watertight
      ? 'watertight'
      : 'non-manifold'
    : bolusResult
      ? bolusResult.is_watertight
        ? 'bolus-ok'
        : 'non-manifold'
      : 'pending';

  return (
    <footer className="h-8 shrink-0 bg-slate-50 border-t border-slate-200 px-4 flex items-center justify-between gap-4 text-[11px] text-slate-700 select-none overflow-x-auto">
      <div className="flex items-center gap-3.5 shrink-0">
        {/* Bolus Silicone Volume */}
        <div className="flex items-center gap-1.5">
          <Droplets className="w-3.5 h-3.5 text-blue-700" />
          <span className="text-slate-500">Silicone Vol:</span>
          <span className="font-mono font-medium tabular-nums text-slate-900">
            {volumeMl !== null ? `${volumeMl.toFixed(1)} mL` : '—'}
          </span>
        </div>

        <span className="h-3.5 w-px bg-slate-300" />

        {/* Channel Count */}
        <div className="flex items-center gap-1.5">
          <GitBranch className="w-3.5 h-3.5 text-blue-700" />
          <span className="text-slate-500">Channels:</span>
          <span className="font-mono font-medium tabular-nums text-slate-900">
            {channelCount !== null ? channelCount : '—'}
          </span>
        </div>

        <span className="h-3.5 w-px bg-slate-300" />

        {/* Worst Min Bend Radius */}
        <div className="flex items-center gap-1.5">
          {bendWarn ? (
            <AlertTriangle className="w-3.5 h-3.5 text-red-600" />
          ) : (
            <CheckCircle2
              className={`w-3.5 h-3.5 ${minBendRadius !== null ? 'text-emerald-600' : 'text-slate-400'}`}
            />
          )}
          <span className="text-slate-500">Worst R_min:</span>
          {minBendRadius !== null ? (
            <span
              className={`font-mono font-medium tabular-nums px-1.5 py-0.5 rounded border ${
                bendWarn
                  ? 'bg-red-50 text-red-700 border-red-200'
                  : 'bg-emerald-50 text-emerald-800 border-emerald-200'
              }`}
            >
              {minBendRadius >= 999 ? '>999' : minBendRadius.toFixed(1)} mm
              {bendWarn && warningCount > 0 ? ` (${warningCount} warn)` : ''}
            </span>
          ) : (
            <span className="font-mono tabular-nums text-slate-400">—</span>
          )}
        </div>

        <span className="h-3.5 w-px bg-slate-300" />

        {/* Watertight Manifold Status */}
        <div className="flex items-center gap-1.5">
          <ShieldCheck
            className={`w-3.5 h-3.5 ${
              manifoldStatus === 'watertight' || manifoldStatus === 'bolus-ok'
                ? 'text-emerald-600'
                : manifoldStatus === 'non-manifold'
                  ? 'text-red-600'
                  : 'text-slate-400'
            }`}
          />
          <span className="text-slate-500">Manifold:</span>
          {manifoldStatus === 'watertight' && (
            <span className="px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-200 font-medium">
              All Watertight
            </span>
          )}
          {manifoldStatus === 'bolus-ok' && (
            <span className="px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-200 font-medium">
              Bolus Watertight
            </span>
          )}
          {manifoldStatus === 'non-manifold' && (
            <span className="px-1.5 py-0.5 rounded bg-red-50 text-red-700 border border-red-200 font-medium">
              Check Manifold
            </span>
          )}
          {manifoldStatus === 'pending' && (
            <span className="text-slate-400">Pending</span>
          )}
        </div>
      </div>

      {/* Right side CT geometry metadata */}
      <div className="hidden xl:flex items-center gap-2 text-[11px] font-mono tabular-nums text-slate-500 shrink-0">
        {study ? (
          <>
            <Layers className="w-3.5 h-3.5 text-slate-400" />
            <span>
              CT {study.dimensions[2]}×{study.dimensions[1]}×{study.dimensions[0]}
            </span>
            <span className="text-slate-300">·</span>
            <span>
              {study.spacing_mm[0].toFixed(2)}×{study.spacing_mm[1].toFixed(2)}×
              {study.spacing_mm[2].toFixed(2)} mm
            </span>
          </>
        ) : (
          <span className="font-sans text-slate-400">Ready for DICOM CT + RTSTRUCT</span>
        )}
      </div>
    </footer>
  );
};
