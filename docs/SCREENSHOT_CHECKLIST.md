# Screenshot Checklist (for Paid Student Pack & Docs)

Capture clean screenshots in both **Light** and **Dark** themes at desktop (`1280×800`) and mobile (`390×844`):

1. **Landing Screen (`/`):** Shows "Host a quiz" and "Join a quiz" cards with room code & nickname inputs.
2. **Host Quiz Builder (`/host`):** Populated 3-question quiz with options, correct-answer radio selection, and reorder buttons.
3. **Host Lobby (`/host/:code`):** Large 6-character code, scannable QR code, copyable `/join?code=...` URL (no tokens visible), and connected/disconnected player badges.
4. **Player Mobile Waiting Room (`/play/:code`):** Waiting message with player count and host presence indicator.
5. **Player Live Question (`/play/:code`):** Countdown ring, ≥56px color + geometric-shape option buttons, and `"Answer locked in!"` state (zero `correct_index` shown).
6. **Host Live Question (`/host/:code`):** Question prompt, live `answered / total` counter, countdown ring, and `Close Question Now` button.
7. **Reveal & Live Leaderboard:** Correct option highlighted, player `+points` & rank card, and sorted leaderboard table.
8. **Final Podium (`FINISHED`):** Top-3 podium cards and full standings.
9. **Resilience & Error States:** Reconnecting warning banner, rate-limited `Retry-After` banner, `4002` session-replaced notice, and 404 page (`/unknown`).
