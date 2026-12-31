import React, { useRef, useState } from 'react';
import {
  ArrowRight,
  Check,
  Database,
  FileUp,
  FolderOpen,
  History,
  Layers,
  Upload,
} from 'lucide-react';
import { usePlannerStore } from '../../store/usePlannerStore';
import type { StudyRoles } from '../../types/api';

// Minimal TypeScript definitions for recursive folder drag-and-drop (FileSystem Entry API)
interface FsEntry {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
}
interface FsFileEntry extends FsEntry {
  isFile: true;
  file: (success: (f: File) => void, error?: (err: unknown) => void) => void;
}
interface FsDirectoryReader {
  readEntries: (
    success: (entries: FsEntry[]) => void,
    error?: (err: unknown) => void
  ) => void;
}
interface FsDirectoryEntry extends FsEntry {
  isDirectory: true;
  createReader: () => FsDirectoryReader;
}

const IGNORED_FILENAMES = new Set([
  '.ds_store',
  'thumbs.db',
  'desktop.ini',
  'dicomdir',
]);

const IGNORED_EXTENSIONS = new Set([
  '.txt',
  '.md',
  '.pdf',
  '.png',
  '.jpg',
  '.jpeg',
  '.gif',
  '.bmp',
  '.svg',
  '.json',
  '.xml',
  '.csv',
  '.log',
  '.ini',
  '.exe',
  '.dll',
  '.bat',
  '.sh',
  '.html',
  '.htm',
  '.stl',
  '.3mf',
]);

function isCandidateDicomFile(file: File): boolean {
  if (file.size <= 0) return false;
  const name = file.name.trim();
  const lower = name.toLowerCase();
  if (!name || lower.startsWith('._') || IGNORED_FILENAMES.has(lower)) {
    return false;
  }
  const dotIdx = lower.lastIndexOf('.');
  if (dotIdx > 0) {
    const ext = lower.slice(dotIdx);
    if (IGNORED_EXTENSIONS.has(ext)) return false;
  }
  return true;
}

function readAllDirectoryEntries(reader: FsDirectoryReader): Promise<FsEntry[]> {
  return new Promise((resolve) => {
    const all: FsEntry[] = [];
    const readBatch = () => {
      reader.readEntries(
        (batch) => {
          if (batch.length === 0) {
            resolve(all);
          } else {
            all.push(...batch);
            readBatch();
          }
        },
        () => resolve(all)
      );
    };
    readBatch();
  });
}

async function collectFilesFromEntry(entry: FsEntry): Promise<File[]> {
  if (entry.isFile) {
    return new Promise((resolve) => {
      (entry as FsFileEntry).file(
        (f) => resolve([f]),
        () => resolve([])
      );
    });
  }
  if (entry.isDirectory) {
    const reader = (entry as FsDirectoryEntry).createReader();
    const children = await readAllDirectoryEntries(reader);
    const nested = await Promise.all(children.map((child) => collectFilesFromEntry(child)));
    return nested.flat();
  }
  return [];
}

async function extractDroppedFiles(dataTransfer: DataTransfer): Promise<File[]> {
  const items = dataTransfer.items;
  if (items && items.length > 0) {
    const entries: FsEntry[] = [];
    for (let i = 0; i < items.length; i++) {
      const item = items[i] as DataTransferItem & {
        webkitGetAsEntry?: () => FsEntry | null;
      };
      const entry = item.webkitGetAsEntry?.();
      if (entry) entries.push(entry);
    }
    if (entries.length > 0) {
      const collected = await Promise.all(entries.map((e) => collectFilesFromEntry(e)));
      return collected.flat();
    }
  }
  return Array.from(dataTransfer.files);
}

