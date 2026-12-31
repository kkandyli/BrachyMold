import React from 'react';

interface BrachyMoldLogoProps {
  className?: string;
}

export const BrachyMoldLogo: React.FC<BrachyMoldLogoProps> = ({ className = 'w-7 h-7' }) => {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      fill="none"
      role="img"
      aria-label="BrachyMold logo"
      className={className}
    >
      <defs>
        <linearGradient id="bm-logo-bg" x1="6" y1="4" x2="58" y2="60" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#1E293B" />
          <stop offset="100%" stopColor="#0F172A" />
        </linearGradient>
      </defs>
      <rect
        x="0.5"
        y="0.5"
        width="63"
        height="63"
        rx="14"
        fill="url(#bm-logo-bg)"
        stroke="#334155"
        strokeOpacity="0.45"
      />
      {/* Outer conformal bolus / isodose shell arc */}
      <path d="M9 44A23 23 0 0 1 55 44" stroke="#38BDF8" strokeWidth="3.6" strokeLinecap="round" />
      {/* Middle catheter dwell trajectory arc */}
      <path d="M15 44A17 17 0 0 1 49 44" stroke="#F8FAFC" strokeWidth="2.8" strokeLinecap="round" />
      {/* 3 HDR dwell-position nodes */}
      <circle cx="19.4" cy="32.6" r="3.2" fill="#FFFFFF" />
      <circle cx="32" cy="27" r="3.4" fill="#FFFFFF" />
      <circle cx="44.6" cy="32.6" r="3.2" fill="#FFFFFF" />
      {/* Inner skin standoff arc */}
      <path d="M21 44A11 11 0 0 1 43 44" stroke="#94A3B8" strokeWidth="2.6" strokeLinecap="round" />
      {/* Superficial CTV target dome */}
      <path d="M25.5 45.2A6.5 6.5 0 0 1 38.5 45.2Z" fill="#EF4444" />
    </svg>
  );
};
