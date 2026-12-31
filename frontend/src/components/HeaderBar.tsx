import React, { useEffect, useRef, useState } from 'react';
import {
  Box,
  CheckCircle2,
  ChevronDown,
  Columns2,
  Download,
  FlaskConical,
  Grid2x2,
  History,
  Loader2,
  Save,
  Trash2,
  Upload,
  User,
} from 'lucide-react';
import { api } from '../api/client';
import { usePlannerStore, type ViewMode } from '../store/usePlannerStore';
import type { PhantomType } from '../types/api';
import { BrachyMoldLogo } from './BrandLogo';

const VIEW_MODES: { id: ViewMode; label: string; icon: React.ReactNode }[] = [
  { id: '3d', label: '3D View', icon: <Box className="w-3.5 h-3.5" /> },
  { id: 'split', label: 'Split 3D + MPR', icon: <Columns2 className="w-3.5 h-3.5" /> },
  { id: '2d', label: '2D MPR', icon: <Grid2x2 className="w-3.5 h-3.5" /> },
];

const QA_PHANTOMS: {
  id: PhantomType;
  label: string;
  subtitle: string;
}[] = [
  { id: 'nose', label: 'Nose Bridge', subtitle: 'High-curvature nasal ridge + OAR eyes' },
  { id: 'scalp', label: 'Scalp Dome', subtitle: 'Convex cranial dome + Eclipse bolus' },
  { id: 'forearm', label: 'Forearm Cylinder', subtitle: 'Curved extremity + shallow CTV' },
];

