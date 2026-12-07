import { Check, Copy } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { useState } from "react";

interface QrJoinCardProps {
  roomCode: string;
}

export function QrJoinCard({ roomCode }: QrJoinCardProps) {
  const [copied, setCopied] = useState(false);
  // Only the public room code goes in the join link — never a token
  const joinUrl = `${window.location.origin}/join?code=${encodeURIComponent(roomCode)}`;

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(joinUrl);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div
      className="flex flex-col items-center gap-3 rounded-2xl border p-5 text-center"
      style={{
        backgroundColor: "var(--bg-surface)",
        borderColor: "var(--border-subtle)",
      }}
    >
      <p className="text-xs font-bold uppercase tracking-widest" style={{ color: "var(--text-secondary)" }}>
        Room Code
      </p>
      <p
        data-testid="room-code-display"
        className="rounded-2xl bg-indigo-700 px-6 py-3 font-mono text-4xl font-black tracking-[0.25em] text-white"
      >
        {roomCode}
      </p>

      <div className="rounded-2xl bg-white p-3 shadow-sm">
        <QRCodeSVG
          value={joinUrl}
          size={152}
          level="M"
          title={`Join Quizzy room ${roomCode}`}
        />
      </div>

      <p className="max-w-xs break-all text-xs" style={{ color: "var(--text-secondary)" }}>
        {joinUrl}
      </p>

      <button
        type="button"
        onClick={handleCopy}
        className="inline-flex min-h-11 items-center gap-2 rounded-xl border px-4 py-2 text-sm font-semibold transition"
        style={{
          backgroundColor: "var(--bg-muted)",
          borderColor: "var(--border-subtle)",
        }}
      >
        {copied ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
        <span>{copied ? "Copied join link" : "Copy join link"}</span>
      </button>
    </div>
  );
}
