import React, { useState } from 'react';
import {
  AlertTriangle,
  Archive,
  Box,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  Droplets,
  Expand,
  Hammer,
  ListChecks,
  Package,
} from 'lucide-react';
import { api } from '../../api/client';
import { usePlannerStore } from '../../store/usePlannerStore';
import type { ExportArtifact } from '../../types/api';
import { NumericSlider } from '../NumericSlider';

const EXPORTS: {
  artifact: ExportArtifact;
  label: string;
  ext: string;
  primary?: boolean;
  requiresCores?: boolean;
}[] = [
  { artifact: 'part_a.stl', label: 'Part A Base (Catheter Grooves)', ext: '.STL' },
  { artifact: 'part_b.stl', label: 'Part B Lid (Pour Spout & Vents)', ext: '.STL' },
  {
    artifact: 'tubing_cores_entry.stl',
    label: 'PLA Cores — Entry Half',
    ext: '.STL',
    requiresCores: true,
  },
  {
    artifact: 'tubing_cores_exit.stl',
    label: 'PLA Cores — Exit Half',
    ext: '.STL',
    requiresCores: true,
  },
  { artifact: 'positive_bolus.stl', label: 'Positive Bolus (Direct Print)', ext: '.STL' },
  { artifact: 'mold_assembly.3mf', label: 'Multi-Part Assembly', ext: '.3MF' },
  { artifact: 'fabrication_bundle.zip', label: 'Full Fabrication Bundle', ext: '.ZIP', primary: true },
];

const CLEARANCE_PRESETS: { label: string; value: number; title: string }[] = [
  { label: 'Snug +0.3', value: 0.3, title: 'Calibrated resin / tight FDM (+0.15 mm per side)' },
  { label: 'FDM +0.6', value: 0.6, title: 'Recommended for typical FDM printers (+0.30 mm per side)' },
  { label: 'Loose +1.0', value: 1.0, title: 'Extra forgiving for printer shrinkage / warping (+0.50 mm per side)' },
];

