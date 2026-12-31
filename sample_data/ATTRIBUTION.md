# Sample DICOM Dataset Attribution

## Demo Dataset (Head & Neck Nasal Surface Brachytherapy)
- **File:** `rando_hn_nasal_surface_demo.zip` (~13.9 MB, attached to the GitHub `v1.0.0` release)
- **Base CT & OAR Structures:** Alderson **RANDO** anthropomorphic head & neck phantom scanned on a GE LightSpeed RT16 (84 axial CT slices, `Z = 37.0 mm` to `244.5 mm`, `1.07 × 1.07 × 2.50 mm` spacing) with Eclipse RTSTRUCT contours (`BODY`, `Orbit - left`, `Orbit - right`, `Lens - left`, `Lens - right`), sourced from the public **SlicerRT / SlicerRtData** test repository (`eclipse-8.1.20-phantom-ent/Original`).
  - Original CT & Eclipse data provided by **Kingston General Hospital — Cancer Centre of Southeastern Ontario** via [SlicerRt/SlicerRtData](https://github.com/SlicerRt/SlicerRtData/tree/master/eclipse-8.1.20-phantom-ent).
- **Added Surface Target Contour:** A synthetic 4.5 mm deep superficial skin target (`CTV_Nasal_Ala`, ~3.9 cc) placed over the right nasal ala and sidewall to demonstrate a clinically representative HDR surface mold brachytherapy workflow.
- **Privacy:** Physical anthropomorphic radiotherapy phantom (no living human subject / zero PHI).

## How to Use in BrachyMold
1. Download `rando_hn_nasal_surface_demo.zip` from the `v1.0.0` GitHub Release.
2. Open BrachyMold Step 1 and drag and drop the `.zip` onto the upload zone (or click **Files / .ZIP**).
3. BrachyMold automatically assigns `BODY`, `CTV_Nasal_Ala`, and the bilateral orbit/lens OARs.
