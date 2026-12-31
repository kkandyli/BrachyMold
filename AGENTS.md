# AGENTS.md — BrachyMold Technical & Build Guide

This file contains the technical architecture, build commands, coordinate conventions, geometry contracts, and testing instructions for AI coding agents and contributors working on **BrachyMold**.

> Keep `README.md` focused on human-facing product overview, visual walkthroughs, and quick-start usage. Keep deep implementation, API, geometry, and build details here.

---

## 1. Tech Stack & Runtime Requirements

- **Backend:** Python 3.12+, FastAPI, Uvicorn, Pydantic v2, `pydicom`, `numpy`, `scipy`, `scikit-image`, `trimesh`, `manifold3d`, `lxml`, `pytest`, `httpx`.
- **Frontend:** Node.js 20+, React 18, TypeScript 5.6, Vite 5, Tailwind CSS 3, Zustand, Three.js + `@react-three/fiber` + `@react-three/drei`, `lucide-react`.
- **Privacy / Deployment Constraint:** 100% local execution. Never add external telemetry, cloud uploads, or remote calls for patient DICOM data.

---

## 2. Build, Run & Verification Commands

### Backend Setup & Dev Server
```bash
cd backend
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

### Frontend Setup & Dev Server
```bash
cd frontend
npm install
npm run dev
```

- **Custom backend port:** Vite proxies `/api` to `VITE_API_TARGET` (default `http://127.0.0.1:8000`, configured in `frontend/vite.config.ts`).
  - PowerShell example: `$env:VITE_API_TARGET='http://127.0.0.1:8001'; npm --prefix frontend run dev -- --host 127.0.0.1 --port 5174`
- **Single-command Unix launcher:** `./start.sh` starts backend on `8000` and frontend on `5173`.

### Mandatory Verification Before Finishing Changes
```bash
# Backend unit & API integration suite (isolated via backend/tests/conftest.py)
cd backend
.venv/bin/pytest -v       # Windows: .\.venv\Scripts\pytest -v

# Frontend TypeScript check + production bundle
cd frontend
npm run build             # runs `tsc && vite build`
```

---

## 3. Repository Architecture

```text
BrachyMold/
├── backend/
│   ├── app/
│   │   ├── dicom_io/
│   │   │   ├── loader.py       # Whole-dir/ZIP CT + RTSTRUCT loader, XOR contour rasterizer, 1mm LPS resampler, 2D MPR slicer
│   │   │   └── phantom.py      # Synthetic QA phantoms (nose, scalp, forearm) & DICOM writer
│   │   ├── geometry/
│   │   │   ├── mesh_utils.py   # Padded Marching Cubes, Taubin smoothing, Trimesh <-> Manifold3D bridge
│   │   │   ├── bolus.py        # 3D EDT skin SDF, conformal/Eclipse bolus & 2D/3D MPR brush rasterizer
│   │   │   ├── tubing.py       # Iso-depth surface extraction, geodesic Dijkstra equidistant tracks, B-splines, bend-radius QA
│   │   │   └── mold.py         # Watertight Manifold3D split negative mold CSG, loose alignment nubs, PLA cores, STL/3MF/ZIP exporters
│   │   ├── main.py             # FastAPI REST API, autosave endpoints, .bmold export/import, binary mesh downloads
│   │   ├── models.py           # Pydantic v2 request/response schemas
│   │   ├── persistence.py      # Atomic local disk persistence (backend/.sessions/) & portable .bmold archive I/O
│   │   └── state.py            # Disk-backed StudySession store with lazy reload & in-memory cache
│   ├── tests/
│   │   ├── conftest.py         # Isolated temp session directory fixture for pytest (never mutates backend/.sessions/)
│   │   ├── test_dicom_roundtrip.py
│   │   ├── test_bolus.py
│   │   ├── test_tubing.py
│   │   ├── test_mold.py
│   │   └── test_persistence.py
│   └── requirements.txt
├── frontend/
│   ├── public/favicon.svg      # Custom Isodose Shell & Target SVG favicon
│   ├── vite.config.ts          # Dev server + /api proxy using VITE_API_TARGET
│   └── src/
│       ├── api/client.ts       # Typed REST client for FastAPI backend
│       ├── types/api.ts        # TypeScript interfaces mirroring backend/app/models.py
│       ├── store/usePlannerStore.ts  # Zustand state, localStorage session pointer, debounced UI-state persistence
│       └── components/
│           ├── BrandLogo.tsx   # Vector header brand mark
│           ├── HeaderBar.tsx   # View switcher (3D / Split / 2D), Saved Projects/.bmold popover, discreet QA phantom menu
│           ├── Viewport3D.tsx  # R3F light-studio CAD scene, TransformControls, Exploded View slider
│           ├── MPRViewer2D.tsx # Diagnostic black-well MPR canvas, zoom/pan, per-plane slice memory, 60 FPS brush overlay
│           └── steps/
│               ├── DataStep.tsx    # Whole-folder & drag-drop DICOM upload, ROI role assignment
│               ├── BolusStep.tsx   # Conformal / Eclipse bolus controls + 2D/3D MPR brush editor controls
│               ├── TubingStep.tsx  # Geodesic catheter spacing/depth/angle, interactive track editing, R_min QA
│               └── MoldStep.tsx    # Dedicated "Mold Setup" | "Export" tabs, 6F groove clearance presets, STL/3MF/ZIP downloads
├── sample_data/
│   └── ATTRIBUTION.md          # Alderson RANDO H&N phantom (SlicerRtData) provenance & nasal CTV notes
├── docs/screenshots/           # Visual assets used in README.md
└── start.sh
```

