import React, { useCallback, useRef } from 'react';

interface AngleDialProps {
  value: number;
  disabled?: boolean;
  onChange: (angleDeg: number) => void;
}

const PRESETS = [0, 45, 90, 135];

export const AngleDial: React.FC<AngleDialProps> = ({ value, disabled = false, onChange }) => {
  const svgRef = useRef<SVGSVGElement | null>(null);

  const updateFromPointer = useCallback(
    (clientX: number, clientY: number) => {
      if (disabled || !svgRef.current) return;
      const rect = svgRef.current.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const dx = clientX - cx;
      const dy = clientY - cy;
      let deg = (Math.atan2(dy, dx) * 180) / Math.PI + 90;
      if (deg < 0) deg += 360;
      onChange(Math.round(deg) % 360);
    },
    [disabled, onChange]
  );

  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (disabled) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    updateFromPointer(e.clientX, e.clientY);
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (disabled || e.buttons !== 1) return;
    updateFromPointer(e.clientX, e.clientY);
  };

  const rad = ((value - 90) * Math.PI) / 180;
  const cx = 44;
  const cy = 44;
  const r = 33;
  const hx = cx + r * Math.cos(rad);
  const hy = cy + r * Math.sin(rad);
  const oppX = cx - (r - 9) * Math.cos(rad);
  const oppY = cy - (r - 9) * Math.sin(rad);

  // Parallel guide lines perpendicular to handle to depict track orientation
  const perpX = -Math.sin(rad);
  const perpY = Math.cos(rad);

  // Directional vector arrowhead along rad
  const tipX = cx + (r - 6) * Math.cos(rad);
  const tipY = cy + (r - 6) * Math.sin(rad);
  const shaftEndX = cx + (r - 12) * Math.cos(rad);
  const shaftEndY = cy + (r - 12) * Math.sin(rad);
  const wing1X = shaftEndX + perpX * 4;
  const wing1Y = shaftEndY + perpY * 4;
  const wing2X = shaftEndX - perpX * 4;
  const wing2Y = shaftEndY - perpY * 4;

  return (
    <div className="bg-slate-50 border border-slate-300 rounded-md p-2.5 space-y-2.5">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-slate-700">Direction Angle</span>
        <div className="flex items-center gap-0.5 bg-white border border-slate-300 rounded px-1.5 py-0.5 focus-within:border-blue-600 focus-within:ring-1 focus-within:ring-blue-600/20">
          <input
            type="number"
            min={0}
            max={360}
            step={1}
            disabled={disabled}
            value={Math.round(value)}
            onChange={(e) => {
              const v = parseFloat(e.target.value);
              if (!Number.isNaN(v)) {
                onChange(((v % 360) + 360) % 360);
              }
            }}
            className="no-spinner w-10 bg-transparent text-right text-xs font-mono font-medium tabular-nums text-slate-900 focus:outline-none"
          />
          <span className="text-[11px] font-mono text-slate-500">°</span>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <svg
          ref={svgRef}
          viewBox="0 0 88 88"
          className={`w-[84px] h-[84px] shrink-0 select-none ${disabled ? 'opacity-40' : 'cursor-pointer'}`}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
        >
          {/* Outer dial ring */}
          <circle
            cx={cx}
            cy={cy}
            r={r}
            fill="#ffffff"
            stroke="#cbd5e1"
            strokeWidth={1.5}
          />
          {/* Subtle inner reference crosshairs */}
          <line x1={cx - r + 7} y1={cy} x2={cx + r - 7} y2={cy} stroke="#e2e8f0" strokeWidth={0.8} />
          <line x1={cx} y1={cy - r + 7} x2={cx} y2={cy + r - 7} stroke="#e2e8f0" strokeWidth={0.8} />
          {/* Protractor degree ticks (every 15°) */}
          {Array.from({ length: 24 }, (_, i) => i * 15).map((tick) => {
            const tr = ((tick - 90) * Math.PI) / 180;
            const isCardinal = tick % 90 === 0;
            const isOrdinal = tick % 45 === 0 && !isCardinal;
            const inner = isCardinal ? r - 6 : isOrdinal ? r - 4.5 : r - 2.5;
            return (
              <line
                key={tick}
                x1={cx + inner * Math.cos(tr)}
                y1={cy + inner * Math.sin(tr)}
                x2={cx + r * Math.cos(tr)}
                y2={cy + r * Math.sin(tr)}
                stroke={isCardinal ? '#475569' : isOrdinal ? '#94a3b8' : '#cbd5e1'}
                strokeWidth={isCardinal ? 1.5 : isOrdinal ? 1.1 : 0.8}
              />
            );
          })}
          {/* Parallel catheter orientation preview lines */}
          {[-10, 10].map((offset) => (
            <line
              key={offset}
              x1={oppX + perpX * offset}
              y1={oppY + perpY * offset}
              x2={cx + (r - 10) * Math.cos(rad) + perpX * offset}
              y2={cy + (r - 10) * Math.sin(rad) + perpY * offset}
              stroke="#93c5fd"
              strokeWidth={1.25}
              strokeLinecap="round"
            />
          ))}
          {/* Primary directional vector shaft + arrowhead (blue-700) */}
          <line
            x1={oppX}
            y1={oppY}
            x2={shaftEndX}
            y2={shaftEndY}
            stroke="#1d4ed8"
            strokeWidth={2}
            strokeLinecap="round"
          />
          <polygon
            points={`${tipX},${tipY} ${wing1X},${wing1Y} ${wing2X},${wing2Y}`}
            fill="#1d4ed8"
          />
          {/* Center pivot */}
          <circle cx={cx} cy={cy} r={2.2} fill="#1d4ed8" />
          {/* Active perimeter handle */}
          <circle
            cx={hx}
            cy={hy}
            r={4.5}
            fill="#1d4ed8"
            stroke="#ffffff"
            strokeWidth={1.6}
          />
        </svg>

        <div className="flex-1 space-y-2.5">
          <input
            type="range"
            className="clinical-slider w-full cursor-pointer"
            min={0}
            max={359}
            step={1}
            disabled={disabled}
            value={Math.round(value) % 360}
            onChange={(e) => onChange(parseFloat(e.target.value))}
          />
          <div className="grid grid-cols-4 rounded-md border border-slate-300 bg-white overflow-hidden divide-x divide-slate-200">
            {PRESETS.map((preset) => {
              const active = Math.round(value) % 360 === preset;
              return (
                <button
                  key={preset}
                  type="button"
                  disabled={disabled}
                  onClick={() => onChange(preset)}
                  className={`py-1 text-[11px] font-mono tabular-nums transition-colors ${
                    active
                      ? 'bg-blue-700 text-white font-semibold'
                      : 'bg-white text-slate-700 hover:bg-slate-100'
                  } disabled:opacity-40`}
                >
                  {preset}°
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};
