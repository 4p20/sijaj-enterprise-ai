import React from "react";

interface SiyajLogoProps {
  size?: number;
  showWordmark?: boolean;
  label?: string;
}

export const SiyajLogo: React.FC<SiyajLogoProps> = ({ size = 24, showWordmark = true, label = "SIYAJ" }) => (
  <div className="inline-flex items-center gap-2.5 select-none">
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className="shrink-0"
    >
      <rect x="1.5" y="1.5" width="29" height="29" rx="6" className="stroke-subtle fill-surface" strokeWidth="1.5" />
      <path
        d="M16 6.5L24.5 10.8V17.8C24.5 22.3 20.8 25.6 16 26.8C11.2 25.6 7.5 22.3 7.5 17.8V10.8L16 6.5Z"
        className="stroke-txtprimary"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path
        d="M16 11.2L20.4 13.5V17.4C20.4 19.9 18.5 21.7 16 22.4C13.5 21.7 11.6 19.9 11.6 17.4V13.5L16 11.2Z"
        stroke="#10B981"
        strokeWidth="1.4"
        strokeLinejoin="round"
      />
    </svg>
    {showWordmark && (
      <span className="font-semibold tracking-[-0.02em] text-sm text-txtprimary">{label}</span>
    )}
  </div>
);
