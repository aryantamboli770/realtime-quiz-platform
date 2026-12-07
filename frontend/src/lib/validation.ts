import type { QuizCreatePayload } from "../types/protocol";

export const ROOM_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ";
const AMBIGUOUS_CHARS = new Set(["0", "O", "1", "I", "L"]);
const INVISIBLE_CHARS = new Set([
  "\u00ad",
  "\u034f",
  "\u061c",
  "\u115f",
  "\u1160",
  "\u17b4",
  "\u17b5",
  "\u180e",
  "\u3164",
  "\uffa0",
]);

export function normalizeRoomCode(raw: string): string {
  return raw.replace(/\s+/g, "").toUpperCase();
}

export function validateRoomCode(raw: string): string | null {
  const code = normalizeRoomCode(raw);
  if (code.length !== 6) {
    return "Room code must be exactly 6 characters.";
  }
  for (const ch of code) {
    if (AMBIGUOUS_CHARS.has(ch)) {
      return `Character "${ch}" is never used in room codes (0/O/1/I/L are excluded).`;
    }
    if (!ROOM_CODE_ALPHABET.includes(ch)) {
      return "Room code may only contain unambiguous letters (A-Z except O, I, L) and digits 2-9.";
    }
  }
  return null;
}

export function validateNickname(raw: string): string | null {
  const normalized = raw.normalize("NFKC").trim();
  if (normalized.length < 1 || normalized.length > 20) {
    return "Nickname must be between 1 and 20 characters.";
  }
  for (const ch of normalized) {
    const code = ch.charCodeAt(0);
    if (code < 32 || code === 127 || INVISIBLE_CHARS.has(ch) || /\p{C}/u.test(ch)) {
      return "Nickname contains disallowed control or invisible characters.";
    }
  }
  return null;
}

export function validateQuizDraft(draft: QuizCreatePayload): string[] {
  const errors: string[] = [];
  const title = draft.title.trim();
  if (!title) {
    errors.push("Quiz title is required.");
  } else if (title.length > 120) {
    errors.push("Quiz title must be at most 120 characters.");
  }

  if (draft.questions.length < 1 || draft.questions.length > 50) {
    errors.push("Quiz must have between 1 and 50 questions.");
  }

  draft.questions.forEach((q, idx) => {
    const num = idx + 1;
    const text = q.text.trim();
    if (!text) {
      errors.push(`Question ${num}: text cannot be empty.`);
    } else if (text.length > 300) {
      errors.push(`Question ${num}: text must be at most 300 characters.`);
    }

    if (q.options.length < 2 || q.options.length > 6) {
      errors.push(`Question ${num}: must have between 2 and 6 options.`);
    }

    q.options.forEach((opt, optIdx) => {
      const cleaned = opt.trim();
      if (!cleaned) {
        errors.push(`Question ${num}, Option ${optIdx + 1}: cannot be empty.`);
      } else if (cleaned.length > 120) {
        errors.push(`Question ${num}, Option ${optIdx + 1}: max 120 characters.`);
      }
    });

    if (q.correct_index < 0 || q.correct_index >= q.options.length) {
      errors.push(`Question ${num}: pick a valid correct option.`);
    }

    if (!Number.isInteger(q.time_limit_sec) || q.time_limit_sec < 5 || q.time_limit_sec > 120) {
      errors.push(`Question ${num}: time limit must be between 5 and 120 seconds.`);
    }
  });

  return errors;
}
