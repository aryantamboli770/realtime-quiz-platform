import { AlertTriangle, RefreshCw, WifiOff } from "lucide-react";

interface StatusBannerProps {
  variant: "warning" | "error" | "info";
  title: string;
  message: string;
  actionLabel?: string;
  onAction?: () => void;
}

const VARIANT_CLASSES: Record<StatusBannerProps["variant"], string> = {
  info: "border-indigo-700 bg-indigo-50 text-indigo-950 dark:border-indigo-400 dark:bg-indigo-950/60 dark:text-indigo-100",
  warning:
    "border-amber-700 bg-amber-50 text-amber-950 dark:border-amber-400 dark:bg-amber-950/60 dark:text-amber-100",
  error:
    "border-rose-700 bg-rose-50 text-rose-950 dark:border-rose-400 dark:bg-rose-950/60 dark:text-rose-100",
};

export function StatusBanner({
  variant,
  title,
  message,
  actionLabel,
  onAction,
}: StatusBannerProps) {
  const Icon = variant === "warning" ? RefreshCw : variant === "error" ? AlertTriangle : WifiOff;
  return (
    <div
      role="status"
      className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl border-2 px-4 py-3 ${VARIANT_CLASSES[variant]}`}
    >
      <div className="flex items-start gap-3">
        <Icon className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
        <div>
          <p className="text-sm font-bold">{title}</p>
          <p className="text-sm opacity-90">{message}</p>
        </div>
      </div>
      {actionLabel && onAction ? (
        <button
          type="button"
          onClick={onAction}
          className="min-h-10 rounded-xl bg-slate-900 px-4 py-2 text-sm font-bold text-white hover:bg-slate-800 dark:bg-white dark:text-slate-900 dark:hover:bg-slate-200"
        >
          {actionLabel}
        </button>
      ) : null}
    </div>
  );
}
