![BrachyMold](docs/banner.svg)

BrachyMold is a local web application for designing custom HDR surface brachytherapy applicators from planning CT and RTSTRUCT DICOM files. Everything runs on your own machine (no cloud uploads).

Given a CT and target contour, it builds a conformal surface bolus, routes curved surface-following catheter channels, and exports 3D-printable STL/3MF files for either:

- **Ecoflex silicone casting with real 6F flexible catheters** (two-part split negative mold with catheter guide grooves, loose alignment nubs, pour spout, and air vents)
- **Direct PLA / rigid 3D printing** (positive bolus mesh with hollow catheter tunnels already cut through it)

> *Research and prototyping use only. Not clinically cleared; all fabricated applicators and catheter geometries require institutional medical physics QA and TPS verification before clinical use.*

![Split 3D and 2D CT MPR view with curved 6F catheter tracks on a RANDO head and neck phantom nasal target](docs/screenshots/hero-split-tubing-mpr.png)

## Workflow

### 1. Load planning CT and RTSTRUCT
Drop in a whole DICOM folder or `.zip` archive. Inspect the study in synchronized 3D and 2D MPR views (axial, sagittal, coronal) with window/level presets, zoom/pan, and `Body` / `Target` / `OAR` role assignment. If no `Body` contour is present in the RTSTRUCT, BrachyMold segments it automatically while excluding the CT couch.

![Step 1: DICOM CT import and synchronized 3D and axial MPR views](docs/screenshots/data-import-mpr.png)

### 2. Generate and refine the bolus
Generate a uniform conformal bolus over the target projection (or import an existing `Eclipse_Bolus` ROI). You can touch up the bolus directly on any 2D CT slice using the Paint / Erase brush (2D single-slice or 3D sphere, auto-clipped outside the body surface, with undo/redo).

![Step 2: Conformal bolus with interactive 2D MPR brush editor](docs/screenshots/bolus-brush-mpr.png)

### 3. Plan curved catheter tracks
Create surface-conforming tracks at your chosen spacing, skin standoff depth, and direction angle. Click any channel in 3D to drag control points, add/delete/flip tracks, and check per-channel minimum bend radius ($R_{\min}$) before fabrication.

### 4. Export casting mold or direct-print PLA bolus
Generate the split negative casting mold (**Part A Base** + **Part B Lid**) with adjustable 6F catheter groove clearance (`+0.3 / +0.6 / +1.0 mm` presets for FDM tolerances) and inspect fit using the Exploded View slider. The Export tab provides individual `.STL` files (including `positive_bolus.stl` if you want to print the PLA applicator directly without silicone casting), a multi-body `.3MF`, a `.ZIP` bundle, and the estimated Ecoflex silicone mix volume (+15% reserve).

![Step 4: Exploded 3D view of the two-part silicone casting mold](docs/screenshots/negative-mold-exploded.png)

Progress auto-saves locally across refreshes, and sessions can be exported or shared as standalone `.bmold` files from the top bar.

## Running locally

### macOS / Linux
```bash
git clone https://github.com/kkandyli/BrachyMold.git
cd BrachyMold
./start.sh
```
Open `http://127.0.0.1:5173`.

### Windows (PowerShell)
Terminal 1 (backend):
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Terminal 2 (frontend):
```powershell
cd frontend
npm install
npm run dev
```
Open `http://127.0.0.1:5173`.

## Sample CT data

The screenshots above use a real GE LightSpeed RT16 CT scan of an **Alderson RANDO anthropomorphic head & neck phantom** (from Kingston General Hospital via [SlicerRtData](https://github.com/SlicerRt/SlicerRtData/tree/master/eclipse-8.1.20-phantom-ent)) with a superficial 4.5 mm nasal-ala skin target (`CTV_Nasal_Ala`) and bilateral orbit/lens OARs. You can download the ready-to-upload `.zip` from the [`v1.0.0` release](https://github.com/kkandyli/BrachyMold/releases/tag/v1.0.0) or see [sample_data/ATTRIBUTION.md](sample_data/ATTRIBUTION.md) for details.

## Development & License

- Technical architecture, coordinate conventions, and test commands live in [AGENTS.md](AGENTS.md).
- Source code is licensed under the [MIT License](LICENSE).
