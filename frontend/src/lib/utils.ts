export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx >= 2 ? 1 : 0)} ${units[idx]}`;
}

export function formatMbToGb(mb: number): string {
  if (!mb || mb <= 0) return "0 GB";
  return `${(mb / 1024).toFixed(1)} GB`;
}

export function formatRelativeTime(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch {
    return iso;
  }
}

export function routeSignalStyle(routePath?: string): {
  dot: string;
  badge: string;
  labelKey: "routeLocal" | "routeMasked" | "routeDirect" | "routeBlocked";
} {
  switch (routePath) {
    case "LOCAL_LAN":
      return {
        dot: "bg-[#10B981]",
        badge: "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]",
        labelKey: "routeLocal",
      };
    case "MASKED_CLOUD_PROXY":
      return {
        dot: "bg-[#F59E0B]",
        badge: "text-[#F59E0B] border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)]",
        labelKey: "routeMasked",
      };
    case "DIRECT_CLOUD":
      return {
        dot: "bg-[#3B82F6]",
        badge: "text-[#3B82F6] border-[#3B82F6]/30 bg-[rgba(59,130,246,0.10)]",
        labelKey: "routeDirect",
      };
    default:
      return {
        dot: "bg-[#EF4444]",
        badge: "text-[#EF4444] border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)]",
        labelKey: "routeBlocked",
      };
  }
}

export function nodeStatusColor(status: string): string {
  switch (status) {
    case "idle_ready":
      return "bg-[#10B981]";
    case "inferring":
      return "bg-[#3B82F6]";
    case "busy_user":
    case "unloaded":
    case "drained":
      return "bg-[#F59E0B]";
    default:
      return "bg-[#EF4444]";
  }
}
