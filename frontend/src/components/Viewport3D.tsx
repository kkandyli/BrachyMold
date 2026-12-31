import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useThree } from '@react-three/fiber';
import {
  GizmoHelper,
  GizmoViewport,
  Html,
  OrbitControls,
  TransformControls,
} from '@react-three/drei';
import * as THREE from 'three';
import type { OrbitControls as OrbitControlsImpl } from 'three-stdlib';
import {
  Box,
  Eye,
  EyeOff,
  Layers,
  RotateCcw,
  Scissors,
  Tag,
} from 'lucide-react';
import { usePlannerStore, type LayerKey } from '../store/usePlannerStore';
import type { CatheterTrack, MeshPayload } from '../types/api';

interface SceneBounds {
  min: THREE.Vector3;
  max: THREE.Vector3;
  center: THREE.Vector3;
  radius: number;
}

function buildBufferGeometry(mesh: MeshPayload): THREE.BufferGeometry {
  const geom = new THREE.BufferGeometry();
  const positions = new Float32Array(mesh.vertices);
  geom.setAttribute('position', new THREE.BufferAttribute(positions, 3));

  if (mesh.faces.length > 0) {
    const vertexCount = mesh.vertices.length / 3;
    const indices =
      vertexCount > 65535 ? new Uint32Array(mesh.faces) : new Uint16Array(mesh.faces);
    geom.setIndex(new THREE.BufferAttribute(indices, 1));
  }

  if (mesh.normals && mesh.normals.length === mesh.vertices.length && mesh.normals.length > 0) {
    geom.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(mesh.normals), 3));
  } else {
    geom.computeVertexNormals();
  }

  geom.computeBoundingBox();
  geom.computeBoundingSphere();
  return geom;
}

function computeSceneBounds(meshes: MeshPayload[]): SceneBounds {
  const min = new THREE.Vector3(Infinity, Infinity, Infinity);
  const max = new THREE.Vector3(-Infinity, -Infinity, -Infinity);
  let hasPoints = false;

  for (const m of meshes) {
    const v = m.vertices;
    for (let i = 0; i < v.length; i += 3) {
      const x = v[i];
      const y = v[i + 1];
      const z = v[i + 2];
      if (x < min.x) min.x = x;
      if (y < min.y) min.y = y;
      if (z < min.z) min.z = z;
      if (x > max.x) max.x = x;
      if (y > max.y) max.y = y;
      if (z > max.z) max.z = z;
      hasPoints = true;
    }
  }

  if (!hasPoints) {
    return {
      min: new THREE.Vector3(-50, -50, -50),
      max: new THREE.Vector3(50, 50, 50),
      center: new THREE.Vector3(0, 0, 0),
      radius: 80,
    };
  }

  const center = new THREE.Vector3().addVectors(min, max).multiplyScalar(0.5);
  const radius = Math.max(20, min.distanceTo(max) * 0.5);
  return { min, max, center, radius };
}

interface PayloadMeshProps {
  payload: MeshPayload;
  colorOverride?: string;
  opacity: number;
  visible: boolean;
  clipPlanes: THREE.Plane[];
  position?: [number, number, number];
  renderOrder?: number;
  roughness?: number;
  metalness?: number;
}

const PayloadMesh: React.FC<PayloadMeshProps> = ({
  payload,
  colorOverride,
  opacity,
  visible,
  clipPlanes,
  position = [0, 0, 0],
  renderOrder = 0,
  roughness = 0.45,
  metalness = 0.08,
}) => {
  const geometry = useMemo(() => buildBufferGeometry(payload), [payload]);

  useEffect(() => {
    return () => {
      geometry.dispose();
    };
  }, [geometry]);

  if (!visible || payload.vertices.length === 0) return null;

  const color = colorOverride || payload.color || '#0284c7';
  const transparent = opacity < 0.99;

  return (
    <mesh
      geometry={geometry}
      position={position}
      renderOrder={renderOrder}
      castShadow={!transparent}
      receiveShadow
    >
      <meshStandardMaterial
        color={color}
        transparent={transparent}
        opacity={opacity}
        roughness={roughness}
        metalness={metalness}
        side={THREE.DoubleSide}
        depthWrite={!transparent}
        clippingPlanes={clipPlanes}
        clipShadows
      />
    </mesh>
  );
};

interface DraggableControlPointProps {
  point: [number, number, number];
  radius: number;
  onDragStateChange: (dragging: boolean) => void;
  onDragCommit: (newPos: [number, number, number]) => void;
}

