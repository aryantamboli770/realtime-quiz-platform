import { Check, Copy } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useRef, useState } from "react";

interface QrJoinCardProps {
  roomCode: string;
}

/**
 * Copy text using the Clipboard API in secure contexts (HTTPS / localhost),
 * falling back to a temporary off-screen textarea for plain HTTP LAN URLs
 * (where `navigator.clipboard` is undefined).
 */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to execCommand fallback
    }
  }

  if (typeof document === "undefined" || !document.body) {
    return false;
  }

  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  textarea.style.top = "0";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);

  let ok = false;
  try {
    textarea.focus();
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    ok = typeof document.execCommand === "function" && document.execCommand("copy");
  } catch {
    ok = false;
  } finally {
    document.body.removeChild(textarea);
  }
  return ok;
}

export function QrJoinCard({ roomCode }: QrJoinCardProps) {
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState(false);
  const resetTimerRef = useRef<number | null>(null);
  // Only the public room code goes in the join link — never a token
  const joinUrl = `${window.location.origin}/join?code=${encodeURIComponent(roomCode)}`;

  useEffect(() => {
    return () => {
      if (resetTimerRef.current !== null) {
        window.clearTimeout(resetTimerRef.current);
      }
    };
  }, []);

  async function handleCopy() {
    if (resetTimerRef.current !== null) {
      window.clearTimeout(resetTimerRef.current);
      resetTimerRef.current = null;
    }

    const ok = await copyTextToClipboard(joinUrl);
    if (ok) {
      setCopyError(false);
      setCopied(true);
      resetTimerRef.current = window.setTimeout(() => {
        setCopied(false);
        resetTimerRef.current = null;
      }, 2000);
    } else {
      setCopied(false);
      setCopyError(true);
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

      <p className="max-w-xs break-all select-all text-xs" style={{ color: "var(--text-secondary)" }}>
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

      {copyError ? (
        <p role="alert" className="text-xs font-semibold text-rose-700 dark:text-rose-400">
          Clipboard blocked — select and copy the link above.
        </p>
      ) : null}
    </div>
  );
}