export const DataStep: React.FC = () => {
  const study = usePlannerStore((s) => s.study);
  const busyAction = usePlannerStore((s) => s.busyAction);
  const savedSessions = usePlannerStore((s) => s.savedSessions);
  const uploadStudy = usePlannerStore((s) => s.uploadStudy);
  const updateRoles = usePlannerStore((s) => s.updateRoles);
  const setActiveStep = usePlannerStore((s) => s.setActiveStep);
  const loadSavedSession = usePlannerStore((s) => s.loadSavedSession);
  const importProjectFile = usePlannerStore((s) => s.importProjectFile);

  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const projectFileInputRef = useRef<HTMLInputElement | null>(null);
  const [isDragging, setIsDragging] = useState(false);

  const isBusy = busyAction !== null;

  const handleFiles = (files: FileList | File[] | null) => {
    if (!files || files.length === 0) return;
    const filtered = Array.from(files).filter(isCandidateDicomFile);
    if (filtered.length === 0) return;
    void uploadStudy(filtered);
  };

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    if (isBusy) return;
    const dropped = await extractDroppedFiles(e.dataTransfer);
    handleFiles(dropped);
  };

  const handleRoleChange = (patch: Partial<StudyRoles>) => {
    if (!study) return;
    void updateRoles({
      ...study.roles,
      ...patch,
    });
  };

  const toggleOar = (roiName: string) => {
    if (!study) return;
    const current = study.roles.oar_rois;
    const next = current.includes(roiName)
      ? current.filter((n) => n !== roiName)
      : [...current, roiName];
    handleRoleChange({ oar_rois: next });
  };

  return (
    <div className="divide-y divide-slate-200">
      {/* DICOM Directory & File Upload Zone */}
      <section className="pb-4 space-y-2.5">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
          <FolderOpen className="w-3.5 h-3.5 text-slate-500" />
          <span>DICOM CT + RTSTRUCT Import</span>
        </div>

        {/* Hidden Folder Input (loads entire DICOM directory including subfolders & extensionless files) */}
        <input
          ref={folderInputRef}
          type="file"
          multiple
          // @ts-expect-error non-standard directory selection attributes supported by Chromium/Firefox/Safari
          webkitdirectory=""
          directory=""
          className="hidden"
          onChange={(e) => {
            handleFiles(e.target.files);
            e.target.value = '';
          }}
        />

        {/* Hidden Multi-File / ZIP Input */}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".dcm,.dicom,.ima,.zip,application/dicom,application/zip"
          className="hidden"
          onChange={(e) => {
            handleFiles(e.target.files);
            e.target.value = '';
          }}
        />

        <div
          onDragOver={(e) => {
            e.preventDefault();
            if (!isBusy) setIsDragging(true);
          }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={(e) => void handleDrop(e)}
          onClick={() => !isBusy && folderInputRef.current?.click()}
          className={`rounded-md border border-dashed p-3.5 text-center transition-colors cursor-pointer ${
            isDragging
              ? 'border-blue-600 bg-blue-50'
              : 'border-slate-300 bg-slate-50 hover:border-blue-500 hover:bg-blue-50/40'
          } ${isBusy ? 'opacity-50 pointer-events-none' : ''}`}
        >
          <FolderOpen className="w-5 h-5 mx-auto text-blue-700 mb-1.5" />
          <p className="text-xs font-medium text-slate-800">
            Drop a DICOM folder or click to load directory
          </p>
          <p className="text-[11px] text-slate-500 mt-0.5">
            Automatically loads all CT slices &amp; RTSTRUCT inside the folder
          </p>
        </div>

        {/* Explicit Folder vs Files/.zip Action Buttons */}
        <div className="grid grid-cols-2 gap-2">
          <button
            type="button"
            disabled={isBusy}
            onClick={() => folderInputRef.current?.click()}
            className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md bg-blue-700 hover:bg-blue-800 text-white text-xs font-medium shadow-sm transition-colors disabled:opacity-40"
          >
            <FolderOpen className="w-3.5 h-3.5 shrink-0" />
            <span>Load Folder</span>
          </button>
          <button
            type="button"
            disabled={isBusy}
            onClick={() => fileInputRef.current?.click()}
            className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md bg-white hover:bg-slate-50 border border-slate-300 text-slate-700 text-xs font-medium transition-colors disabled:opacity-40"
          >
            <FileUp className="w-3.5 h-3.5 shrink-0 text-slate-500" />
            <span>Files / .ZIP</span>
          </button>
        </div>
      </section>

      {/* Resume Saved Progress (when no study is currently open) */}
      {!study && savedSessions.length > 0 && (
        <section className="py-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              <History className="w-3.5 h-3.5 text-blue-700" />
              <span>Resume Saved Progress</span>
            </div>
            <input
              ref={projectFileInputRef}
              type="file"
              accept=".bmold,.zip"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void importProjectFile(file);
                e.target.value = '';
              }}
            />
            <button
              type="button"
              disabled={isBusy}
              onClick={() => projectFileInputRef.current?.click()}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-blue-700 hover:text-blue-900 disabled:opacity-40"
            >
              <Upload className="w-3 h-3" />
              <span>Import .bmold</span>
            </button>
          </div>
          <div className="rounded-md border border-slate-200 divide-y divide-slate-200 overflow-hidden bg-white">
            {savedSessions.slice(0, 5).map((item) => (
              <button
                key={item.session_id}
                type="button"
                disabled={isBusy}
                onClick={() => void loadSavedSession(item.session_id)}
                className="w-full text-left px-3 py-2 hover:bg-slate-50 transition-colors disabled:opacity-50 space-y-1"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-slate-900 truncate">
                    {item.patient_name}
                  </span>
                  <span className="text-[10px] font-mono text-slate-500 shrink-0">
                    Step {item.active_step}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1">
                  {item.has_bolus && (
                    <span className="text-[10px] font-medium px-1.5 rounded bg-sky-50 text-sky-700 border border-sky-200">
                      Bolus{item.bolus_volume_ml !== null ? ` ${item.bolus_volume_ml.toFixed(0)} mL` : ''}
                    </span>
                  )}
                  {item.channel_count > 0 && (
                    <span className="text-[10px] font-medium px-1.5 rounded bg-blue-50 text-blue-700 border border-blue-200">
                      {item.channel_count} ch
                    </span>
                  )}
                  {item.has_mold && (
                    <span className="text-[10px] font-medium px-1.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200">
                      Mold
                    </span>
                  )}
                </div>
              </button>
            ))}
          </div>
        </section>
      )}

      {/* ROI Role Assignment */}
      {study && (
        <section className="pt-4 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              <Layers className="w-3.5 h-3.5 text-slate-500" />
              <span>ROI Role Assignment</span>
            </div>
            <span className="text-[11px] font-mono tabular-nums text-slate-500">
              {study.rois.length} structures
            </span>
          </div>

          {/* Study info strip */}
          <div className="rounded-md bg-slate-50 border border-slate-200 px-2.5 py-2 text-[11px] space-y-1">
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-500 flex items-center gap-1">
                <Database className="w-3 h-3 text-slate-400" /> Study
              </span>
              <span className="font-medium text-slate-900 truncate max-w-[175px]">
                {study.patient_name}
              </span>
            </div>
            <div className="flex items-center justify-between text-slate-500">
              <span>Volume Grid</span>
              <span className="font-mono tabular-nums text-slate-800">
                {study.dimensions[2]}×{study.dimensions[1]}×{study.dimensions[0]}
              </span>
            </div>
            <div className="flex items-center justify-between text-slate-500">
              <span>Voxel Spacing</span>
              <span className="font-mono tabular-nums text-slate-800">
                {study.spacing_mm.map((v) => v.toFixed(2)).join(' × ')} mm
              </span>
            </div>
          </div>

          {/* Body ROI */}
          <div className="space-y-1">
            <label className="text-xs font-medium text-slate-700">Body / Skin Surface ROI</label>
            <select
              disabled={isBusy}
              value={study.roles.body_roi ?? ''}
              onChange={(e) => handleRoleChange({ body_roi: e.target.value || null })}
              className="w-full rounded-md bg-white border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-blue-600 focus:ring-1 focus:ring-blue-600/20 focus:outline-none disabled:bg-slate-50 disabled:text-slate-400"
            >
              <option value="">— Select Body ROI —</option>
              {study.rois.map((roi) => (
                <option key={roi.name} value={roi.name}>
                  {roi.name} ({roi.roi_type})
                </option>
              ))}
            </select>
          </div>

          {/* Target ROI */}
          <div className="space-y-1">
            <label className="text-xs font-medium text-slate-700">Target (CTV / PTV) ROI</label>
            <select
              disabled={isBusy}
              value={study.roles.target_roi ?? ''}
              onChange={(e) => handleRoleChange({ target_roi: e.target.value || null })}
              className="w-full rounded-md bg-white border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-blue-600 focus:ring-1 focus:ring-blue-600/20 focus:outline-none disabled:bg-slate-50 disabled:text-slate-400"
            >
              <option value="">— Select Target ROI —</option>
              {study.rois.map((roi) => (
                <option key={roi.name} value={roi.name}>
                  {roi.name} ({roi.roi_type})
                </option>
              ))}
            </select>
          </div>

          {/* Eclipse Bolus ROI (Optional) */}
          <div className="space-y-1">
            <label className="text-xs font-medium text-slate-700">
              Eclipse Bolus ROI <span className="text-slate-400 font-normal">(optional)</span>
            </label>
            <select
              disabled={isBusy}
              value={study.roles.bolus_roi ?? ''}
              onChange={(e) => handleRoleChange({ bolus_roi: e.target.value || null })}
              className="w-full rounded-md bg-white border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-blue-600 focus:ring-1 focus:ring-blue-600/20 focus:outline-none disabled:bg-slate-50 disabled:text-slate-400"
            >
              <option value="">— None / Generate New —</option>
              {study.rois.map((roi) => (
                <option key={roi.name} value={roi.name}>
                  {roi.name} ({roi.roi_type})
                </option>
              ))}
            </select>
          </div>

          {/* OARs Multi-select */}
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-700">
              Organs at Risk (OARs)
            </label>
            <div className="flex flex-wrap gap-1.5">
              {study.rois.map((roi) => {
                const selected = study.roles.oar_rois.includes(roi.name);
                return (
                  <button
                    key={roi.name}
                    type="button"
                    disabled={isBusy}
                    onClick={() => toggleOar(roi.name)}
                    className={`inline-flex items-center gap-1.5 px-2 py-1 rounded text-[11px] border transition-colors ${
                      selected
                        ? 'bg-amber-50 border-amber-300 text-amber-900 font-medium'
                        : 'bg-white border-slate-300 text-slate-600 hover:border-slate-400 hover:text-slate-900'
                    }`}
                  >
                    <span
                      className="w-2 h-2 rounded-full shrink-0 border border-black/10"
                      style={{ backgroundColor: roi.color || '#94a3b8' }}
                    />
                    <span>{roi.name}</span>
                    {selected && <Check className="w-3 h-3 text-amber-700" />}
                  </button>
                );
              })}
            </div>
          </div>

          <button
            type="button"
            disabled={!study.roles.body_roi || !study.roles.target_roi || isBusy}
            onClick={() => setActiveStep(2)}
            className="w-full mt-1 flex items-center justify-center gap-2 px-3 py-2 rounded-md bg-blue-700 hover:bg-blue-800 text-white font-medium text-xs shadow-sm transition-colors disabled:opacity-40"
          >
            <span>Continue to Bolus Design</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </section>
      )}
    </div>
  );
};
