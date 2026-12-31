import React from 'react';
import { Check } from 'lucide-react';
import { usePlannerStore, type WorkflowStep } from '../store/usePlannerStore';
import { BolusStep } from './steps/BolusStep';
import { DataStep } from './steps/DataStep';
import { MoldStep } from './steps/MoldStep';
import { TubingStep } from './steps/TubingStep';

const STEPS: { id: WorkflowStep; shortLabel: string; title: string }[] = [
  { id: 1, shortLabel: 'Data', title: '1. Study & ROI Roles' },
  { id: 2, shortLabel: 'Bolus', title: '2. Conformal Bolus' },
  { id: 3, shortLabel: 'Tubing', title: '3. Catheter Tracks' },
  { id: 4, shortLabel: 'Mold', title: '4. Negative Mold & Export' },
];

export const Sidebar: React.FC = () => {
  const activeStep = usePlannerStore((s) => s.activeStep);
  const setActiveStep = usePlannerStore((s) => s.setActiveStep);
  const study = usePlannerStore((s) => s.study);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const tubingResult = usePlannerStore((s) => s.tubingResult);
  const moldResult = usePlannerStore((s) => s.moldResult);

  const completed: Record<WorkflowStep, boolean> = {
    1: Boolean(study && study.roles.body_roi && study.roles.target_roi),
    2: Boolean(bolusResult),
    3: Boolean(tubingResult && tubingResult.tracks.length > 0),
    4: Boolean(moldResult),
  };

  const currentStepMeta = STEPS.find((s) => s.id === activeStep) ?? STEPS[0];

  return (
    <aside className="w-[348px] shrink-0 bg-white border-r border-slate-200 flex flex-col h-full overflow-hidden">
      {/* Flat 4-Step Clinical Stepper Tabs */}
      <nav className="grid grid-cols-4 border-b border-slate-200 bg-slate-50 shrink-0">
        {STEPS.map((step) => {
          const isActive = activeStep === step.id;
          const isDone = completed[step.id];
          return (
            <button
              key={step.id}
              type="button"
              onClick={() => setActiveStep(step.id)}
              className={`flex items-center justify-center gap-1 py-2.5 px-1 border-b-2 -mb-px text-[11px] transition-colors ${
                isActive
                  ? 'border-blue-700 text-blue-700 bg-white font-semibold'
                  : 'border-transparent text-slate-600 hover:text-slate-900 hover:bg-slate-100/70 font-medium'
              }`}
            >
              <span className="truncate tabular-nums">
                {step.id}. {step.shortLabel}
              </span>
              {isDone && (
                <Check className="w-3 h-3 text-emerald-600 shrink-0" strokeWidth={2.5} />
              )}
            </button>
          );
        })}
      </nav>

      {/* Active Step Header */}
      <div className="px-4 py-2.5 border-b border-slate-200 bg-white shrink-0">
        <h2 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
          {currentStepMeta.title}
        </h2>
      </div>

      {/* Scrollable Step Body */}
      <div className="flex-1 overflow-y-auto px-4 py-3.5">
        {activeStep === 1 && <DataStep />}
        {activeStep === 2 && <BolusStep />}
        {activeStep === 3 && <TubingStep />}
        {activeStep === 4 && <MoldStep />}
      </div>
    </aside>
  );
};
