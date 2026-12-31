import React from 'react';

interface NumericSliderProps {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  unit?: string;
  decimals?: number;
  disabled?: boolean;
  hint?: string;
  onChange: (value: number) => void;
}

export const NumericSlider: React.FC<NumericSliderProps> = ({
  label,
  value,
  min,
  max,
  step = 0.5,
  unit = '',
  decimals = 1,
  disabled = false,
  hint,
  onChange,
}) => {
  const handleNumberChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = parseFloat(e.target.value);
    if (!Number.isNaN(raw)) {
      const clamped = Math.min(max, Math.max(min, raw));
      onChange(clamped);
    }
  };

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label className="text-xs font-medium text-slate-700">
          {label}
        </label>
        <div className="flex items-center gap-1 bg-white border border-slate-300 rounded px-1.5 py-0.5 focus-within:border-blue-600 focus-within:ring-1 focus-within:ring-blue-600/20 transition-colors">
          <input
            type="number"
            className="no-spinner w-12 bg-transparent text-right text-xs font-mono font-medium tabular-nums text-slate-900 focus:outline-none disabled:opacity-50"
            value={Number(value.toFixed(decimals))}
            min={min}
            max={max}
            step={step}
            disabled={disabled}
            onChange={handleNumberChange}
          />
          {unit && <span className="text-[11px] font-mono text-slate-500 select-none">{unit}</span>}
        </div>
      </div>
      <input
        type="range"
        className="clinical-slider w-full disabled:opacity-40 cursor-pointer"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(parseFloat(e.target.value))}
      />
      {hint && <p className="text-[11px] text-slate-500 leading-snug">{hint}</p>}
    </div>
  );
};