const DraggableControlPoint: React.FC<DraggableControlPointProps> = ({
  point,
  radius,
  onDragStateChange,
  onDragCommit,
}) => {
  const [targetMesh, setTargetMesh] = useState<THREE.Mesh | null>(null);
  const draggingRef = useRef(false);

  useEffect(() => {
    if (targetMesh && !draggingRef.current) {
      targetMesh.position.set(point[0], point[1], point[2]);
    }
  }, [targetMesh, point]);

  return (
    <>
      <mesh
        ref={setTargetMesh}
        onClick={(e) => e.stopPropagation()}
      >
        <sphereGeometry args={[radius * 1.15, 20, 20]} />
        <meshStandardMaterial
          color="#d97706"
          emissive="#b45309"
          emissiveIntensity={0.25}
          roughness={0.28}
        />
      </mesh>
      {targetMesh && (
        <TransformControls
          object={targetMesh}
          mode="translate"
          size={0.55}
          onMouseDown={() => {
            draggingRef.current = true;
            onDragStateChange(true);
          }}
          onMouseUp={() => {
            draggingRef.current = false;
            onDragStateChange(false);
            const p = targetMesh.position;
            onDragCommit([p.x, p.y, p.z]);
          }}
        />
      )}
    </>
  );
};

interface CatheterTrackMeshProps {
  track: CatheterTrack;
  catheterOdMm: number;
  isSelected: boolean;
  selectedControlPointIndex: number | null;
  opacity: number;
  showLabel: boolean;
  clipPlanes: THREE.Plane[];
  onSelectTrack: (trackId: string, cpIdx: number | null) => void;
  onDragStateChange: (dragging: boolean) => void;
  onCommitControlPoint: (
    track: CatheterTrack,
    cpIndex: number,
    newPos: [number, number, number]
  ) => void;
}

