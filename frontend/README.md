# Restaurant Brain · Milestone 1 chat screen

The owner-facing chat screen. It's built from the UI/UX team's four rounds of design work and cut down to the one thing Milestone 1 needs: the owner asks, the brain answers from the restaurant's data, and it never guesses. This public copy answers from simulated data only.

Run it:

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173
```

Plain HTML/CSS/JS, no framework (the old React starter is gone). Vite only serves and builds it; `npm run build` copies everything into `dist/` for any static host. On a phone it fills the screen. On a laptop it shows in a phone frame with the team-only run-through console beside it.

**On localhost it talks to the backend at `http://localhost:8000/ask` by default** (start it per the root README). Anywhere else it starts on sample data. Override with `?mode=mock`, `?mode=live`, or `?api=<url>`, or use the console toggle. The backend's CORS allows `FRONTEND_ORIGIN` (default `http://localhost:5173`), so open the screen on `localhost`, not `127.0.0.1`, or set `FRONTEND_ORIGIN` to match.

## What's on the screen, and why each thing is there

| Piece | Where it came from | Why it earns its place |
|---|---|---|
| Ten tap-to-ask questions on the home screen, grouped Sales / Menu / Team and hours / Guests | Brief ("the 10 test questions offered as tap-to-ask suggestions"), the team's starter cards and grouping | Testers run all ten in under a minute. Owners who don't know what to type get an obvious first move |
| Answer sentence first, then one chart or table | Brief, the "one number, one action" cut, the 5-second rule from the Nov 18 round | The sentence is the answer. The visual only shows up when it makes the answer clearer |
| Small print under every answer: source, period, "data as of" | Brief ("show with every answer") | Owners can trust a number when they can see where it came from |
| Amber flag when data is stale | Brief (stale is a flag, not an error) | Reviews were last loaded Nov 9, so the screen says so instead of hiding it |
| A dedicated card for each error code | Brief's error table | NO_DATA, OUT_OF_COVERAGE, NOT_COLLECTED, NOT_ALLOWED, TIMEOUT (with retry), plus "no data, won't guess" rule. A blank screen never happens |
| "Data through Nov 15" in the header, opens "What the brain knows" | data_coverage function | Answers "what do you know about my restaurant?" before anyone has to ask it |
| Field colors (green sales, orange menu, violet team, pink guests) | The team's agent colors and theme rule | The base is a neutral palette (#2C67F5, #171717, white, #F3F4F6, #EEF3FF, Satoshi). Color only tells you what an answer is about |
| Follow-up chips under answers | Side-panel follow-ups from the design rounds | The next likely question is one tap away |
| Light theme only, 16px+ body text, 44px touch targets | Mockup feedback, the daylight rule | Owners read it behind a counter or outside |

Left out on purpose for Milestone 1: the agent cards, "AI earned you +$X", the attention feed, and action buttons ("Reorder 40 lb"). None of them have a backend function yet. Showing any of them now would mean showing made-up data, and that fails the test. They come back in v0.2 on top of this same answer component.

## The run-through console (team only)

- **Answers from:** Sample data (mirrors `memory/sample_data/demo.json`) or Live /ask. Paste the LLM team's URL, for example `http://localhost:8000/ask`. You can also open `index.html?api=http://localhost:8000/ask`
- **Signed in as:** Owner or Manager. Manager triggers NOT_ALLOWED on owner-only answers like staff overtime
- **Test questions:** tap to ask, then mark each answer ✓ or ✗. The bar shows progress toward the 7/10 pass line. **Copy results** puts a plain-text log on the clipboard for the PMs
- **Screen states:** one tap shows each error state, so the Dec 2 run-through can check them all

On a phone, the console opens from the list icon in the header. Add `?team` to the URL to show that icon.

## Hooking up the real /ask

Everything backend-related lives in `js/api.js`. Live mode sends:

```json
POST /ask
{ "question": "What were my busiest hours last Friday?", "restaurant_id": "demo", "role": "owner", "history": [] }
```

`history` is the chat so far, oldest first, so follow-ups work ("what about last month?", "sorry, I meant burritos"): up to the last 3 exchanges as `{ "role": "user" | "assistant", "content": "..." }`. Only the brain's own answer text is sent back. Error cards and replies the screen made up are left out, so that question goes with no answer. A question the owner stops (or replaces by sending a new message while it loads) stays on screen with a "Stopped" note and goes back with `"interrupted": true`, so the brain reads the next message as a correction of it. "New chat" starts it empty.

and accepts the format from Sanjida's Nov 10 guide (`answer`, `data`, `source`, `status`) as well as the richer one the mock uses:

```json
{
  "status": "ok | no_data | error",
  "code": "NO_DATA | OUT_OF_COVERAGE | NOT_COLLECTED | NOT_ALLOWED | TIMEOUT",
  "answer": "6 to 7 pm was your busiest hour last Friday, with 47 orders.",
  "fn": "get_sales_by_hour",
  "group": "sales | menu | ops | guests | coverage",
  "view": "hours | compare | rank | fact | pricechange | week | table | themes | split | coverage",
  "data": [ ... up to 20 rows ... ],
  "meta": { "period": "Fri, Nov 13", "source": "POS order export", "as_of": "Nov 16", "stale": false },
  "followups": ["Net sales last week vs the week before?"]
}
```

If `view` is missing and `data` is a list of rows, the screen draws a table. Unknown fields are ignored. Times out after 8 s and shows the TIMEOUT card with a retry button. **Ask for the LLM team:** return `view` and `group` (both are one-word hints Claude already knows from which function it called), and enable CORS for the dev origin.

The screen never rounds or fills in numbers. Money shows as returned (two decimals). Hours arrive as 0 to 23 and display as "6 to 7 pm". "Busiest" means most orders.

## Files

```
index.html               screen + console markup
public/css/app.css       all styling; color tokens at the top
public/js/data.js        the 10 test questions (+ expected answers), sample data, edge cases
public/js/api.js         mock /ask + live /ask client (the only file that talks to a backend)
public/js/render.js      turns a response into the answer view
public/js/app.js         thread, composer, sheets, run-through console
tools/shoot.py           headless screenshot check (python3 tools/shoot.py <outdir> [w h])
```

## Open items

1. **Test questions.** The ten on the screen are the team's draft test list, with each expected answer shown in the run-through console. If the PMs change the list, edit `TEST_QUESTIONS` in `public/js/data.js`.
2. **Pilot restaurant id.** Live mode sends `restaurant_id: "demo"` (what the backend loads today). Change `RESTAURANT.id` in `public/js/data.js` to point at another restaurant.
3. **Richer responses.** Today's `/ask` returns `{ answer, used_placeholder }`, so live answers show as text only, and placeholder answers are flagged in amber so nobody grades them. Returning `data`, `view`, `meta` and `code` (shape above) turns on the charts, tables, source line and error cards with no frontend change.