function formatSavedTime(iso: string | null): string {
  if (!iso) return 'Not saved yet';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'Saved';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function formatSavedDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const HeaderBar: React.FC = () => {
  const study = usePlannerStore((s) => s.study);
  const viewMode = usePlannerStore((s) => s.viewMode);
  const busyAction = usePlannerStore((s) => s.busyAction);
  const savedSessions = usePlannerStore((s) => s.savedSessions);
  const lastSavedAt = usePlannerStore((s) => s.lastSavedAt);
  const isSaving = usePlannerStore((s) => s.isSaving);
  const setViewMode = usePlannerStore((s) => s.setViewMode);
  const loadPhantom = usePlannerStore((s) => s.loadPhantom);
  const fetchSavedSessions = usePlannerStore((s) => s.fetchSavedSessions);
  const loadSavedSession = usePlannerStore((s) => s.loadSavedSession);
  const saveCurrentSession = usePlannerStore((s) => s.saveCurrentSession);
  const deleteSavedSession = usePlannerStore((s) => s.deleteSavedSession);
  const importProjectFile = usePlannerStore((s) => s.importProjectFile);

  const [qaOpen, setQaOpen] = useState(false);
  const [projectsOpen, setProjectsOpen] = useState(false);
  const qaMenuRef = useRef<HTMLDivElement | null>(null);
  const projectsMenuRef = useRef<HTMLDivElement | null>(null);
  const projectFileInputRef = useRef<HTMLInputElement | null>(null);
  const isBusy = busyAction !== null;

  useEffect(() => {
    if (!qaOpen && !projectsOpen) return;
    const handlePointerDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (qaOpen && qaMenuRef.current && !qaMenuRef.current.contains(target)) {
        setQaOpen(false);
      }
      if (projectsOpen && projectsMenuRef.current && !projectsMenuRef.current.contains(target)) {
        setProjectsOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setQaOpen(false);
        setProjectsOpen(false);
      }
    };
    window.addEventListener('mousedown', handlePointerDown);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('mousedown', handlePointerDown);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [qaOpen, projectsOpen]);

  return (
    <header className="h-12 shrink-0 bg-white border-b border-slate-200 px-4 flex items-center justify-between gap-4 select-none relative z-30">
      {/* Brand & Title */}
      <div className="flex items-center gap-2.5 min-w-0">
        <BrachyMoldLogo className="w-7 h-7 shrink-0 shadow-sm rounded-md" />
        <div className="flex items-center gap-2.5 min-w-0">
          <h1 className="text-sm font-semibold tracking-tight text-slate-900 truncate">
            Brachy<span className="text-blue-700">Mold</span>
          </h1>
          <span className="h-4 w-px bg-slate-200 hidden xl:block shrink-0" />
          <span className="text-xs font-normal text-slate-500 hidden xl:inline truncate">
            HDR Surface Applicator CAD
          </span>
        </div>

        {/* Active Study / Patient Badge */}
        {study ? (
          <div className="hidden md:flex items-center gap-2 ml-2 pl-3 border-l border-slate-200 min-w-0">
            <User className="w-3.5 h-3.5 text-slate-400 shrink-0" />
            <span className="text-xs font-medium text-slate-800 truncate max-w-[180px]">
              {study.patient_name}
            </span>
            <span className="text-[11px] text-slate-500 truncate max-w-[200px] hidden lg:inline">
              {study.study_description}
            </span>
          </div>
        ) : (
          <div className="hidden md:flex items-center gap-1.5 ml-2 pl-3 border-l border-slate-200 text-xs text-slate-400">
            <span>No active study</span>
          </div>
        )}
      </div>

      {/* View Mode Switcher */}
      <div className="flex items-center bg-slate-100 p-0.5 rounded-md border border-slate-200 shrink-0">
        {VIEW_MODES.map((mode) => {
          const active = viewMode === mode.id;
          return (
            <button
              key={mode.id}
              type="button"
              onClick={() => setViewMode(mode.id)}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                active
                  ? 'bg-white text-slate-900 shadow-sm'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <span className={active ? 'text-blue-700' : 'text-slate-500'}>{mode.icon}</span>
              <span className="hidden sm:inline">{mode.label}</span>
            </button>
          );
        })}
      </div>

      {/* Right-side Actions: Projects/Autosave + Research Badge */}
      <div className="flex items-center gap-2 shrink-0">
        {/* Projects & Autosave Popover */}
        <div ref={projectsMenuRef} className="relative shrink-0">
          <input
            ref={projectFileInputRef}
            type="file"
            accept=".bmold,.zip"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) {
                setProjectsOpen(false);
                void importProjectFile(file);
              }
              e.target.value = '';
            }}
          />
          <button
            type="button"
            onClick={() => {
              const next = !projectsOpen;
              setProjectsOpen(next);
              if (next) {
                setQaOpen(false);
                void fetchSavedSessions();
              }
            }}
            title={
              study
                ? `Auto-saved at ${formatSavedTime(lastSavedAt)} — click to manage saved projects`
                : 'Saved projects & .bmold backup'
            }
            className={`flex items-center gap-1.5 px-2.5 py-1 rounded border text-[11px] font-medium transition-colors ${
              projectsOpen
                ? 'bg-blue-50 border-blue-300 text-blue-800'
                : study
                  ? 'bg-emerald-50/70 border-emerald-200 text-emerald-800 hover:bg-emerald-50'
                  : 'bg-slate-50 border-slate-200 text-slate-700 hover:bg-slate-100'
            }`}
          >
            {study ? (
              isSaving ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin text-blue-700" />
              ) : (
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
              )
            ) : (
              <History className="w-3.5 h-3.5 text-slate-500" />
            )}
            <span className="hidden sm:inline">
              {study ? (isSaving ? 'Saving...' : 'Saved') : 'Projects'}
            </span>
            {!study && savedSessions.length > 0 && (
              <span className="px-1.5 py-0 rounded-full bg-slate-200 text-slate-700 text-[10px] font-mono tabular-nums">
                {savedSessions.length}
              </span>
            )}
            <ChevronDown className="w-3 h-3 opacity-60" />
          </button>

          {projectsOpen && (
            <div className="absolute right-0 mt-1.5 w-80 rounded-lg bg-white border border-slate-200 shadow-xl p-3 space-y-3 z-50">
              <div className="flex items-center justify-between border-b border-slate-100 pb-2">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                  <History className="w-3.5 h-3.5 text-blue-700" />
                  <span>Saved Projects &amp; Autosave</span>
                </div>
                {study && (
                  <span className="text-[10px] font-mono tabular-nums text-slate-500">
                    {isSaving ? 'Saving...' : formatSavedTime(lastSavedAt)}
                  </span>
                )}
              </div>

              {/* Active Session Controls */}
              {study && (
                <div className="rounded-md bg-slate-50 border border-slate-200 p-2.5 space-y-2">
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="font-medium text-slate-800 truncate">{study.patient_name}</span>
                    <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[10px] font-medium shrink-0">
                      Active
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    <button
                      type="button"
                      disabled={isBusy || isSaving}
                      onClick={() => void saveCurrentSession()}
                      className="flex items-center justify-center gap-1.5 px-2 py-1.5 rounded bg-blue-700 hover:bg-blue-800 text-white text-[11px] font-medium transition-colors disabled:opacity-40"
                    >
                      <Save className="w-3 h-3" />
                      <span>Save Now</span>
                    </button>
                    <a
                      href={api.getProjectExportUrl(study.session_id)}
                      download
                      className="flex items-center justify-center gap-1.5 px-2 py-1.5 rounded bg-white hover:bg-slate-100 border border-slate-300 text-slate-700 text-[11px] font-medium transition-colors"
                    >
                      <Download className="w-3 h-3 text-slate-500" />
                      <span>Export .bmold</span>
                    </a>
                  </div>
                </div>
              )}

              {/* Import .bmold Archive */}
              <button
                type="button"
                disabled={isBusy}
                onClick={() => projectFileInputRef.current?.click()}
                className="w-full flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md bg-white hover:bg-blue-50/60 border border-dashed border-slate-300 hover:border-blue-400 text-slate-700 hover:text-blue-800 text-[11px] font-medium transition-colors disabled:opacity-40"
              >
                <Upload className="w-3.5 h-3.5 text-slate-500" />
                <span>Import .bmold Project Archive</span>
              </button>

              {/* Saved Sessions List */}
              <div className="space-y-1.5">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  Local Autosaved Sessions ({savedSessions.length})
                </div>
                {savedSessions.length === 0 ? (
                  <div className="text-[11px] text-slate-400 text-center py-3 rounded border border-slate-100 bg-slate-50">
                    No saved sessions yet.
                  </div>
                ) : (
                  <div className="max-h-60 overflow-y-auto rounded-md border border-slate-200 divide-y divide-slate-200 bg-white">
                    {savedSessions.map((item) => {
                      const isActive = study?.session_id === item.session_id;
                      return (
                        <div
                          key={item.session_id}
                          className={`flex items-start justify-between gap-2 px-2.5 py-2 transition-colors ${
                            isActive ? 'bg-blue-50/50' : 'hover:bg-slate-50'
                          }`}
                        >
                          <button
                            type="button"
                            disabled={isBusy || isActive}
                            onClick={() => {
                              setProjectsOpen(false);
                              void loadSavedSession(item.session_id);
                            }}
                            className="min-w-0 flex-1 text-left disabled:cursor-default"
                          >
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="text-xs font-medium text-slate-900 truncate">
                                {item.patient_name}
                              </span>
                              {isActive && (
                                <span className="text-[9px] font-semibold uppercase px-1 py-0 rounded bg-emerald-100 text-emerald-800 shrink-0">
                                  Open
                                </span>
                              )}
                            </div>
                            {item.study_description && (
                              <div className="text-[10px] text-slate-500 truncate mt-0.5">
                                {item.study_description}
                              </div>
                            )}
                            <div className="flex flex-wrap items-center gap-1 mt-1">
                              <span className="text-[9px] font-mono px-1 rounded bg-slate-100 text-slate-600">
                                Step {item.active_step}
                              </span>
                              {item.has_bolus && (
                                <span className="text-[9px] font-medium px-1 rounded bg-sky-50 text-sky-700 border border-sky-200">
                                  Bolus{item.bolus_volume_ml !== null ? ` ${item.bolus_volume_ml.toFixed(0)}mL` : ''}
                                </span>
                              )}
                              {item.channel_count > 0 && (
                                <span className="text-[9px] font-medium px-1 rounded bg-blue-50 text-blue-700 border border-blue-200">
                                  {item.channel_count} ch
                                </span>
                              )}
                              {item.has_mold && (
                                <span className="text-[9px] font-medium px-1 rounded bg-emerald-50 text-emerald-700 border border-emerald-200">
                                  Mold
                                </span>
                              )}
                            </div>
                            <div className="text-[10px] text-slate-400 font-mono mt-1">
                              {formatSavedDateTime(item.updated_at)}
                            </div>
                          </button>
                          <button
                            type="button"
                            title="Delete saved session"
                            onClick={() => void deleteSavedSession(item.session_id)}
                            className="p-1 rounded text-slate-400 hover:text-red-600 hover:bg-red-50 transition-colors shrink-0"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Research Disclaimer Badge (discreetly hosts QA / Demo Phantom loader on click) */}
        <div ref={qaMenuRef} className="relative shrink-0">
          <button
            type="button"
            onClick={() => {
              setQaOpen((v) => !v);
              setProjectsOpen(false);
            }}
            title="Research / QA Prototype — Not for Direct Clinical Use"
            className="hidden sm:flex items-center gap-1.5 px-2.5 py-1 rounded bg-amber-50 border border-amber-200 text-amber-800 text-[11px] font-medium hover:bg-amber-100/70 transition-colors cursor-default"
          >
            <FlaskConical className="w-3 h-3 text-amber-700" />
            <span>Research Use Only</span>
          </button>

          {qaOpen && (
            <div className="absolute right-0 mt-1.5 w-72 rounded-lg bg-white border border-slate-200 shadow-xl p-3 space-y-2.5 z-50">
              <div className="space-y-0.5 border-b border-slate-100 pb-2">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                  <FlaskConical className="w-3.5 h-3.5 text-amber-700" />
                  <span>QA / Demo Phantoms</span>
                </div>
                <p className="text-[11px] text-slate-500 leading-snug">
                  Synthetic datasets for testing and prototyping only — not for clinical workflow.
                </p>
              </div>
              <div className="rounded-md border border-slate-200 divide-y divide-slate-200 overflow-hidden bg-white">
                {QA_PHANTOMS.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    disabled={isBusy}
                    onClick={() => {
                      setQaOpen(false);
                      void loadPhantom(p.id);
                    }}
                    className="group w-full flex items-center justify-between text-left px-2.5 py-2 bg-white hover:bg-slate-50 transition-colors disabled:opacity-50"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-slate-900 group-hover:text-blue-700 flex items-center gap-1.5 transition-colors">
                        <Box className="w-3.5 h-3.5 text-slate-400 group-hover:text-blue-700 shrink-0 transition-colors" />
                        <span>{p.label}</span>
                      </div>
                      <div className="text-[11px] text-slate-500 truncate mt-0.5">{p.subtitle}</div>
                    </div>
                    <span className="text-[11px] font-medium text-blue-700 bg-blue-50 border border-blue-200 group-hover:bg-blue-700 group-hover:text-white group-hover:border-blue-700 px-2 py-0.5 rounded shrink-0 ml-2 transition-colors">
                      Load
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
};
