import { useEffect, useState } from "react";

interface CountdownRingProps {
  totalSeconds: number;
  remainingMs: number;
  questionKey: string;
  onClosingSoon?: () => void;
}

export function CountdownRing({
  totalSeconds,
  remainingMs,
  questionKey,
  onClosingSoon,
}: CountdownRingProps) {
  const [displayMs, setDisplayMs] = useState(remainingMs);

  useEffect(() => {
    setDisplayMs(remainingMs);
    const startAt = Date.now();
    let announcedClosingSoon = remainingMs <= 5000;

    const timer = window.setInterval(() => {
      const elapsed = Date.now() - startAt;
      const next = Math.max(0, remainingMs - elapsed);
      setDisplayMs(next);
      if (!announcedClosingSoon && next > 0 && next <= 5000) {
        announcedClosingSoon = true;
        onClosingSoon?.();
      }
    }, 100);

    return () => window.clearInterval(timer);
  }, [remainingMs, questionKey, onClosingSoon]);

  const totalMs = Math.max(1000, totalSeconds * 1000);
  const progress = Math.max(0, Math.min(1, displayMs / totalMs));
  const secondsLeft = Math.ceil(displayMs / 1000);
  const radius = 26;
  const circumference = 2 * Math.PI * radius;
  const dashOffset = circumference * (1 - progress);
  const urgent = secondsLeft <= 5;

  return (
    <div
      className="inline-flex items-center gap-2 rounded-2xl border px-3 py-1.5"
      style={{
        backgroundColor: "var(--bg-surface)",
        borderColor: urgent ? "#be123c" : "var(--border-subtle)",
      }}
      aria-hidden="true"
    >
      <svg className="h-14 w-14 -rotate-90" viewBox="0 0 64 64">
        <circle
          cx="32"
          cy="32"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth="6"
          className="opacity-20"
        />
        <circle
          cx="32"
          cy="32"
          r={radius}
          fill="none"
          stroke={urgent ? "#e11d48" : "#4338ca"}
          strokeWidth="6"
          strokeDasharray={circumference}
          strokeDashoffset={dashOffset}
          strokeLinecap="round"
        />
      </svg>
      <span
        className={`min-w-8 text-center text-2xl font-extrabold tabular-nums ${
          urgent ? "text-rose-700 dark:text-rose-400" : ""
        }`}
      >
        {secondsLeft}s
      </span>
    </div>
  );
}