---

## 4. Coordinate & Geometry Conventions (Critical)

1. **Array Axis Order vs. Physical Coordinates:**
   - All 3D NumPy volumes (`ct_hu_zyx`, `masks_zyx`, `bolus_mask_zyx`, `skin_sdf_zyx`) use `(nz, ny, nx)` order (`Z, Y, X`).
   - Physical coordinates use DICOM **LPS** (`Left, Posterior, Superior`) in millimeters:
     - `origin_xyz = [x0, y0, z0]`
     - `spacing_xyz = [dx, dy, dz]`
     - Voxel `(iz, iy, ix)` maps to physical LPS `[x0 + ix*dx, y0 + iy*dy, z0 + iz*dz]`.
   - `scipy.ndimage.distance_transform_edt` MUST receive `sampling=(dz, dy, dx)`.
2. **2D MPR Orientation:**
   - Axial displays `(ny, nx)` (`row = iy, col = ix`).
   - Sagittal and Coronal flip `Z` vertically so Superior is at the top of the canvas. Brush coordinate unprojection in `bolus.py` and `MPRViewer2D.tsx` must stay synchronized with this Z-flip (covered by `test_bolus_brush_2d_single_slice_and_z_flip_alignment`).
3. **DICOM Loader Guards (`backend/app/dicom_io/loader.py`):**
   - `/api/study/upload` allows up to `max_files=5000, max_fields=5000` for thin-slice CT directories.
   - Auto-downsamples isotropic spacing when any axis exceeds `240` voxels to bound memory/runtime on large clinical FOVs.
   - When no `Body` ROI exists in RTSTRUCT, `_auto_segment_body(ct_raw)` thresholds `> -300 HU`, keeps the largest 3D connected component (excluding CT couch), and fills interior 2D holes.
   - `infer_roles` excludes secondary targets (`GTV*`, `CTV*`, `PTV*`, `edema`) and support/marker contours (`couch`, `table`, `support`, `marker`) from auto-assigned `oar_rois`.
4. **Watertight Mold CSG (`backend/app/geometry/mold.py`):**
   - All boolean operations use `manifold3d` via `trimesh_to_manifold` / `manifold_to_trimesh` so `Part A`, `Part B`, and `Positive Bolus` remain strictly watertight (`is_watertight == True`).
   - Default workflow targets **direct 6F flexible catheter + Ecoflex silicone casting**:
     - `catheter_clearance_mm` default is `0.60 mm` total diameter (`Ø 2.60 mm` for 6F `2.0 mm` OD; presets `+0.3 / +0.6 / +1.0 mm`).
     - `generate_tubing_cores` defaults to `False` (Apex-Split PLA Pull-Out Cores remain opt-in under Advanced settings).
   - Alignment nubs: pour spout and air vents are placed **before** nubs; candidate nubs are rejected unless strictly enclosed inside the parting flange (`_is_pin_enclosed`) and clear of all ports; loose slip-fit `pin_clearance_mm=0.45` with socket base shifted `-1.6 * normal` keeps Part A/B overlap minimal (`< 5 mm³`).
5. **Persistence (`backend/app/persistence.py` & `state.py`):**
   - Sessions auto-save atomically (`.tmp` + `os.replace`) under `backend/.sessions/<session_id>/` (gitignored).
   - Static CT/ROI arrays (`static_arrays.npz`) are written once per study; mutable bolus/SDF/meshes and `state.json` update incrementally.
   - `.bmold` exports are portable ZIP archives containing `manifest.json`, `state.json`, arrays, and lossless `.stl` meshes.
   - `backend/tests/conftest.py` redirects `session_store` to a `tmp_path` directory so running `pytest` never pollutes `backend/.sessions/`.

---

## 5. UI & UX Guardrails

- **Clinical Workflow Focus:** Keep synthetic QA phantoms (`nose`, `scalp`, `forearm`) tucked inside the discreet popover on the top-right `Research Use Only` badge in `HeaderBar.tsx`—never put synthetic demos in the main clinical Step 1 panel.
- **Step 4 Clutter Control:** Keep mold parameters in the **Mold Setup** tab and STL/3MF/ZIP downloads + silicone volume card in the separate **Export** tab (`MoldStep.tsx`).
- **Clinical Disclaimer:** Preserve the *Research & Prototyping Use Only* notice; never claim FDA/CE clinical clearance.
