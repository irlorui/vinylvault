---
name: js-architecture
description: DOM ref caching rules, render() ownership of UI state, play state management, multi-player state model, and shuffle correctness in script.js
metadata:
  type: project
---

## DOM ref caching
- All frequently accessed elements are cached as `const` at the top of the DOM refs block
- Cached: startScreen, gameScreen, timelineEl, currentCard, songControls, btnNewSong, btnPlayPause, btnReveal, btnSkip, btnAddWildcard, stagingArea, btnConfig, configPanel, errorMsg, scoreDisplay, wildcardDisplay, wildcardCount, winScreen, btnReset, btnStart, playersList, winScoreStat, winTitle, deviceSelect, wrongPopup, wrongPopupNext, btnWrongCont, btnNextTurn
- Acceptable uncached: `win-score-select`, `player-count-select`, `player-names-config`, `btn-play-again`, `btn-refresh-devices` — used only for one-shot event wiring or `getElementById` inside functions
- `game.winScore` initial value reads `win-score-select` directly — must stay inside the `game` object literal (before the DOM refs block is finalized)

## api object — all fetch goes through helpers
- `api._get(path)` — GET, throws on non-ok, returns parsed JSON
- `api._post(path, body?)` — POST, optional JSON body, throws on non-ok, returns parsed JSON or null
- `api._put(path)` — PUT (no body), throws on non-ok, returns parsed JSON or null
- `api.setDevice(id)` routes through `api._put` — NOT raw fetch; this was a past bug, do not revert
- When callers want to swallow errors silently, use `.catch(() => {})` at the call site

## Multi-player state model
- `game.players` — `Array<{name, score, wildcards, timeline, colorPool}>`
- `game.currentPlayerIndex` tracks whose turn it is
- `game.awaitingNextTurn` — `true` after a correct REVEAL until NEW SONG/NEXT TURN is clicked
- `currentPlayer()` returns `game.players[game.currentPlayerIndex]` — always use this, never index directly
- `syncPlayersFromResponse(data)` syncs `score`/`wildcards`/`currentPlayerIndex` from `PlayersResponse`; does NOT touch `timeline` or `colorPool` (frontend-only fields)
- Turn advances: (a) wrong reveal → `api.nextTurn()` in 1500 ms timeout (single player) or on CONTINUE click (multi-player); (b) correct reveal → `game.awaitingNextTurn = true`, `api.nextTurn()` deferred to next NEW SONG click

## Single-player wrong-reveal safety
- The 1500 ms `setTimeout` callback checks `if (game.phase !== PHASE.WRONG) return` before calling `api.nextTurn()` — guards against stale callbacks if the phase changed before the timer fires
- The callback wraps `api.nextTurn()` in `try/catch` and calls `showError` + `render()` on failure

## render() call chain
- `render()` → `renderPlayers()`, `renderTimeline()`, `renderScore()`, `wildcardCount.textContent`, `updateUI()`
- All helpers use optional chaining (`currentPlayer()?.score ?? 0`) to handle the idle phase before players are initialized

## updateUI() owns all UI visibility
- All `classList.toggle('hidden', condition)` calls live exclusively in `updateUI()`
- `btnPlayPause.innerHTML` is set in `updateUI()` (not event handlers) — keeps `aria-hidden` glyph wrapper intact
- Focus management is in `updateUI()`: win screen shows → `btn-play-again.focus()`; wrong popup shows → `btnWrongCont.focus()`
- `wasWonHidden` snapshot before toggling winScreen is used to fire focus only on the transition, not on every render while WON

## Config panel aria-expanded
- `btnConfig` has `aria-expanded="false"` in HTML; the click handler updates it with `setAttribute('aria-expanded', String(!open))`
- `btnConfig.innerHTML` is written in the handler to preserve the `<span aria-hidden="true">⚙</span>` wrapper — do not use `textContent` here

## Player name inputs
- `rebuildPlayerNameInputs(count)` creates inputs with `id="player-name-{i}"` and matching `<label for="...">` — no `placeholder` attribute is set
- Name fallback in btnStart handler is `el.value.trim() || \`Player ${i + 1}\`` (index-based, 1-indexed)

## shuffledColors()
- Fisher-Yates (Knuth) for uniform distribution — returns indices 0–9 shuffled
- Consumed via `currentPlayer().colorPool.shift()` in REVEAL handler (per-player pool)

## renderTimeline() loop
- Iterates `i = 0..timeline.length` (inclusive) — renders drop zones/pending slots between and around all cards
- PLACING: drop zone at every slot; PLACED: all slots except `placedAtIndex`; WRONG: pending card at `placedAtIndex` with `isWrong=true`

## attachDragHandlers(el)
- Call for any new draggable element: `currentCard` (wired once at startup), `makePendingCard(false, true)` (wired on each renderTimeline call in PLACED phase)
- Sets `e.dataTransfer.effectAllowed = 'move'` and adds/removes `.dragging` class

## renderPlayers() ARIA
- Only the current chip gets `aria-current="true"` — non-current chips get no `aria-current` attribute (not `aria-current="false"`)
- Each chip gets `role="listitem"` since `#players-list` has `role="list"`
