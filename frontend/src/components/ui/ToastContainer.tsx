import React from "react";
import { X } from "lucide-react";
import { useApp } from "../../store/appStore";

export const ToastContainer: React.FC = () => {
  const { toasts, dismissToast } = useApp();
  if (toasts.length === 0) return null;

  const toneDot: Record<string, string> = {
    default: "bg-txtsecondary",
    success: "bg-[#10B981]",
    warn: "bg-[#F59E0B]",
    error: "bg-[#EF4444]",
  };

  return (
    <div className="fixed bottom-4 end-4 z-50 flex flex-col gap-2 max-w-sm">
      {toasts.map((item) => (
        <div
          key={item.id}
          className="flex items-center justify-between gap-3 bg-elevated border border-subtle rounded-md px-3.5 py-2.5 text-xs text-txtprimary"
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${toneDot[item.tone]}`} />
            <span className="truncate">{item.message}</span>
          </div>
          <button
            onClick={() => dismissToast(item.id)}
            className="text-txtmuted hover:text-txtprimary shrink-0"
            aria-label="Dismiss"
          >
            <X size={13} strokeWidth={1.5} />
          </button>
        </div>
      ))}
    </div>
  );
};
