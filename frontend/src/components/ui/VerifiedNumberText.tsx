import React from "react";
import { FlaggedNumber } from "../../lib/api";

interface VerifiedNumberTextProps {
  text: string;
  flaggedNumbers?: FlaggedNumber[];
  onFactClick?: (factId: string) => void;
  unverifiedLabel?: string;
}

/**
 * Renders prose text while converting [F-XX] evidence citations into clickable pills
 * and wrapping any flagged ungrounded numbers with a subtle red UNVERIFIED badge + tooltip
 * displaying the exact nearest verified Python figure.
 */
export const VerifiedNumberText: React.FC<VerifiedNumberTextProps> = ({
  text,
  flaggedNumbers = [],
  onFactClick,
  unverifiedLabel = "UNVERIFIED",
}) => {
  if (!text) return null;

  const flaggedByToken = new Map<string, FlaggedNumber>();
  for (const fn of flaggedNumbers) {
    if (fn.raw_number) flaggedByToken.set(fn.raw_number.trim(), fn);
    if (fn.token) flaggedByToken.set(fn.token.trim(), fn);
  }

  // Build alternating regex matching [F-01] OR any exact flagged raw number
  const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const flaggedParts = Array.from(flaggedByToken.keys())
    .filter((k) => k.length >= 2)
    .sort((a, b) => b.length - a.length)
    .map(escapeRe);

  const patternStr = flaggedParts.length
    ? `(\\[F-\\d+\\]|${flaggedParts.join("|")})`
    : `(\\[F-\\d+\\])`;
  const splitRe = new RegExp(patternStr, "g");
  const parts = text.split(splitRe);

  return (
    <span dir="auto">
      {parts.map((part, idx) => {
        if (/^\[F-\d+\]$/.test(part)) {
          const fid = part.slice(1, -1);
          return (
            <button
              key={idx}
              type="button"
              onClick={() => onFactClick?.(fid)}
              className="inline-flex items-center mx-0.5 px-1.5 py-0 rounded border border-subtle bg-elevated hover:border-strong text-[10px] font-mono tabular-nums text-txtprimary align-baseline"
              title={`Inspect evidence ${fid}`}
            >
              {fid}
            </button>
          );
        }

        const flagged = flaggedByToken.get(part.trim());
        if (flagged) {
          const tooltip = flagged.nearest_fact_id
            ? `Ungrounded figure. Nearest verified Python fact: ${flagged.nearest_fact_id} (${flagged.nearest_fact_label} = ${flagged.nearest_fact_value} ${flagged.nearest_fact_unit}) · ${flagged.nearest_fact_source}`
            : "Ungrounded figure — not matched in Verified Facts Ledger.";
          return (
            <span
              key={idx}
              title={tooltip}
              className="inline-flex items-center gap-1 mx-0.5 px-1.5 py-0 rounded border border-[#EF4444]/35 bg-[rgba(239,68,68,0.10)] text-[#EF4444] font-mono text-[11px] tabular-nums cursor-help"
            >
              <span>{part}</span>
              <span className="text-[9px] uppercase tracking-wide opacity-90">{unverifiedLabel}</span>
            </span>
          );
        }

        return <React.Fragment key={idx}>{part}</React.Fragment>;
      })}
    </span>
  );
};