export const MoldStep: React.FC = () => {
  const study = usePlannerStore((s) => s.study);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const tubingParams = usePlannerStore((s) => s.tubingParams);
  const moldParams = usePlannerStore((s) => s.moldParams);
  const moldResult = usePlannerStore((s) => s.moldResult);
  const explodeDistanceMm = usePlannerStore((s) => s.explodeDistanceMm);
  const busyAction = usePlannerStore((s) => s.busyAction);

  const setMoldParams = usePlannerStore((s) => s.setMoldParams);
  const setExplodeDistanceMm = usePlannerStore((s) => s.setExplodeDistanceMm);
  const generateMold = usePlannerStore((s) => s.generateMold);
  const setActiveStep = usePlannerStore((s) => s.setActiveStep);

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [activeTab, setActiveTab] = useState<'setup' | 'export'>('setup');

  const isBusy = busyAction !== null;

  if (!study || !bolusResult) {
    return (
      <div className="rounded-md bg-slate-50 border border-slate-200 p-4 text-center space-y-2.5">
        <p className="text-xs text-slate-600">
          {!study
            ? 'Load a study in Step 1 first.'
            : 'Complete bolus design in Step 2 (and optional tubing in Step 3) before generating the casting mold.'}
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

  const catheterOdMm = tubingParams.catheter_od_mm || moldParams.catheter_od_mm || 2.0;
  const grooveDiameterMm = catheterOdMm + moldParams.guide_clearance_mm;
  const perSideClearanceMm = moldParams.guide_clearance_mm * 0.5;
  const hasCores = Boolean(moldResult?.tubing_cores_entry && moldResult?.tubing_cores_exit);
  const fileExports = EXPORTS.filter(
    (item) => !item.primary && (!item.requiresCores || hasCores)
  );
  const primaryExport = EXPORTS.find((item) => item.primary);
  const maxFullBend = Number(moldResult?.stats?.core_max_full_bend_deg ?? 0);
  const maxHalfBend = Number(moldResult?.stats?.core_max_half_bend_deg ?? 0);
  const ecoflexMixMl = moldResult ? moldResult.bolus_cavity_volume_ml * 1.15 : 0;

  return (
    <div className="space-y-4">
      {/* Sub-tab Switcher: Setup vs Export */}
      <div className="grid grid-cols-2 gap-0.5 bg-slate-100 p-0.5 rounded-md border border-slate-200">
        <button
          type="button"
          onClick={() => setActiveTab('setup')}
          className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
            activeTab === 'setup'
              ? 'bg-white text-slate-900 shadow-sm'
              : 'text-slate-600 hover:text-slate-900'
          }`}
        >
          Mold Setup
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('export')}
          className={`flex items-center justify-center gap-1.5 px-2 py-1.5 rounded text-xs font-medium transition-colors ${
            activeTab === 'export'
              ? 'bg-white text-slate-900 shadow-sm'
              : 'text-slate-600 hover:text-slate-900'
          }`}
        >
          <Package className="w-3.5 h-3.5 opacity-80" />
          <span>Export</span>
          {moldResult && (
            <span className="px-1.5 py-0 rounded-full bg-blue-100 text-blue-800 text-[10px] font-mono tabular-nums">
              {fileExports.length + (primaryExport ? 1 : 0)}
            </span>
          )}
        </button>
      </div>

      {activeTab === 'setup' ? (
        <div className="divide-y divide-slate-200">
          {/* Split Mode Selector */}
      <section className="pb-4 space-y-2">
        <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
          <Box className="w-3.5 h-3.5 text-slate-500" />
          <span>Mold Split Strategy</span>
        </label>
        <div className="grid grid-cols-2 gap-0.5 bg-slate-100 p-0.5 rounded-md border border-slate-200">
          <button
            type="button"
            disabled={isBusy}
            onClick={() => setMoldParams({ split_mode: 'clamshell' })}
            className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
              moldParams.split_mode === 'clamshell'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Catheter Clamshell
          </button>
          <button
            type="button"
            disabled={isBusy}
            onClick={() => setMoldParams({ split_mode: 'flat' })}
            className={`px-2 py-1.5 rounded text-xs font-medium transition-colors ${
              moldParams.split_mode === 'flat'
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Flat Plane
          </button>
        </div>
        <p className="text-[11px] text-slate-500 leading-snug">
          Direct 6F flexible catheter workflow: lay catheters into Part A&apos;s grooves, close
          with Part B, seal exits outside, and pour Ecoflex.
        </p>
      </section>

      {/* Core Mold Geometry Parameters */}
      <section className="py-4 space-y-3">
        <NumericSlider
          label="Wall Thickness"
          value={moldParams.wall_thickness_mm}
          min={3}
          max={12}
          step={0.5}
          unit="mm"
          disabled={isBusy}
          onChange={(wall_thickness_mm) => setMoldParams({ wall_thickness_mm })}
        />

        {/* Catheter Groove Clearance with Live Ø Readout & FDM Presets */}
        <div className="rounded-md bg-slate-50 border border-slate-200 p-2.5 space-y-2">
          <NumericSlider
            label="Catheter Groove Clearance"
            value={moldParams.guide_clearance_mm}
            min={0.0}
            max={2.0}
            step={0.05}
            unit="mm"
            decimals={2}
            disabled={isBusy}
            onChange={(guide_clearance_mm) => setMoldParams({ guide_clearance_mm })}
          />
          <div className="flex items-center justify-between gap-2 text-[11px]">
            <span className="text-slate-600">
              Printed groove:{' '}
              <span className="font-mono font-semibold text-blue-800">
                Ø {grooveDiameterMm.toFixed(2)} mm
              </span>
            </span>
            <span className="font-mono text-[10px] text-slate-500">
              {catheterOdMm.toFixed(1)} mm + {perSideClearanceMm.toFixed(2)}/side
            </span>
          </div>
          <div className="grid grid-cols-3 gap-1">
            {CLEARANCE_PRESETS.map((preset) => {
              const active = Math.abs(moldParams.guide_clearance_mm - preset.value) < 0.01;
              return (
                <button
                  key={preset.label}
                  type="button"
                  disabled={isBusy}
                  title={preset.title}
                  onClick={() => setMoldParams({ guide_clearance_mm: preset.value })}
                  className={`py-1 rounded text-[10px] font-mono font-medium border transition-colors ${
                    active
                      ? 'bg-blue-700 border-blue-700 text-white'
                      : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`}
                >
                  {preset.label}
                </button>
              );
            })}
          </div>
          <p className="text-[10px] text-slate-500 leading-snug">
            Extra diameter tolerance absorbs FDM printer shrinkage so 6F catheters seat smoothly.
          </p>
        </div>

        <NumericSlider
          label="Pour Spout Diameter"
          value={moldParams.pour_diameter_mm}
          min={6}
          max={16}
          step={0.5}
          unit="mm"
          disabled={isBusy}
          onChange={(pour_diameter_mm) => setMoldParams({ pour_diameter_mm })}
        />
        <NumericSlider
          label="Air Vent Diameter"
          value={moldParams.vent_diameter_mm}
          min={2}
          max={6}
          step={0.5}
          unit="mm"
          disabled={isBusy}
          onChange={(vent_diameter_mm) => setMoldParams({ vent_diameter_mm })}
        />

        {/* Loose Alignment Nubs Checkbox */}
        <div className="pt-1">
          <label className="flex items-center gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              disabled={isBusy}
              checked={moldParams.include_alignment_pins}
              onChange={(e) => setMoldParams({ include_alignment_pins: e.target.checked })}
              className="rounded border-slate-300 accent-blue-700 focus:ring-blue-600/30"
            />
            <span className="text-xs font-medium text-slate-800">
              Include Loose Alignment Nubs
            </span>
          </label>
        </div>

        {/* Advanced Options (Flange, Pins, Optional PLA Cores) */}
        <div className="pt-2.5 border-t border-slate-200">
          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="flex items-center gap-1 text-[11px] font-medium text-slate-600 hover:text-slate-900 transition-colors"
          >
            {showAdvanced ? (
              <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
            ) : (
              <ChevronRight className="w-3.5 h-3.5 text-slate-400" />
            )}
            <span>Advanced Mold, Nub &amp; Optional PLA Core Settings</span>
          </button>
          {showAdvanced && (
            <div className="mt-2.5 space-y-2.5">
              <NumericSlider
                label="Split Depth"
                value={moldParams.split_depth_mm}
                min={2}
                max={15}
                step={0.5}
                unit="mm"
                disabled={isBusy}
                onChange={(split_depth_mm) => setMoldParams({ split_depth_mm })}
              />
              <NumericSlider
                label="Flange Width"
                value={moldParams.flange_width_mm}
                min={4}
                max={16}
                step={1}
                unit="mm"
                decimals={0}
                disabled={isBusy}
                onChange={(flange_width_mm) => setMoldParams({ flange_width_mm })}
              />
              <NumericSlider
                label="Nub Diameter"
                value={moldParams.pin_diameter_mm}
                min={2}
                max={8}
                step={0.5}
                unit="mm"
                disabled={isBusy || !moldParams.include_alignment_pins}
                onChange={(pin_diameter_mm) => setMoldParams({ pin_diameter_mm })}
              />
              <NumericSlider
                label="Nub Clearance"
                value={moldParams.pin_clearance_mm}
                min={0.15}
                max={1.2}
                step={0.05}
                unit="mm"
                decimals={2}
                disabled={isBusy || !moldParams.include_alignment_pins}
                hint="Loose slip-fit clearance to gently hold halves in place (default 0.45 mm)"
                onChange={(pin_clearance_mm) => setMoldParams({ pin_clearance_mm })}
              />

              {/* Optional PLA Pull-Out Cores (off by default for direct 6F workflow) */}
              <div className="pt-2 border-t border-slate-100 space-y-2">
                <label className="flex items-start gap-2 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    disabled={isBusy}
                    checked={moldParams.include_tubing_cores}
                    onChange={(e) => setMoldParams({ include_tubing_cores: e.target.checked })}
                    className="mt-0.5 rounded border-slate-300 accent-blue-700 focus:ring-blue-600/30"
                  />
                  <span className="flex flex-col">
                    <span className="text-xs font-medium text-slate-700">
                      Optional: Apex-Split PLA Pull-Out Cores
                    </span>
                    <span className="text-[11px] text-slate-500 leading-snug">
                      Leave unchecked when casting real 6F flexible catheters directly in Ecoflex.
                    </span>
                  </span>
                </label>

                {moldParams.include_tubing_cores && (
                  <NumericSlider
                    label="Core Pull-Tab Length"
                    value={moldParams.core_pull_tab_length_mm}
                    min={0}
                    max={16}
                    step={1}
                    unit="mm"
                    decimals={0}
                    disabled={isBusy}
                    hint="External grip tab outside mold walls for pulling PLA halves after curing"
                    onChange={(core_pull_tab_length_mm) =>
                      setMoldParams({ core_pull_tab_length_mm })
                    }
                  />
                )}
              </div>
            </div>
          )}
        </div>

        {/* Generate Negative Mold Button */}
        <button
          type="button"
          disabled={isBusy}
          onClick={() => void generateMold()}
          className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-md bg-blue-700 hover:bg-blue-800 text-white font-medium text-xs shadow-sm transition-colors disabled:opacity-40"
        >
          <Hammer className="w-3.5 h-3.5" />
          <span>Generate Ecoflex Casting Mold</span>
        </button>
      </section>

      {/* Exploded View + QA + Casting Checklist + Exports */}
      {moldResult && (
        <section className="pt-4 space-y-3.5">
          {/* Exploded View Live Slider */}
          <div className="rounded-md bg-blue-50/70 border border-blue-200 p-2.5 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-blue-900 flex items-center gap-1.5">
                <Expand className="w-3.5 h-3.5 text-blue-700" />
                <span>Exploded View</span>
              </span>
              <span className="text-xs font-mono font-semibold tabular-nums text-blue-800">
                {explodeDistanceMm.toFixed(0)} mm
              </span>
            </div>
            <input
              type="range"
              className="clinical-slider w-full cursor-pointer"
              min={0}
              max={50}
              step={1}
              value={explodeDistanceMm}
              onChange={(e) => setExplodeDistanceMm(parseFloat(e.target.value))}
            />
          </div>

          {/* QA Status & Ecoflex Mix Volume */}
          <div className="grid grid-cols-2 divide-x divide-slate-200 rounded-md border border-slate-200 bg-slate-50 overflow-hidden">
            <div className="p-2.5">
              <div className="text-[11px] text-slate-500">Manifold QA</div>
              <div className="mt-1">
                {moldResult.all_watertight ? (
                  <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-800">
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                    Watertight
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-xs font-semibold text-red-700">
                    <AlertTriangle className="w-3.5 h-3.5 text-red-600" />
                    Check Mesh
                  </span>
                )}
              </div>
            </div>
            <div className="p-2.5">
              <div className="flex items-center gap-1 text-[11px] text-slate-500">
                <Droplets className="w-3 h-3 text-blue-700" />
                <span>Ecoflex Mix</span>
              </div>
              <div className="text-sm font-mono font-semibold tabular-nums text-slate-900 mt-0.5">
                {moldResult.bolus_cavity_volume_ml.toFixed(1)}{' '}
                <span className="text-[11px] font-normal text-slate-500">mL</span>
              </div>
              <div className="text-[10px] text-slate-500 font-mono">
                Prep ~{ecoflexMixMl.toFixed(0)} mL (+15%)
              </div>
            </div>
          </div>

          {/* Direct 6F Catheter + Ecoflex Casting Checklist */}
          {!hasCores ? (
            <div className="rounded-md border border-slate-200 bg-white p-2.5 space-y-1.5">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-700">
                <ListChecks className="w-3.5 h-3.5 text-blue-700" />
                <span>6F Catheter + Ecoflex Workflow</span>
              </div>
              <ol className="space-y-1 text-[11px] text-slate-600 list-decimal list-inside leading-snug">
                <li>Print <span className="font-medium text-slate-800">Part A</span> &amp; <span className="font-medium text-slate-800">Part B</span> (rigid PLA/PETG, light mold release inside).</li>
                <li>
                  Lay 6F flexible catheters into Part A&apos;s start &amp; end grooves{' '}
                  <span className="font-mono font-medium text-blue-800">
                    (Ø {Number(moldResult.stats?.guide_hole_diameter_mm ?? grooveDiameterMm).toFixed(2)} mm)
                  </span>.
                </li>
                <li>Seat Part B on alignment nubs, clamp lightly, and seal exits outside with tape/putty.</li>
                <li>
                  Pour ~<span className="font-mono font-medium text-slate-800">{ecoflexMixMl.toFixed(0)} mL</span> degassed Ecoflex via spout until vents flow; cure, check-cable test &amp; re-CT in Oncentra.
                </li>
              </ol>
            </div>
          ) : (
            <div className="rounded-md border border-emerald-200 bg-emerald-50/70 px-2.5 py-2 space-y-1">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-semibold text-emerald-900">
                  Apex-Split Pull-Out QA
                </span>
                <span className="font-mono font-semibold tabular-nums text-emerald-800">
                  {maxHalfBend.toFixed(0)}° max half-bend
                </span>
              </div>
              <p className="text-[11px] text-emerald-800/90 leading-snug">
                Reduced worst-case core bend from{' '}
                <span className="font-mono font-semibold">{maxFullBend.toFixed(0)}°</span> (unsplit)
                to <span className="font-mono font-semibold">{maxHalfBend.toFixed(0)}°</span> per
                PLA half. Slide Exploded View to inspect dual-end extraction.
              </p>
            </div>
          )}

          {/* Quick Button to Dedicated Export Tab */}
          <button
            type="button"
            onClick={() => setActiveTab('export')}
            className="w-full flex items-center justify-between px-3 py-2 rounded-md bg-white hover:bg-blue-50/70 border border-slate-300 hover:border-blue-300 text-xs font-medium text-blue-700 transition-colors"
          >
            <span className="flex items-center gap-2">
              <Download className="w-3.5 h-3.5" />
              <span>Open 3D Print Exports (.STL / .3MF / .ZIP)</span>
            </span>
            <ChevronRight className="w-3.5 h-3.5 opacity-70" />
          </button>
        </section>
      )}
        </div>
      ) : (
        /* Dedicated Export Tab */
        <div className="space-y-4">
          {!moldResult ? (
            <div className="rounded-md bg-slate-50 border border-slate-200 p-4 text-center space-y-2.5">
              <Package className="w-6 h-6 text-slate-400 mx-auto" />
              <p className="text-xs text-slate-600">
                Generate the Ecoflex casting mold in <span className="font-medium text-slate-800">Mold Setup</span> first to unlock 3D print downloads.
              </p>
              <button
                type="button"
                onClick={() => setActiveTab('setup')}
                className="px-3 py-1.5 rounded-md bg-white hover:bg-slate-100 border border-slate-300 text-xs text-blue-700 font-medium transition-colors"
              >
                Go to Mold Setup
              </button>
            </div>
          ) : (
            <>
              {/* Compact QA & Mix Summary */}
              <div className="grid grid-cols-2 divide-x divide-slate-200 rounded-md border border-slate-200 bg-slate-50 overflow-hidden">
                <div className="p-2.5">
                  <div className="text-[11px] text-slate-500">Manifold QA</div>
                  <div className="mt-1">
                    {moldResult.all_watertight ? (
                      <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-800">
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                        Watertight
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-xs font-semibold text-red-700">
                        <AlertTriangle className="w-3.5 h-3.5 text-red-600" />
                        Check Mesh
                      </span>
                    )}
                  </div>
                </div>
                <div className="p-2.5">
                  <div className="flex items-center gap-1 text-[11px] text-slate-500">
                    <Droplets className="w-3 h-3 text-blue-700" />
                    <span>Ecoflex Prep</span>
                  </div>
                  <div className="text-sm font-mono font-semibold tabular-nums text-slate-900 mt-0.5">
                    ~{ecoflexMixMl.toFixed(0)}{' '}
                    <span className="text-[11px] font-normal text-slate-500">mL</span>
                  </div>
                </div>
              </div>

              {/* Export Downloads */}
              <div className="space-y-2">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  <Package className="w-3.5 h-3.5 text-slate-500" />
                  <span>3D Print &amp; QA Exports</span>
                </div>

                <div className="rounded-md border border-slate-200 divide-y divide-slate-200 bg-white overflow-hidden">
                  {fileExports.map((item) => (
                    <a
                      key={item.artifact}
                      href={api.getExportUrl(study.session_id, item.artifact)}
                      download={item.artifact}
                      className="group flex items-center justify-between px-3 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 transition-colors"
                    >
                      <span className="flex items-center gap-2">
                        <Download className="w-3.5 h-3.5 text-slate-400 group-hover:text-blue-700 transition-colors" />
                        <span className="group-hover:text-blue-700 transition-colors">{item.label}</span>
                      </span>
                      <span className="font-mono text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 border border-slate-200 text-slate-600">
                        {item.ext}
                      </span>
                    </a>
                  ))}
                </div>

                {primaryExport && (
                  <a
                    href={api.getExportUrl(study.session_id, primaryExport.artifact)}
                    download={primaryExport.artifact}
                    className="flex items-center justify-between px-3 py-2.5 rounded-md bg-blue-700 hover:bg-blue-800 text-white text-xs font-semibold shadow-sm transition-colors"
                  >
                    <span className="flex items-center gap-2">
                      <Archive className="w-3.5 h-3.5 text-blue-100" />
                      <span>{primaryExport.label}</span>
                    </span>
                    <span className="font-mono text-[10px] font-semibold px-1.5 py-0.5 rounded bg-blue-800 border border-blue-600 text-blue-50">
                      {primaryExport.ext}
                    </span>
                  </a>
                )}
              </div>

              {/* Compact Groove & Workflow Reference */}
              <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600 space-y-1">
                <div className="flex items-center justify-between">
                  <span>Catheter groove diameter</span>
                  <span className="font-mono font-semibold text-blue-800">
                    Ø {Number(moldResult.stats?.guide_hole_diameter_mm ?? grooveDiameterMm).toFixed(2)} mm
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span>Mold split strategy</span>
                  <span className="font-medium text-slate-800 capitalize">
                    {String(moldResult.stats?.split_mode ?? moldParams.split_mode)}
                  </span>
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
};
