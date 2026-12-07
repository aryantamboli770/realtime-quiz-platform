import { Trophy } from "lucide-react";
import type { LeaderboardEntry } from "../types/protocol";

interface LeaderboardTableProps {
  entries: LeaderboardEntry[];
  highlightPlayerId?: string | null;
  showPodium?: boolean;
}

export function LeaderboardTable({
  entries,
  highlightPlayerId,
  showPodium = false,
}: LeaderboardTableProps) {
  if (entries.length === 0) {
    return (
      <p className="rounded-2xl border p-4 text-center text-sm" style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}>
        No scores recorded yet.
      </p>
    );
  }

  const topThree = entries.slice(0, 3);

  return (
    <div className="space-y-4">
      {showPodium && topThree.length > 0 ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3" aria-label="Top 3 Podium">
          {topThree.map((entry) => {
            const medalBg =
              entry.rank === 1
                ? "bg-amber-100 border-amber-700 text-amber-950 dark:bg-amber-950/60 dark:border-amber-400 dark:text-amber-100"
                : entry.rank === 2
                ? "bg-slate-100 border-slate-600 text-slate-900 dark:bg-slate-800 dark:border-slate-400 dark:text-slate-100"
                : "bg-orange-100 border-orange-700 text-orange-950 dark:bg-orange-950/50 dark:border-orange-400 dark:text-orange-100";
            return (
              <div
                key={entry.player_id}
                className={`rounded-2xl border-2 p-4 text-center shadow-sm ${medalBg}`}
              >
                <div className="mb-1 inline-flex items-center gap-1 text-xs font-bold uppercase tracking-wider">
                  <Trophy className="h-4 w-4" aria-hidden="true" />
                  <span>Rank #{entry.rank}</span>
                </div>
                <p className="truncate text-lg font-extrabold">{entry.nickname}</p>
                <p className="text-2xl font-black tabular-nums">{entry.score} pts</p>
                <p className="text-xs opacity-80 tabular-nums">{entry.total_time_ms} ms</p>
              </div>
            );
          })}
        </div>
      ) : null}

      <div
        className="overflow-hidden rounded-2xl border"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-subtle)",
        }}
      >
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b" style={{ borderColor: "var(--border-subtle)", backgroundColor: "var(--bg-muted)" }}>
              <th className="px-4 py-3 font-bold">Rank</th>
              <th className="px-4 py-3 font-bold">Player</th>
              <th className="px-4 py-3 text-right font-bold">Score</th>
              <th className="px-4 py-3 text-right font-bold">Time</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => {
              const isMe = highlightPlayerId && entry.player_id === highlightPlayerId;
              return (
                <tr
                  key={entry.player_id}
                  className="border-b last:border-b-0"
                  style={{
                    borderColor: "var(--border-subtle)",
                    backgroundColor: isMe ? "rgba(67, 56, 202, 0.14)" : undefined,
                  }}
                >
                  <td className="px-4 py-3 font-extrabold tabular-nums">#{entry.rank}</td>
                  <td className="px-4 py-3 font-semibold">
                    {entry.nickname}
                    {isMe ? " (You)" : ""}
                  </td>
                  <td className="px-4 py-3 text-right font-extrabold tabular-nums">
                    {entry.score}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums" style={{ color: "var(--text-secondary)" }}>
                    {entry.total_time_ms} ms
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
