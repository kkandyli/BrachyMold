import React, { useEffect } from 'react';
import { AlertCircle, CheckCircle2, Info, Loader2, X } from 'lucide-react';
import { HeaderBar } from './components/HeaderBar';
import { MPRViewer2D } from './components/MPRViewer2D';
import { Sidebar } from './components/Sidebar';
import { StatusBar } from './components/StatusBar';
import { Viewport3D } from './components/Viewport3D';
import { usePlannerStore } from './store/usePlannerStore';

export const App: React.FC = () => {
  const viewMode = usePlannerStore((s) => s.viewMode);
  const busyAction = usePlannerStore((s) => s.busyAction);
  const restoringSession = usePlannerStore((s) => s.restoringSession);
  const error = usePlannerStore((s) => s.error);
  const toast = usePlannerStore((s) => s.toast);
  const clearError = usePlannerStore((s) => s.clearError);
  const clearToast = usePlannerStore((s) => s.clearToast);
  const restoreLastSession = usePlannerStore((s) => s.restoreLastSession);

  // Restore last autosaved session & saved projects list on mount
  useEffect(() => {
    void restoreLastSession();
  }, [restoreLastSession]);

  // Auto-dismiss transient toast notifications after 4.5s
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => clearToast(), 4500);
    return () => window.clearTimeout(timer);
  }, [toast, clearToast]);

  return (
    <div className="h-screen w-screen flex flex-col bg-slate-100 text-slate-900 overflow-hidden">
      {/* Top Header Bar */}
      <HeaderBar />

      {/* Main Workstation Body */}
      <div className="flex-1 min-h-0 flex overflow-hidden relative">
        {/* Left Workflow Sidebar */}
        <Sidebar />

        {/* Viewport Workspace (3D, Split, or 2D MPR) */}
        <main className="flex-1 min-w-0 min-h-0 flex relative overflow-hidden bg-slate-100">
          {(viewMode === '3d' || viewMode === 'split') && (
            <div className={viewMode === 'split' ? 'flex-[3] min-w-0 h-full' : 'flex-1 min-w-0 h-full'}>
              <Viewport3D />
            </div>
          )}

          {(viewMode === '2d' || viewMode === 'split') && (
            <div
              className={
                viewMode === 'split'
                  ? 'flex-[2] min-w-[300px] h-full border-l border-slate-200'
                  : 'flex-1 min-w-0 h-full'
              }
            >
              <MPRViewer2D />
            </div>
          )}

          {/* Busy Action Pill */}
          {(busyAction || restoringSession) && (
            <div className="absolute bottom-4 left-1/2 -translate-x-1/2 z-30 flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-white/95 backdrop-blur-sm border border-slate-300 shadow-md text-xs font-medium text-slate-800">
              <Loader2 className="w-3.5 h-3.5 animate-spin text-blue-700" />
              <span>{busyAction ?? 'Restoring saved progress...'}</span>
            </div>
          )}

          {/* Error Alert Banner */}
          {error && (
            <div className="absolute top-3 left-1/2 -translate-x-1/2 z-40 max-w-lg w-[90%] flex items-start gap-2.5 px-3.5 py-2.5 rounded-md bg-red-50 border border-red-200 shadow-md text-xs text-red-800">
              <AlertCircle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
              <div className="flex-1 break-words">{error}</div>
              <button
                type="button"
                onClick={clearError}
                className="text-red-500 hover:text-red-800 shrink-0 transition-colors"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          )}

          {/* Toast Notification */}
          {toast && !error && (
            <div
              className={`absolute bottom-4 right-4 z-30 flex items-center gap-2 px-3.5 py-2 rounded-md border shadow-md text-xs font-medium ${
                toast.type === 'success'
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                  : toast.type === 'warning'
                    ? 'bg-amber-50 border-amber-200 text-amber-900'
                    : 'bg-white border-blue-200 text-slate-800'
              }`}
            >
              {toast.type === 'success' ? (
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-700 shrink-0" />
              ) : toast.type === 'warning' ? (
                <AlertCircle className="w-3.5 h-3.5 text-amber-700 shrink-0" />
              ) : (
                <Info className="w-3.5 h-3.5 text-blue-700 shrink-0" />
              )}
              <span>{toast.message}</span>
              <button
                type="button"
                onClick={clearToast}
                className="opacity-60 hover:opacity-100 ml-1 transition-opacity"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </main>
      </div>

      {/* Bottom Clinical QA Status Bar */}
      <StatusBar />
    </div>
  );
};

export default App;