const CatheterTrackMesh: React.FC<CatheterTrackMeshProps> = ({
  track,
  catheterOdMm,
  isSelected,
  selectedControlPointIndex,
  opacity,
  showLabel,
  clipPlanes,
  onSelectTrack,
  onDragStateChange,
  onCommitControlPoint,
}) => {
  const radius = Math.max(0.6, catheterOdMm * 0.5);

  const { activeGeom, extGeom, entryPos, entryQuat, tipPos, warnPoints } = useMemo(() => {
    const buildTube = (pts: [number, number, number][], r: number) => {
      if (!pts || pts.length < 2) return null;
      const vecs = pts.map((p) => new THREE.Vector3(p[0], p[1], p[2]));
      const curve = new THREE.CatmullRomCurve3(vecs);
      const segs = Math.min(180, Math.max(24, vecs.length * 3));
      return new THREE.TubeGeometry(curve, segs, r, 12, false);
    };

    const aGeom = buildTube(track.points, radius);
    const eGeom = buildTube(track.extended_points, radius * 0.92);

    const ext = track.extended_points.length >= 2 ? track.extended_points : track.points;
    const startPt = ext[0] ?? [0, 0, 0];
    const nextPt = ext[1] ?? [startPt[0], startPt[1], startPt[2] + 1];
    const endPt = ext[ext.length - 1] ?? [0, 0, 0];

    const entryV = new THREE.Vector3(...startPt);
    const dir = new THREE.Vector3(
      nextPt[0] - startPt[0],
      nextPt[1] - startPt[1],
      nextPt[2] - startPt[2]
    );
    if (dir.lengthSq() < 1e-6) dir.set(0, 0, 1);
    else dir.normalize();

    const quat = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir);

    const highCurvPts: [number, number, number][] = [];
    if (track.bend_warning && track.high_curvature_indices?.length) {
      const step = Math.max(1, Math.floor(track.high_curvature_indices.length / 6));
      for (let i = 0; i < track.high_curvature_indices.length; i += step) {
        const idx = track.high_curvature_indices[i];
        if (track.points[idx]) highCurvPts.push(track.points[idx]);
      }
    }

    return {
      activeGeom: aGeom,
      extGeom: eGeom,
      entryPos: entryV,
      entryQuat: quat,
      tipPos: new THREE.Vector3(...endPt),
      warnPoints: highCurvPts,
    };
  }, [track, radius]);

  useEffect(() => {
    return () => {
      activeGeom?.dispose();
      extGeom?.dispose();
    };
  }, [activeGeom, extGeom]);

  const activeColor = track.bend_warning
    ? '#dc2626'
    : isSelected
      ? '#d97706'
      : '#1d4ed8';

  const cpRadius = Math.max(1.7, radius * 1.45);

  return (
    <group>
      {/* Extended guide sleeve (brushed surgical steel, translucent) */}
      {extGeom && (
        <mesh
          geometry={extGeom}
          onClick={(e) => {
            e.stopPropagation();
            onSelectTrack(track.id, Math.floor(track.control_points.length / 2));
          }}
        >
          <meshStandardMaterial
            color={track.bend_warning ? '#dc2626' : '#64748b'}
            transparent
            opacity={0.34 * opacity}
            roughness={0.42}
            metalness={0.22}
            depthWrite={false}
            clippingPlanes={clipPlanes}
          />
        </mesh>
      )}

      {/* Active inside-bolus catheter tube (solid) */}
      {activeGeom && (
        <mesh
          geometry={activeGeom}
          onClick={(e) => {
            e.stopPropagation();
            onSelectTrack(track.id, Math.floor(track.control_points.length / 2));
          }}
        >
          <meshStandardMaterial
            color={activeColor}
            emissive={isSelected ? activeColor : '#000000'}
            emissiveIntensity={isSelected ? 0.2 : 0}
            transparent={opacity < 0.99}
            opacity={opacity}
            roughness={0.32}
            metalness={0.12}
            clippingPlanes={clipPlanes}
          />
        </mesh>
      )}

      {/* Clinical Emerald Cone at Entry End */}
      <mesh
        position={[entryPos.x, entryPos.y, entryPos.z]}
        quaternion={entryQuat}
        onClick={(e) => {
          e.stopPropagation();
          onSelectTrack(track.id, 0);
        }}
      >
        <coneGeometry args={[radius * 1.75, radius * 3.8, 16]} />
        <meshStandardMaterial
          color="#15803d"
          emissive="#166534"
          emissiveIntensity={0.12}
          roughness={0.35}
        />
      </mesh>

      {/* Neutral Tip Sphere at Distal End */}
      <mesh position={[tipPos.x, tipPos.y, tipPos.z]}>
        <sphereGeometry args={[radius * 1.25, 14, 14]} />
        <meshStandardMaterial color="#475569" roughness={0.38} metalness={0.18} />
      </mesh>

      {/* High curvature warning dots */}
      {warnPoints.map((pt, idx) => (
        <mesh key={idx} position={[pt[0], pt[1], pt[2]]}>
          <sphereGeometry args={[radius * 1.55, 12, 12]} />
          <meshStandardMaterial
            color="#dc2626"
            emissive="#b91c1c"
            emissiveIntensity={0.3}
            transparent
            opacity={0.9}
          />
        </mesh>
      ))}

      {/* Channel Number HTML Badge */}
      {showLabel && (
        <Html
          position={[entryPos.x, entryPos.y, entryPos.z]}
          center
          distanceFactor={260}
          style={{ pointerEvents: 'none' }}
        >
          <div
            className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold border shadow-sm whitespace-nowrap select-none ${
              track.bend_warning
                ? 'bg-red-600 text-white border-red-700'
                : isSelected
                  ? 'bg-blue-700 text-white border-blue-800'
                  : 'bg-white/95 text-slate-900 border-slate-300'
            }`}
          >
            #{track.channel_number}
          </div>
        </Html>
      )}

      {/* Draggable Control Point Spheres when Track is Selected */}
      {isSelected &&
        track.control_points.map((cp, idx) => {
          const isCpActive = selectedControlPointIndex === idx;
          if (isCpActive) {
            return (
              <DraggableControlPoint
                key={`${track.id}-cp-${idx}`}
                point={cp}
                radius={cpRadius}
                onDragStateChange={onDragStateChange}
                onDragCommit={(pos) => onCommitControlPoint(track, idx, pos)}
              />
            );
          }
          return (
            <mesh
              key={`${track.id}-cp-${idx}`}
              position={[cp[0], cp[1], cp[2]]}
              onClick={(e) => {
                e.stopPropagation();
                onSelectTrack(track.id, idx);
              }}
            >
              <sphereGeometry args={[cpRadius, 16, 16]} />
              <meshStandardMaterial
                color="#1d4ed8"
                emissive="#1e40af"
                emissiveIntensity={0.18}
                roughness={0.28}
              />
            </mesh>
          );
        })}
    </group>
  );
};

interface CameraRigProps {
  bounds: SceneBounds;
  resetSignal: string;
  orbitRef: React.RefObject<OrbitControlsImpl | null>;
}

const CameraRig: React.FC<CameraRigProps> = ({ bounds, resetSignal, orbitRef }) => {
  const { camera } = useThree();

  useEffect(() => {
    const { center, radius } = bounds;
    const dist = Math.max(95, radius * 2.55);
    camera.up.set(0, 0, 1);
    camera.position.set(
      center.x + dist * 0.58,
      center.y - dist * 0.78,
      center.z + dist * 0.48
    );
    camera.lookAt(center);
    camera.updateProjectionMatrix();

    if (orbitRef.current) {
      orbitRef.current.target.copy(center);
      orbitRef.current.update();
    }
  }, [bounds, resetSignal, camera, orbitRef]);

  return null;
};

interface SceneContentProps {
  bounds: SceneBounds;
  resetSignal: string;
}

const SceneContent: React.FC<SceneContentProps> = ({ bounds, resetSignal }) => {
  const study = usePlannerStore((s) => s.study);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const tubingResult = usePlannerStore((s) => s.tubingResult);
  const tubingParams = usePlannerStore((s) => s.tubingParams);
  const moldResult = usePlannerStore((s) => s.moldResult);
  const explodeDistanceMm = usePlannerStore((s) => s.explodeDistanceMm);
  const layers = usePlannerStore((s) => s.layers);
  const showTrackLabels = usePlannerStore((s) => s.showTrackLabels);
  const clipping = usePlannerStore((s) => s.clipping);
  const selectedTrackId = usePlannerStore((s) => s.selectedTrackId);
  const selectedControlPointIndex = usePlannerStore((s) => s.selectedControlPointIndex);
  const selectTrack = usePlannerStore((s) => s.selectTrack);
  const updateTrackControlPoints = usePlannerStore((s) => s.updateTrackControlPoints);

  const orbitRef = useRef<OrbitControlsImpl | null>(null);
  const [isDraggingCp, setIsDraggingCp] = useState(false);

  // Build clipping plane from normalized slider position across bounds
  const clipPlane = useMemo(() => new THREE.Plane(new THREE.Vector3(0, 0, -1), 0), []);
  useEffect(() => {
    const sign = clipping.flip ? 1 : -1;
    if (clipping.axis === 'x') {
      const coord = THREE.MathUtils.lerp(bounds.min.x, bounds.max.x, clipping.position);
      clipPlane.set(new THREE.Vector3(sign, 0, 0), -sign * coord);
    } else if (clipping.axis === 'y') {
      const coord = THREE.MathUtils.lerp(bounds.min.y, bounds.max.y, clipping.position);
      clipPlane.set(new THREE.Vector3(0, sign, 0), -sign * coord);
    } else {
      const coord = THREE.MathUtils.lerp(bounds.min.z, bounds.max.z, clipping.position);
      clipPlane.set(new THREE.Vector3(0, 0, sign), -sign * coord);
    }
  }, [clipPlane, clipping, bounds]);

  const clipPlanes = useMemo(
    () => (clipping.enabled ? [clipPlane] : []),
    [clipping.enabled, clipPlane]
  );

  const explodeVec = useMemo<[number, number, number]>(() => {
    if (!moldResult) return [0, 0, 1];
    const [ex, ey, ez] = moldResult.explode_direction;
    const len = Math.hypot(ex, ey, ez);
    if (len < 1e-6) return [0, 0, 1];
    return [ex / len, ey / len, ez / len];
  }, [moldResult]);

  const coreEntryVec = useMemo<[number, number, number]>(() => {
    if (!moldResult?.core_entry_explode_direction) return [-1, 0, 0];
    const [ex, ey, ez] = moldResult.core_entry_explode_direction;
    const len = Math.hypot(ex, ey, ez);
    if (len < 1e-6) return [-1, 0, 0];
    return [ex / len, ey / len, ez / len];
  }, [moldResult]);

  const coreExitVec = useMemo<[number, number, number]>(() => {
    if (!moldResult?.core_exit_explode_direction) return [1, 0, 0];
    const [ex, ey, ez] = moldResult.core_exit_explode_direction;
    const len = Math.hypot(ex, ey, ez);
    if (len < 1e-6) return [1, 0, 0];
    return [ex / len, ey / len, ez / len];
  }, [moldResult]);

  const partAOffset: [number, number, number] = [
    -explodeDistanceMm * 0.5 * explodeVec[0],
    -explodeDistanceMm * 0.5 * explodeVec[1],
    -explodeDistanceMm * 0.5 * explodeVec[2],
  ];
  const partBOffset: [number, number, number] = [
    explodeDistanceMm * 0.5 * explodeVec[0],
    explodeDistanceMm * 0.5 * explodeVec[1],
    explodeDistanceMm * 0.5 * explodeVec[2],
  ];
  const coresEntryOffset: [number, number, number] = [
    explodeDistanceMm * 0.65 * coreEntryVec[0],
    explodeDistanceMm * 0.65 * coreEntryVec[1],
    explodeDistanceMm * 0.65 * coreEntryVec[2],
  ];
  const coresExitOffset: [number, number, number] = [
    explodeDistanceMm * 0.65 * coreExitVec[0],
    explodeDistanceMm * 0.65 * coreExitVec[1],
    explodeDistanceMm * 0.65 * coreExitVec[2],
  ];

  const handleCommitCp = (
    track: CatheterTrack,
    cpIndex: number,
    newPos: [number, number, number]
  ) => {
    const updated = track.control_points.map((pt, idx) =>
      idx === cpIndex ? newPos : pt
    ) as [number, number, number][];
    void updateTrackControlPoints(track.id, updated);
  };

  // Resolve structure meshes by role
  const bodyMesh =
    study && study.roles.body_roi ? study.structure_meshes[study.roles.body_roi] : null;
  const targetMesh =
    study && study.roles.target_roi ? study.structure_meshes[study.roles.target_roi] : null;
  const oarMeshes = study
    ? study.roles.oar_rois
        .map((name) => study.structure_meshes[name])
        .filter((m): m is MeshPayload => Boolean(m))
    : [];

  const positiveBolusMesh = moldResult?.positive_bolus ?? bolusResult?.mesh ?? null;

  return (
    <>
      <color attach="background" args={['#e8edf2']} />

      {/* Calibrated 3-point clinical studio lighting */}
      <ambientLight intensity={0.65} />
      <hemisphereLight args={['#ffffff', '#cbd5e1', 0.6]} />
      <directionalLight position={[180, -220, 240]} intensity={1.1} />
      <directionalLight position={[-180, 180, -140]} intensity={0.5} />

      <CameraRig bounds={bounds} resetSignal={resetSignal} orbitRef={orbitRef} />

      <OrbitControls
        ref={orbitRef}
        makeDefault
        enabled={!isDraggingCp}
        enableDamping
        dampingFactor={0.08}
        rotateSpeed={0.85}
        zoomSpeed={1.1}
        panSpeed={0.9}
      />

      {/* Crisp light engineering reference grid below the anatomy */}
      <gridHelper
        args={[Math.max(240, Math.round(bounds.radius * 4)), 24, '#cbd5e1', '#dde3ea']}
        position={[bounds.center.x, bounds.center.y, bounds.min.z - 8]}
        rotation={[Math.PI / 2, 0, 0]}
      />

      {/* Body Surface Mesh */}
      {bodyMesh && (
        <PayloadMesh
          payload={bodyMesh}
          colorOverride="#d8c3b0"
          opacity={layers.body.opacity}
          visible={layers.body.visible}
          clipPlanes={clipPlanes}
          renderOrder={1}
          roughness={0.72}
          metalness={0.04}
        />
      )}

      {/* Target (CTV/PTV) Mesh */}
      {targetMesh && (
        <PayloadMesh
          payload={targetMesh}
          colorOverride="#dc2626"
          opacity={layers.target.opacity}
          visible={layers.target.visible}
          clipPlanes={clipPlanes}
          renderOrder={2}
          roughness={0.45}
          metalness={0.06}
        />
      )}

      {/* OAR Meshes */}
      {oarMeshes.map((oar) => (
        <PayloadMesh
          key={oar.name}
          payload={oar}
          colorOverride="#d97706"
          opacity={layers.oars.opacity}
          visible={layers.oars.visible}
          clipPlanes={clipPlanes}
          renderOrder={2}
          roughness={0.5}
          metalness={0.06}
        />
      ))}

      {/* Positive Silicone Bolus Mesh */}
      {positiveBolusMesh && (
        <PayloadMesh
          payload={positiveBolusMesh}
          colorOverride="#0284c7"
          opacity={layers.bolus.opacity}
          visible={layers.bolus.visible}
          clipPlanes={clipPlanes}
          renderOrder={3}
          roughness={0.3}
          metalness={0.04}
        />
      )}

      {/* Negative Mold Part A (Patient-Side Base, Matte Steel-Blue CAD Resin) */}
      {moldResult?.part_a && (
        <PayloadMesh
          payload={moldResult.part_a}
          colorOverride="#3b6e8c"
          opacity={layers.partA.opacity}
          visible={layers.partA.visible}
          clipPlanes={clipPlanes}
          position={partAOffset}
          renderOrder={4}
          roughness={0.48}
          metalness={0.08}
        />
      )}

      {/* Negative Mold Part B (Outer-Side Lid, Matte Warm Stone / PEEK Resin) */}
      {moldResult?.part_b && (
        <PayloadMesh
          payload={moldResult.part_b}
          colorOverride="#9e8b78"
          opacity={layers.partB.opacity}
          visible={layers.partB.visible}
          clipPlanes={clipPlanes}
          position={partBOffset}
          renderOrder={4}
          roughness={0.52}
          metalness={0.06}
        />
      )}

      {/* Apex-Split PLA Tubing Cores — Entry Side (Emerald PLA) */}
      {moldResult?.tubing_cores_entry && (
        <PayloadMesh
          payload={moldResult.tubing_cores_entry}
          colorOverride="#059669"
          opacity={layers.coresEntry.opacity}
          visible={layers.coresEntry.visible}
          clipPlanes={clipPlanes}
          position={coresEntryOffset}
          renderOrder={5}
          roughness={0.35}
          metalness={0.08}
        />
      )}

      {/* Apex-Split PLA Tubing Cores — Exit Side (Amber PLA) */}
      {moldResult?.tubing_cores_exit && (
        <PayloadMesh
          payload={moldResult.tubing_cores_exit}
          colorOverride="#d97706"
          opacity={layers.coresExit.opacity}
          visible={layers.coresExit.visible}
          clipPlanes={clipPlanes}
          position={coresExitOffset}
          renderOrder={5}
          roughness={0.35}
          metalness={0.08}
        />
      )}

      {/* Catheter Tracks */}
      {layers.tracks.visible &&
        tubingResult?.tracks.map((track) => (
          <CatheterTrackMesh
            key={track.id}
            track={track}
            catheterOdMm={tubingParams.catheter_od_mm}
            isSelected={selectedTrackId === track.id}
            selectedControlPointIndex={
              selectedTrackId === track.id ? selectedControlPointIndex : null
            }
            opacity={layers.tracks.opacity}
            showLabel={showTrackLabels}
            clipPlanes={clipPlanes}
            onSelectTrack={(id, cpIdx) => selectTrack(id, cpIdx)}
            onDragStateChange={setIsDraggingCp}
            onCommitControlPoint={handleCommitCp}
          />
        ))}

      {/* Orientation Gizmo */}
      <GizmoHelper alignment="bottom-right" margin={[58, 58]}>
        <GizmoViewport
          axisColors={['#dc2626', '#15803d', '#1d4ed8']}
          labelColor="#ffffff"
          labels={['L', 'P', 'S']}
        />
      </GizmoHelper>
    </>
  );
};

const LAYER_META: { key: LayerKey; label: string; swatch: string }[] = [
  { key: 'body', label: 'Body Surface', swatch: '#D8C3B0' },
  { key: 'target', label: 'Target (CTV)', swatch: '#DC2626' },
  { key: 'oars', label: 'OAR Structures', swatch: '#D97706' },
  { key: 'bolus', label: 'Positive Bolus', swatch: '#0284C7' },
  { key: 'tracks', label: 'Catheter Tracks', swatch: '#1D4ED8' },
  { key: 'partA', label: 'Mold Part A (Base)', swatch: '#3B6E8C' },
  { key: 'partB', label: 'Mold Part B (Lid)', swatch: '#9E8B78' },
  { key: 'coresEntry', label: 'PLA Cores (Entry)', swatch: '#059669' },
  { key: 'coresExit', label: 'PLA Cores (Exit)', swatch: '#D97706' },
];

export const Viewport3D: React.FC = () => {
  const study = usePlannerStore((s) => s.study);
  const bolusResult = usePlannerStore((s) => s.bolusResult);
  const moldResult = usePlannerStore((s) => s.moldResult);
  const layers = usePlannerStore((s) => s.layers);
  const showTrackLabels = usePlannerStore((s) => s.showTrackLabels);
  const clipping = usePlannerStore((s) => s.clipping);
  const cameraResetCounter = usePlannerStore((s) => s.cameraResetCounter);
  const selectedTrackId = usePlannerStore((s) => s.selectedTrackId);
  const explodeDistanceMm = usePlannerStore((s) => s.explodeDistanceMm);

  const setLayerVisible = usePlannerStore((s) => s.setLayerVisible);
  const setLayerOpacity = usePlannerStore((s) => s.setLayerOpacity);
  const setShowTrackLabels = usePlannerStore((s) => s.setShowTrackLabels);
  const setClipping = usePlannerStore((s) => s.setClipping);
  const triggerCameraReset = usePlannerStore((s) => s.triggerCameraReset);
  const selectTrack = usePlannerStore((s) => s.selectTrack);

  const [openPopover, setOpenPopover] = useState<'none' | 'layers' | 'clip'>('none');

  const bounds = useMemo(() => {
    const meshes: MeshPayload[] = [];
    if (study) {
      Object.values(study.structure_meshes).forEach((m) => meshes.push(m));
    }
    if (bolusResult?.mesh) meshes.push(bolusResult.mesh);
    if (moldResult?.part_a) meshes.push(moldResult.part_a);
    if (moldResult?.part_b) meshes.push(moldResult.part_b);
    if (moldResult?.tubing_cores_entry) meshes.push(moldResult.tubing_cores_entry);
    if (moldResult?.tubing_cores_exit) meshes.push(moldResult.tubing_cores_exit);
    return computeSceneBounds(meshes);
  }, [study, bolusResult, moldResult]);

  const resetSignal = `${study?.session_id ?? 'empty'}-${cameraResetCounter}`;

  return (
    <div className="relative w-full h-full bg-[#e8edf2] overflow-hidden select-none">
      {/* Top-Left Floating Controls */}
      <div className="absolute top-3 left-3 z-20 flex flex-col items-start gap-2">
        <div className="flex items-center gap-1 bg-white/95 backdrop-blur border border-slate-300/90 text-slate-700 rounded-md p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setOpenPopover((p) => (p === 'layers' ? 'none' : 'layers'))}
            className={`flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium transition-colors ${
              openPopover === 'layers'
                ? 'bg-blue-50 text-blue-700 border border-blue-200'
                : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900 border border-transparent'
            }`}
          >
            <Layers
              className={`w-3.5 h-3.5 ${
                openPopover === 'layers' ? 'text-blue-700' : 'text-slate-500'
              }`}
            />
            <span>Layers</span>
          </button>

          <button
            type="button"
            onClick={() => setOpenPopover((p) => (p === 'clip' ? 'none' : 'clip'))}
            className={`flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium transition-colors ${
              openPopover === 'clip' || clipping.enabled
                ? 'bg-blue-50 text-blue-700 border border-blue-200'
                : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900 border border-transparent'
            }`}
          >
            <Scissors
              className={`w-3.5 h-3.5 ${
                openPopover === 'clip' || clipping.enabled ? 'text-blue-700' : 'text-slate-500'
              }`}
            />
            <span>Clip</span>
          </button>

          <button
            type="button"
            onClick={triggerCameraReset}
            title="Reset & Auto-Center Camera"
            className="flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium text-slate-700 hover:bg-slate-100 hover:text-slate-900 border border-transparent transition-colors"
          >
            <RotateCcw className="w-3.5 h-3.5 text-slate-500" />
            <span className="hidden sm:inline">Reset</span>
          </button>
        </div>

        {/* Layers Popover */}
        {openPopover === 'layers' && (
          <div className="w-64 bg-white/[0.98] backdrop-blur border border-slate-200 rounded-lg p-3 shadow-xl text-slate-800 space-y-2.5">
            <div className="flex items-center justify-between border-b border-slate-200 pb-1.5">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                Scene Layers &amp; Opacity
              </span>
              <button
                type="button"
                onClick={() => setShowTrackLabels(!showTrackLabels)}
                title="Toggle Channel # Badges"
                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium border transition-colors ${
                  showTrackLabels
                    ? 'bg-blue-50 border-blue-200 text-blue-700'
                    : 'bg-slate-50 border-slate-200 text-slate-500 hover:text-slate-700'
                }`}
              >
                <Tag className="w-2.5 h-2.5" />
                <span>Labels</span>
              </button>
            </div>
            <div className="space-y-2">
              {LAYER_META.map((item) => {
                const cfg = layers[item.key];
                return (
                  <div key={item.key} className="space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => setLayerVisible(item.key, !cfg.visible)}
                        className="flex items-center gap-2 text-xs text-slate-800 hover:text-slate-950 min-w-0"
                      >
                        {cfg.visible ? (
                          <Eye className="w-3.5 h-3.5 text-blue-700 shrink-0" />
                        ) : (
                          <EyeOff className="w-3.5 h-3.5 text-slate-300 shrink-0" />
                        )}
                        <span
                          className="w-2.5 h-2.5 rounded-sm shrink-0 ring-1 ring-black/10"
                          style={{ backgroundColor: item.swatch }}
                        />
                        <span className={cfg.visible ? 'truncate font-medium' : 'truncate text-slate-400'}>
                          {item.label}
                        </span>
                      </button>
                      <span className="text-[10px] font-mono text-slate-500 w-8 text-right">
                        {Math.round(cfg.opacity * 100)}%
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0.05}
                      max={1}
                      step={0.05}
                      value={cfg.opacity}
                      disabled={!cfg.visible}
                      onChange={(e) => setLayerOpacity(item.key, parseFloat(e.target.value))}
                      className="clinical-slider w-full disabled:opacity-35"
                    />
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* 3D Clipping Plane Popover */}
        {openPopover === 'clip' && (
          <div className="w-64 bg-white/[0.98] backdrop-blur border border-slate-200 rounded-lg p-3 shadow-xl text-slate-800 space-y-3">
            <div className="flex items-center justify-between border-b border-slate-200 pb-1.5">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                3D Clipping Plane
              </span>
              <label className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={clipping.enabled}
                  onChange={(e) => setClipping({ enabled: e.target.checked })}
                  className="rounded border-slate-300 text-blue-700 accent-blue-700"
                />
                <span>Active</span>
              </label>
            </div>

            <div className="grid grid-cols-3 gap-1">
              {(['x', 'y', 'z'] as const).map((axis) => (
                <button
                  key={axis}
                  type="button"
                  onClick={() => setClipping({ axis, enabled: true })}
                  className={`py-1 rounded text-xs font-mono uppercase border transition-colors ${
                    clipping.axis === axis
                      ? 'bg-blue-50 border-blue-200 text-blue-700 font-semibold'
                      : 'bg-slate-50 border-slate-200 text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`}
                >
                  {axis}-Axis
                </button>
              ))}
            </div>

            <div className="space-y-1">
              <div className="flex items-center justify-between text-[11px] text-slate-600">
                <span>Slice Offset</span>
                <span className="font-mono font-semibold text-blue-700">
                  {Math.round(clipping.position * 100)}%
                </span>
              </div>
              <input
                type="range"
                min={0.02}
                max={0.98}
                step={0.01}
                value={clipping.position}
                onChange={(e) =>
                  setClipping({ position: parseFloat(e.target.value), enabled: true })
                }
                className="clinical-slider w-full"
              />
            </div>

            <button
              type="button"
              onClick={() => setClipping({ flip: !clipping.flip })}
              className="w-full py-1.5 rounded-md bg-slate-50 hover:bg-slate-100 border border-slate-300 text-xs text-slate-700 font-medium transition-colors"
            >
              Flip Clip Direction
            </button>
          </div>
        )}
      </div>

      {/* Top-Right Status Badges */}
      <div className="absolute top-3 right-3 z-10 flex flex-col items-end gap-1.5 pointer-events-none">
        {moldResult && explodeDistanceMm > 0 && (
          <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-white/95 border border-slate-300 text-slate-800 text-[11px] font-mono shadow-sm">
            <span className="w-2 h-2 rounded-full bg-blue-700 shrink-0" />
            <span>Exploded View: +{explodeDistanceMm.toFixed(0)} mm</span>
          </div>
        )}
      </div>

      {/* Bottom-Left Track Edit Hint */}
      {selectedTrackId && (
        <div className="absolute bottom-3 left-3 z-10 flex items-center gap-2 px-2.5 py-1 rounded-md bg-amber-50/95 border border-amber-300 text-amber-900 text-[11px] shadow-sm">
          <span>Drag gizmo to edit track · Click sphere to switch CP</span>
          <button
            type="button"
            onClick={() => selectTrack(null, null)}
            className="text-amber-800 hover:text-amber-950 underline font-semibold"
          >
            Done
          </button>
        </div>
      )}

      {/* Empty State Overlay */}
      {!study && (
        <div className="absolute inset-0 z-10 flex items-center justify-center pointer-events-none">
          <div className="bg-white/95 border border-slate-200 rounded-xl px-6 py-5 text-center max-w-sm shadow-md text-slate-900">
            <Box className="w-8 h-8 text-blue-700 mx-auto mb-2" />
            <h3 className="text-sm font-semibold text-slate-900">3D Brachytherapy CAD Viewport</h3>
            <p className="text-xs text-slate-600 mt-1 leading-relaxed">
              Upload a CT + RTSTRUCT DICOM study in Step 1 to begin surface mold and catheter track
              planning.
            </p>
          </div>
        </div>
      )}

      {/* Three.js Canvas */}
      <Canvas
        camera={{ fov: 40, near: 0.5, far: 4000, up: [0, 0, 1] }}
        gl={{ antialias: true, localClippingEnabled: true }}
        onPointerMissed={() => selectTrack(null, null)}
      >
        <SceneContent bounds={bounds} resetSignal={resetSignal} />
      </Canvas>
    </div>
  );
};
