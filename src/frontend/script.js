const PHASE = Object.freeze({
  IDLE: 'idle', STARTED: 'started', PLACING: 'placing',
  PLACED: 'placed', WRONG: 'wrong', WON: 'won',
});

const PLAY = Object.freeze({
  IDLE: 'idle', PLAYING: 'playing', PAUSED: 'paused',
});

const REPORT_STEP = Object.freeze({
  CHOOSE: 'choose', CONFIRM: 'confirm', DONE: 'done',
});

const REPORT_ACTION = Object.freeze({
  CORRECT: 'correct', DELETE: 'delete', REVIEW: 'review',
});

const REPORT_SOURCE = Object.freeze({
  WRONG: 'wrong', CORRECT: 'correct',
});

const MIN_REPORT_YEAR = 1900;

// ─── API client ────────────────────────────────────────────────────────────

const api = {
  /**
   * Builds an Error from a failed response. FastAPI sends `detail` as a string,
   * or as a list of {msg} objects for 422 validation errors.
   * @param {Response} res - A non-ok fetch response.
   * @returns {Promise<Error>} Error with a readable message.
   */
  async _error(res) {
    let { detail } = (await res.json().catch(() => null)) ?? {};
    if (Array.isArray(detail)) {
      detail = detail
        .map(d => String(d?.msg ?? '').replace(/^Value error, /, ''))
        .filter(Boolean)
        .join('. ');
    }
    return new Error(detail || 'Request failed.');
  },
  async _get(path) {
    const res = await fetch(path);
    if (!res.ok) throw await api._error(res);
    return res.json();
  },
  async _post(path, body = null) {
    const res = await fetch(path, {
      method: 'POST',
      ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    });
    if (!res.ok) throw await api._error(res);
    return res.json().catch(() => null);
  },
  async _put(path) {
    const res = await fetch(path, { method: 'PUT' });
    if (!res.ok) throw await api._error(res);
    return res.json().catch(() => null);
  },
  referenceYear: () => api._get('/api/reference-year'),
  initPlayers:   (names) => api._post('/api/players/init', { names }),
  nextTurn:      () => api._post('/api/turn/next'),
  addScore:      () => api._post('/api/score/add'),
  removeScore:   () => api._post('/api/score/remove'),
  reportSong:    (trackUri, body) => api._post(`/api/songs/${encodeURIComponent(trackUri)}/report`, body),
  addWildcard:   () => api._post('/api/wildcard/add'),
  useWildcard:   () => api._post('/api/wildcard/use'),
  getSong:    () => api._get('/api/song'),
  getDevices: () => api._get('/api/devices'),
  setDevice:  (id) => api._put(`/api/device/${id}`),
  play:       (trackId) => api._post(`/api/play/${trackId}`),
  pause:      () => api._post('/api/pause'),
  resume:     () => api._post('/api/resume'),
};

// ─── Game state ────────────────────────────────────────────────────────────

const game = {
  phase: PHASE.IDLE,
  players: [],              // Array<{name, score, wildcards, timeline, colorPool}>
  currentPlayerIndex: 0,
  awaitingNextTurn: false,
  currentTrack: null,
  lastRevealedTrackId: null,
  placedAtIndex: null,
  playState: PLAY.IDLE,
  showAddWildcard: false,
  report: null,             // open report dialog state, see openReport()
  winScore: parseInt(document.getElementById('win-score-select').value, 10), // read before DOM refs freeze
};

/** Returns the player whose turn it currently is. */
const currentPlayer = () => game.players[game.currentPlayerIndex];

// ─── DOM refs ──────────────────────────────────────────────────────────────

const startScreen     = document.getElementById('start-screen');
const gameScreen      = document.getElementById('game-screen');
const timelineEl      = document.getElementById('timeline');
const currentCard     = document.getElementById('current-card');
const songControls    = document.getElementById('song-controls');
const btnNewSong      = document.getElementById('btn-new-song');
const btnPlayPause    = document.getElementById('btn-play-pause');
const btnReveal       = document.getElementById('btn-reveal');
const btnSkip         = document.getElementById('btn-skip');
const btnAddWildcard  = document.getElementById('btn-add-wildcard');
const stagingArea     = document.getElementById('staging-area');
const btnConfig       = document.getElementById('btn-config');
const configPanel     = document.getElementById('config-panel');
const errorMsg        = document.getElementById('error-msg');
const scoreDisplay    = document.getElementById('score-display');
const wildcardDisplay = document.getElementById('wildcard-display');
const wildcardCount   = document.getElementById('wildcard-count');
const winScreen       = document.getElementById('win-screen');
const btnReset        = document.getElementById('app-logo');
const btnStart        = document.getElementById('btn-start');
const btnCatalog      = document.getElementById('btn-catalog');
const playersList     = document.getElementById('players-list');
const winScoreStat    = document.getElementById('win-score-stat');
const winTitle        = document.getElementById('win-title');
const deviceSelect    = document.getElementById('device-select');
const wrongPopup            = document.getElementById('wrong-popup');
const wrongPopupNext        = document.getElementById('wrong-popup-next');
const wrongPopupTrackName   = document.getElementById('wrong-popup-track-name');
const wrongPopupTrackArtist = document.getElementById('wrong-popup-track-artist');
const wrongPopupTrackYear   = document.getElementById('wrong-popup-track-year');
const btnWrongCont          = document.getElementById('btn-wrong-continue');
const btnWrongReport        = document.getElementById('btn-wrong-report');
const btnNextTurn            = document.getElementById('btn-next-turn');
const btnReportCard          = document.getElementById('btn-report-card');
const reportConfirmPopup     = document.getElementById('report-confirm-popup');
const btnReportConfirmYes    = document.getElementById('btn-report-confirm-yes');
const btnReportConfirmNo     = document.getElementById('btn-report-confirm-no');
const reportSteps            = reportConfirmPopup.querySelectorAll('[data-report-step]');
const reportTrackName        = document.getElementById('report-track-name');
const reportTrackArtist      = document.getElementById('report-track-artist');
const reportTrackYear        = document.getElementById('report-track-year');
const reportYearForm         = document.getElementById('report-year-form');
const reportYearInput        = document.getElementById('report-year-input');
const reportYearError        = document.getElementById('report-year-error');
const btnReportCorrect       = document.getElementById('btn-report-correct');
const btnReportDelete        = document.getElementById('btn-report-delete');
const btnReportReview        = document.getElementById('btn-report-review');
const btnReportCancel        = document.getElementById('btn-report-cancel');
const reportConfirmMessage   = document.getElementById('report-confirm-subtext');
const reportDoneMessage      = document.getElementById('report-done-message');
const btnReportContinue      = document.getElementById('btn-report-continue');
const reportError            = document.getElementById('report-error');

// ─── Config ────────────────────────────────────────────────────────────────

btnConfig.addEventListener('click', () => {
  const open = !configPanel.classList.contains('hidden');
  configPanel.classList.toggle('hidden', open);
  btnConfig.setAttribute('aria-expanded', String(!open));
  // Preserve the decorative glyph prefix and update the label suffix only.
  btnConfig.innerHTML = `<span aria-hidden="true">⚙</span> CONFIG${!open ? ' ▲' : ''}`;
});

document.getElementById('win-score-select').addEventListener('change', e => {
  game.winScore = parseInt(e.target.value, 10);
});

/**
 * Rebuilds the player name input rows inside #player-names-config.
 * Preserves any values already entered by the user.
 * @param {number} count - Number of player rows to show (1–4).
 */
function rebuildPlayerNameInputs(count) {
  const container = document.getElementById('player-names-config');
  const existing = Array.from(container.querySelectorAll('input')).map(el => el.value);
  container.innerHTML = '';
  for (let i = 1; i <= count; i++) {
    const defaultName = `Player ${i}`;
    const row = document.createElement('div');
    row.className = 'config-row';
    const label = document.createElement('label');
    label.className = 'config-label';
    label.htmlFor = `player-name-${i}`;
    label.textContent = `PLAYER ${i}`;
    const input = document.createElement('input');
    input.id = `player-name-${i}`;
    input.type = 'text';
    input.value = existing[i - 1] ?? defaultName;
    input.maxLength = 20;
    input.spellcheck = false;
    input.setAttribute('aria-label', `Player ${i} name`);
    row.appendChild(label);
    row.appendChild(input);
    container.appendChild(row);
  }
}

document.getElementById('player-count-select').addEventListener('change', e => {
  rebuildPlayerNameInputs(parseInt(e.target.value, 10));
});

// ─── START ─────────────────────────────────────────────────────────────────

btnStart.addEventListener('click', async () => {
  hideError();
  try {
    const names = Array.from(
      document.getElementById('player-names-config').querySelectorAll('input'),
    ).map((el, i) => el.value.trim() || `Player ${i + 1}`);

    const [refYears, data] = await Promise.all([
      Promise.all(names.map(() => api.referenceYear())),
      api.initPlayers(names),
    ]);

    game.players = data.players.map((p, i) => ({
      name: p.name,
      score: p.score,
      wildcards: p.wildcards,
      timeline: [{ year: refYears[i].year, isReference: true, name: null, artist: null, track_id: null }],
      colorPool: shuffledColors(),
    }));
    game.currentPlayerIndex = data.current_player_index;
    game.phase = PHASE.STARTED;
    game.showAddWildcard = false;

    startScreen.classList.add('hidden');
    gameScreen.classList.remove('hidden');
    render();
  } catch (e) {
    showError(e.message);
  }
});

// ─── NEW SONG ──────────────────────────────────────────────────────────────

/**
 * Syncs per-player scores, wildcards, and the current player index from
 * any PlayersResponse. Does not touch timelines or colorPools.
 * @param {Object} data - A PlayersResponse from the backend.
 */
function syncPlayersFromResponse(data) {
  data.players.forEach((p, i) => {
    if (game.players[i]) {
      game.players[i].score = p.score;
      game.players[i].wildcards = p.wildcards;
    }
  });
  game.currentPlayerIndex = data.current_player_index;
}

btnNewSong.addEventListener('click', async () => {
  btnNewSong.disabled = true;
  hideError();
  try {
    if (game.playState === PLAY.PLAYING) {
      await api.pause();
      game.playState = PLAY.IDLE;
    }

    if (game.awaitingNextTurn) {
      const data = await api.nextTurn();
      syncPlayersFromResponse(data);
      game.awaitingNextTurn = false;
    }

    game.lastRevealedTrackId = null;
    game.currentTrack = await api.getSong();
    game.phase = PHASE.PLACING;
    game.placedAtIndex = null;
    game.playState = PLAY.IDLE;
    game.showAddWildcard = false;
    render();
  } catch (e) {
    showError(e.message);
  } finally {
    btnNewSong.disabled = false;
  }
});

// ─── PLAY / PAUSE ──────────────────────────────────────────────────────────

btnPlayPause.addEventListener('click', async () => {
  if (!game.currentTrack) return;
  hideError();

  try {
    if (game.playState === PLAY.IDLE) {
      await api.play(game.currentTrack.track_id);
      game.playState = PLAY.PLAYING;
    } else if (game.playState === PLAY.PLAYING) {
      await api.pause();
      game.playState = PLAY.PAUSED;
    } else {
      await api.resume();
      game.playState = PLAY.PLAYING;
    }
    render();
  } catch (e) {
    showError(e.message);
  }
});

// ─── REVEAL ────────────────────────────────────────────────────────────────

btnReveal.addEventListener('click', async () => {
  if (game.phase !== PHASE.PLACED || !game.currentTrack) return;

  const player = currentPlayer();
  const year   = parseInt(game.currentTrack.year, 10);
  const left   = game.placedAtIndex > 0 ? player.timeline[game.placedAtIndex - 1] : null;
  const right  = game.placedAtIndex < player.timeline.length ? player.timeline[game.placedAtIndex] : null;
  const valid  = (!left || left.year <= year) && (!right || right.year >= year);

  if (valid) {
    game.lastRevealedTrackId = game.currentTrack.track_id;
    player.timeline.splice(game.placedAtIndex, 0, {
      year,
      name: game.currentTrack.name,
      artist: game.currentTrack.artist,
      album: game.currentTrack.album,
      track_id: game.currentTrack.track_id,
      isReference: false,
      colorIndex: player.colorPool.shift() ?? Math.floor(Math.random() * 10),
    });
    game.currentTrack = null;
    game.placedAtIndex = null;

    try {
      const data = await api.addScore();
      syncPlayersFromResponse(data);
    } catch (e) {
      showError(e.message);
      return;
    }

    if (currentPlayer().score >= game.winScore) {
      if (game.playState === PLAY.PLAYING) {
        await api.pause().catch(() => {});
        game.playState = PLAY.IDLE;
      }
      game.phase = PHASE.WON;
      winTitle.textContent = game.players.length > 1
        ? `${currentPlayer().name} wins!`
        : 'You win!';
      winScoreStat.textContent = `${currentPlayer().score} / ${game.winScore}`;
    } else {
      game.showAddWildcard = true;
      game.awaitingNextTurn = true;
      game.phase = PHASE.STARTED;
    }
    render();
  } else {
    game.showAddWildcard = true;
    game.phase = PHASE.WRONG;
    render();

    wrongPopupTrackName.textContent   = game.currentTrack.name;
    wrongPopupTrackArtist.textContent = game.currentTrack.artist;
    wrongPopupTrackYear.textContent   = game.currentTrack.year;
    if (game.players.length > 1) {
      const nextIdx = (game.currentPlayerIndex + 1) % game.players.length;
      wrongPopupNext.textContent = `It's ${game.players[nextIdx].name}'s turn`;
      wrongPopupNext.classList.remove('hidden');
    } else {
      wrongPopupNext.classList.add('hidden');
    }
    wrongPopup.classList.remove('hidden');
    btnWrongCont.focus();
  }
});

// ─── RESET ─────────────────────────────────────────────────────────────────

function resetGame() {
  game.phase = PHASE.IDLE;
  game.players = [];
  game.currentPlayerIndex = 0;
  game.awaitingNextTurn = false;
  game.currentTrack = null;
  game.lastRevealedTrackId = null;
  game.placedAtIndex = null;
  game.showAddWildcard = false;
  game.playState = PLAY.IDLE;
  gameScreen.classList.add('hidden');
  winScreen.classList.add('hidden');
  wrongPopup.classList.add('hidden');
  game.report = null;
  reportYearForm.reset();
  renderReport();
  startScreen.classList.remove('hidden');
  btnStart.disabled = !deviceSelect.value;
  btnCatalog.disabled = !deviceSelect.value;
}

document.getElementById('btn-play-again').addEventListener('click', resetGame);
btnReset.addEventListener('click', resetGame);
btnReset.addEventListener('keydown', (e) => {
  if ((e.key === 'Enter' || e.key === ' ') && btnReset.classList.contains('logo-as-home')) {
    e.preventDefault();
    resetGame();
  }
});

// ─── SKIP ──────────────────────────────────────────────────────────────────

btnSkip.addEventListener('click', async () => {
  if (currentPlayer().wildcards < 1) return;
  btnSkip.disabled = true;
  hideError();
  try {
    if (game.playState === PLAY.PLAYING) {
      await api.pause();
      game.playState = PLAY.IDLE;
    }
    const [data, track] = await Promise.all([
      api.useWildcard(),
      api.getSong(),
    ]);
    syncPlayersFromResponse(data);
    game.currentTrack = track;
    game.phase = PHASE.PLACING;
    game.placedAtIndex = null;
    game.playState = PLAY.IDLE;
    game.showAddWildcard = false;
    render();
  } catch (e) {
    showError(e.message);
  } finally {
    btnSkip.disabled = currentPlayer().wildcards < 1;
  }
});

// ─── ADD WILDCARD ──────────────────────────────────────────────────────────

btnAddWildcard.addEventListener('click', async () => {
  hideError();
  try {
    const data = await api.addWildcard();
    syncPlayersFromResponse(data);
    render();
  } catch (e) {
    showError(e.message);
  }
});

// ─── WRONG CONTINUE ────────────────────────────────────────────────────────

btnWrongCont.addEventListener('click', async () => {
  btnWrongCont.disabled = true;
  btnWrongReport.disabled = true;
  try {
    if (game.playState === PLAY.PLAYING) {
      await api.pause();
      game.playState = PLAY.IDLE;
    }
    const data = await api.nextTurn();
    syncPlayersFromResponse(data);
    game.awaitingNextTurn = false;
    game.lastRevealedTrackId = null;

    game.currentTrack = await api.getSong();
    game.phase = PHASE.PLACING;
    game.placedAtIndex = null;
    game.showAddWildcard = false;
    wrongPopup.classList.add('hidden');
    render();
  } catch (e) {
    showError(e.message);
  } finally {
    btnWrongCont.disabled = false;
    btnWrongReport.disabled = false;
  }
});

// ─── REPORT ────────────────────────────────────────────────────────────────

/**
 * Opens the report dialog for a track. Shared by both report buttons.
 * @param {string} source - REPORT_SOURCE value: which card is being reported.
 * @param {{track_id: string, name: string, artist: string, year: (number|string)}} track
 */
function openReport(source, track) {
  hideError();
  reportYearForm.reset();
  game.report = {
    source,
    trackId: track.track_id,
    name: track.name,
    artist: track.artist,
    year: parseInt(track.year, 10),
    maxYear: new Date().getFullYear(),
    step: REPORT_STEP.CHOOSE,
    action: null,
    newYear: null,
    yearError: '',
    error: '',
    busy: false,
    scoreOwed: false, // the point of a correct card still has to be taken back
  };
  render();
  reportYearInput.focus();
}

/** Closes the dialog without side effects and returns focus to its opener. */
function cancelReport() {
  if (!game.report || game.report.busy || game.report.step === REPORT_STEP.DONE) return;
  const opener = game.report.source === REPORT_SOURCE.WRONG ? btnWrongReport : btnReportCard;
  game.report = null;
  render();
  opener.focus();
}

/**
 * Moves the dialog to the confirmation step for the chosen action.
 * @param {string} action - REPORT_ACTION value.
 */
function askReportConfirmation(action) {
  Object.assign(game.report, { action, step: REPORT_STEP.CONFIRM, yearError: '', error: '' });
  render();
  // Deleting is irreversible, so the safe choice gets focus.
  (action === REPORT_ACTION.DELETE ? btnReportConfirmNo : btnReportConfirmYes).focus();
}

/**
 * Validates the year typed in the dialog.
 * @param {string} value - Raw input value ("" when the browser cannot parse it).
 * @returns {string} Error message, or "" if the year is valid.
 */
function validateReportYear(value) {
  const { year, maxYear } = game.report;
  if (!/^\d{4}$/.test(value)) return 'Enter a four-digit year.';
  const newYear = Number(value);
  if (newYear < MIN_REPORT_YEAR || newYear > maxYear) {
    return `Year must be between ${MIN_REPORT_YEAR} and ${maxYear}.`;
  }
  if (newYear === year) return `${year} is already the year of this song.`;
  return '';
}

/**
 * Sends the confirmed report, then applies its effect on the game.
 * Moving to the DONE step on success guarantees it is never sent twice.
 */
async function submitReport() {
  const report = game.report;
  if (!report || report.busy || report.step !== REPORT_STEP.CONFIRM) return;
  Object.assign(report, { busy: true, error: '' });
  render();

  const body = { action: report.action };
  if (report.action === REPORT_ACTION.CORRECT) body.year = report.newYear;

  try {
    await api.reportSong(report.trackId, body);
  } catch (e) {
    if (game.report !== report) return;
    Object.assign(report, { busy: false, error: e.message });
    render();
    btnReportConfirmNo.focus();
    return;
  }
  if (game.report !== report) return;

  report.step = REPORT_STEP.DONE;
  discardReportedCard(report);
  render();

  if (game.playState === PLAY.PLAYING) {
    await api.pause().catch(e => { report.error = e.message; });
    game.playState = PLAY.IDLE;
  }
  if (report.scoreOwed) {
    await takeBackPoint(report).catch(e => {
      report.error = `The point could not be removed yet: ${e.message}`;
    });
  }
  if (game.report !== report) return;
  report.busy = false;
  render();
  btnReportContinue.focus();
}

/**
 * Removes the reported card from play. The turn does not advance, and the
 * game is left in STARTED so NEW SONG works even if drawing a song fails.
 * @param {Object} report - The report dialog state.
 */
function discardReportedCard(report) {
  if (report.source === REPORT_SOURCE.WRONG) {
    wrongPopup.classList.add('hidden');
  } else {
    const { timeline } = currentPlayer();
    const idx = timeline.findLastIndex(c => !c.isReference && c.track_id === report.trackId);
    if (idx !== -1) timeline.splice(idx, 1);
    report.scoreOwed = true;
  }
  game.currentTrack = null;
  game.lastRevealedTrackId = null;
  game.placedAtIndex = null;
  game.awaitingNextTurn = false;
  game.showAddWildcard = false;
  game.phase = PHASE.STARTED;
}

/** Takes back the point earned by a reported card. Wildcards are kept. */
async function takeBackPoint(report) {
  const data = await api.removeScore();
  if (game.report !== report) return;
  syncPlayersFromResponse(data);
  report.scoreOwed = false;
}

/** Draws the next song for the same player and closes the dialog. */
async function continueAfterReport() {
  const report = game.report;
  if (!report || report.busy || report.step !== REPORT_STEP.DONE) return;
  report.busy = true;
  render();

  const failures = [];
  if (report.scoreOwed) {
    await takeBackPoint(report).catch(e => failures.push(`The point could not be removed: ${e.message}`));
  }
  let track = null;
  try {
    track = await api.getSong();
  } catch (e) {
    failures.push(e.message);
  }
  if (game.report !== report) return;

  game.report = null;
  if (track) {
    game.currentTrack = track;
    game.phase = PHASE.PLACING;
    game.playState = PLAY.IDLE;
  }
  render();
  if (failures.length) showError(failures.join(' '));
  (track ? btnPlayPause : btnNewSong).focus();
}

/** Re-renders the report dialog from game.report. */
function renderReport() {
  const report = game.report;
  reportConfirmPopup.classList.toggle('hidden', !report);

  const step = report?.step ?? REPORT_STEP.CHOOSE;
  reportSteps.forEach(el => el.classList.toggle('hidden', el.dataset.reportStep !== step));
  reportConfirmPopup.setAttribute('aria-labelledby', `report-${step}-heading`);
  const describedBy = {
    [REPORT_STEP.CHOOSE]: 'report-choose-track',
    [REPORT_STEP.CONFIRM]: reportConfirmMessage.id,
    [REPORT_STEP.DONE]: reportDoneMessage.id,
  };
  reportConfirmPopup.setAttribute('aria-describedby', describedBy[step]);

  setText(reportYearError, report?.yearError ?? '');
  reportYearError.classList.toggle('hidden', !report?.yearError);
  reportYearInput.setAttribute('aria-invalid', String(Boolean(report?.yearError)));
  if (report?.yearError) reportYearInput.setAttribute('aria-describedby', reportYearError.id);
  else reportYearInput.removeAttribute('aria-describedby');

  setText(reportError, report?.error ?? '');
  reportError.classList.toggle('hidden', !report?.error);

  reportConfirmPopup.querySelectorAll('button, input').forEach(el => {
    el.disabled = Boolean(report?.busy);
  });
  if (!report) return;

  reportTrackName.textContent = report.name;
  reportTrackArtist.textContent = report.artist;
  reportTrackYear.textContent = report.year;
  reportYearInput.max = report.maxYear;

  const title = document.createElement('em');
  title.textContent = report.name;
  const pointNote = report.source === REPORT_SOURCE.CORRECT ? ' You will lose the point for this card.' : '';

  if (step === REPORT_STEP.CONFIRM) {
    const parts = {
      [REPORT_ACTION.CORRECT]: ['Change the year of ', title, ` from ${report.year} to ${report.newYear}?`],
      [REPORT_ACTION.DELETE]: ['Delete ', title, '? It will be removed from your song library.'],
      [REPORT_ACTION.REVIEW]: ['Report ', title, ' for later review? It will not be played until reviewed.'],
    }[report.action];
    reportConfirmMessage.replaceChildren(...parts, pointNote);
  } else if (step === REPORT_STEP.DONE) {
    const parts = {
      [REPORT_ACTION.CORRECT]: [`Year changed to ${report.newYear}. The song can appear in future games.`],
      [REPORT_ACTION.DELETE]: [title, ' was deleted.'],
      [REPORT_ACTION.REVIEW]: [title, ' was reported for later review.'],
    }[report.action];
    reportDoneMessage.replaceChildren(...parts);
  }
}

btnWrongReport.addEventListener('click', () => {
  if (game.currentTrack) openReport(REPORT_SOURCE.WRONG, game.currentTrack);
});

btnReportCard.addEventListener('click', () => {
  const card = currentPlayer()?.timeline.findLast(
    c => !c.isReference && c.track_id === game.lastRevealedTrackId,
  );
  if (card) openReport(REPORT_SOURCE.CORRECT, card);
});

reportYearForm.addEventListener('submit', (e) => {
  e.preventDefault();
  const report = game.report;
  if (!report || report.busy) return;
  const value = reportYearInput.value;
  report.yearError = validateReportYear(value);
  if (report.yearError) {
    render();
    reportYearInput.focus();
    return;
  }
  report.newYear = Number(value);
  askReportConfirmation(REPORT_ACTION.CORRECT);
});

reportYearInput.addEventListener('input', () => {
  if (!game.report?.yearError) return;
  game.report.yearError = '';
  render();
});

btnReportDelete.addEventListener('click', () => askReportConfirmation(REPORT_ACTION.DELETE));
btnReportReview.addEventListener('click', () => askReportConfirmation(REPORT_ACTION.REVIEW));
btnReportCancel.addEventListener('click', cancelReport);
btnReportConfirmYes.addEventListener('click', submitReport);
btnReportContinue.addEventListener('click', continueAfterReport);

btnReportConfirmNo.addEventListener('click', () => {
  const { action } = game.report;
  Object.assign(game.report, { step: REPORT_STEP.CHOOSE, error: '' });
  render();
  ({
    [REPORT_ACTION.CORRECT]: reportYearInput,
    [REPORT_ACTION.DELETE]: btnReportDelete,
    [REPORT_ACTION.REVIEW]: btnReportReview,
  })[action].focus();
});

// Escape cancels; Tab stays inside the open dialog.
document.addEventListener('keydown', (e) => {
  if (!game.report) return;
  if (e.key === 'Escape') {
    e.preventDefault();
    cancelReport();
  } else if (e.key === 'Tab') {
    const items = Array.from(reportConfirmPopup.querySelectorAll('input, button'))
      .filter(el => !el.disabled && el.offsetParent !== null);
    e.preventDefault();
    if (!items.length) return;
    const idx = items.indexOf(document.activeElement);
    let next = idx + (e.shiftKey ? -1 : 1);
    if (idx === -1) next = e.shiftKey ? items.length - 1 : 0;
    items[(next + items.length) % items.length].focus();
  }
});

// ─── NEXT TURN ─────────────────────────────────────────────────────────────

btnNextTurn.addEventListener('click', async () => {
  btnNextTurn.disabled = true;
  btnReportCard.disabled = true;
  hideError();
  try {
    if (game.playState === PLAY.PLAYING) {
      await api.pause();
      game.playState = PLAY.IDLE;
    }
    const data = await api.nextTurn();
    syncPlayersFromResponse(data);
    game.awaitingNextTurn = false;
    game.lastRevealedTrackId = null;

    game.currentTrack = await api.getSong();
    game.phase = PHASE.PLACING;
    game.placedAtIndex = null;
    game.playState = PLAY.IDLE;
    game.showAddWildcard = false;
    render();
  } catch (e) {
    showError(e.message);
  } finally {
    btnNextTurn.disabled = false;
    btnReportCard.disabled = false;
  }
});

// ─── Drag ──────────────────────────────────────────────────────────────────

function attachDragHandlers(el) {
  el.addEventListener('dragstart', (e) => {
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', 'card');
    el.classList.add('dragging');
  });
  el.addEventListener('dragend', () => el.classList.remove('dragging'));
}

attachDragHandlers(currentCard);

// ─── Render ────────────────────────────────────────────────────────────────

/** Returns indices 0–9 in a uniformly random order (Fisher-Yates). */
function shuffledColors() {
  const arr = [...Array(10).keys()];
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

function render() {
  renderPlayers();
  renderTimeline();
  renderScore();
  wildcardCount.textContent = currentPlayer()?.wildcards ?? 0;
  updateUI();
  renderReport();
}

/**
 * Renders player chips into #players-list.
 * The current player's chip gets the player-chip--current modifier class.
 */
/**
 * Renders player chips into #players-list.
 * The current player's chip gets the player-chip--current modifier class.
 */
function renderPlayers() {
  playersList.innerHTML = '';
  game.players.forEach((p, i) => {
    const isCurrent = i === game.currentPlayerIndex;
    const chip = document.createElement('div');
    chip.className = 'player-chip' + (isCurrent ? ' player-chip--current' : '');
    chip.setAttribute('role', 'listitem');
    if (isCurrent) chip.setAttribute('aria-current', 'true');

    const nameEl = document.createElement('span');
    nameEl.className = 'player-chip__name';
    nameEl.textContent = p.name;

    const scoreEl = document.createElement('span');
    scoreEl.className = 'player-chip__score';
    scoreEl.textContent = `${p.score}/${game.winScore}`;

    chip.appendChild(nameEl);
    chip.appendChild(scoreEl);
    playersList.appendChild(chip);
  });
}

function renderScore() {
  const score = currentPlayer()?.score ?? 0;
  scoreDisplay.innerHTML = '';
  for (let i = 1; i <= game.winScore; i++) {
    const pip = document.createElement('span');
    pip.className = 'score-pip' + (i <= score ? ' filled' : '');
    scoreDisplay.appendChild(pip);
  }
}

function renderTimeline() {
  timelineEl.innerHTML = '';

  const { phase, placedAtIndex } = game;
  const timeline = currentPlayer()?.timeline ?? [];

  const needsTwoRows = timeline.length > 5;
  timelineEl.classList.toggle('timeline--two-row', needsTwoRows);

  let cardCount = 0;
  let rowBreakInserted = false;

  for (let i = 0; i <= timeline.length; i++) {
    if (needsTwoRows && !rowBreakInserted && cardCount === 5) {
      const rowBreak = document.createElement('div');
      rowBreak.className = 'tl-row-break';
      timelineEl.appendChild(rowBreak);
      rowBreakInserted = true;
    }

    if (phase === PHASE.PLACING || (phase === PHASE.PLACED && placedAtIndex !== i)) {
      timelineEl.appendChild(makeDropZone(i));
    } else if (phase === PHASE.PLACED && placedAtIndex === i) {
      timelineEl.appendChild(makePendingCard(false, true));
    } else if (phase === PHASE.WRONG && placedAtIndex === i) {
      timelineEl.appendChild(makePendingCard(true, false));
    }

    if (i < timeline.length) {
      timelineEl.appendChild(makeTimelineCard(timeline[i]));
      cardCount++;
    }
  }
}

function makeDropZone(index) {
  const el = document.createElement('div');
  el.className = 'drop-zone';

  el.addEventListener('dragover', (e) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    el.classList.add('drag-over');
  });
  el.addEventListener('dragleave', () => el.classList.remove('drag-over'));
  el.addEventListener('drop', (e) => {
    e.preventDefault();
    el.classList.remove('drag-over');
    game.placedAtIndex = index;
    game.phase = PHASE.PLACED;
    render();
  });

  return el;
}

function makeTimelineCard(card) {
  const el = document.createElement('div');
  el.className = 'timeline-card ' + (card.isReference ? 'ref-card' : `placed-card placed-card-${card.colorIndex}`);

  const yearEl = document.createElement('div');
  yearEl.className = 'tc-year';
  yearEl.textContent = card.year;
  el.appendChild(yearEl);

  if (card.isReference) {
    const refEl = document.createElement('div');
    refEl.className = 'tc-label';
    refEl.textContent = 'REF';
    el.appendChild(refEl);
  } else {
    const nameEl = document.createElement('div');
    nameEl.className = 'tc-name';
    nameEl.textContent = card.name;
    el.appendChild(nameEl);

    const artistEl = document.createElement('div');
    artistEl.className = 'tc-artist';
    const parts = card.artist ? card.artist.split(/,\s*/) : [];
    artistEl.textContent = parts.length > 2 ? parts.slice(0, 2).join(', ') + '…' : (card.artist || '');
    el.appendChild(artistEl);

    if (card.album) {
      const albumEl = document.createElement('div');
      albumEl.className = 'tc-album';
      albumEl.textContent = card.album;
      el.appendChild(albumEl);
    }
  }

  return el;
}

function makePendingCard(isWrong, isDraggable) {
  const el = document.createElement('div');
  el.className = 'timeline-card pending-card' + (isWrong ? ' wrong-card' : '') + (isDraggable ? ' is-draggable' : '');
  el.innerHTML = '<div class="tc-mystery">?</div>';

  if (isDraggable) {
    el.draggable = true;
    attachDragHandlers(el);
  }

  return el;
}

function updateUI() {
  const { phase } = game;
  const hasSong   = game.currentTrack !== null;
  const wildcards = currentPlayer()?.wildcards ?? 0;
  const wasWonHidden = winScreen.classList.contains('hidden');

  currentCard.classList.toggle('hidden', phase !== PHASE.PLACING);
  currentCard.draggable = phase === PHASE.PLACING;

  songControls.classList.toggle('hidden', !hasSong || phase === PHASE.WRONG);
  btnReveal.disabled = phase !== PHASE.PLACED;
  btnReveal.title = 'Reveal the song year and check your placement';

  btnPlayPause.innerHTML = game.playState === PLAY.PLAYING
    ? '<span class="btn-label"><span aria-hidden="true">⏸</span> PAUSE</span>'
    : '<span class="btn-label"><span aria-hidden="true">▶</span> PLAY</span>';

  btnNewSong.classList.toggle('hidden', phase !== PHASE.STARTED || game.awaitingNextTurn);
  btnNextTurn.classList.toggle('hidden', phase !== PHASE.STARTED || !game.awaitingNextTurn);

  scoreDisplay.classList.toggle('hidden', phase === PHASE.IDLE);

  const isWon = phase === PHASE.WON;
  winScreen.classList.toggle('hidden', !isWon);
  // Move focus into the win dialog when it first becomes visible.
  if (isWon && wasWonHidden) {
    document.getElementById('btn-play-again').focus();
  }

  wildcardDisplay.classList.toggle('hidden', phase === PHASE.IDLE);
  btnReset.classList.toggle('logo-as-home', phase !== PHASE.IDLE && !isWon);
  stagingArea.classList.toggle('hidden', isWon);

  btnSkip.classList.toggle('hidden', !hasSong || phase === PHASE.WRONG);
  btnSkip.disabled = wildcards < 1;
  btnSkip.title = wildcards < 1
    ? 'No wildcards available'
    : 'Skip this song and get a new one (uses 1 wildcard)';

  btnAddWildcard.classList.toggle('hidden', !game.showAddWildcard || isWon);
  btnAddWildcard.title = 'Award a wildcard for naming the song title and artist';

  btnReportCard.classList.toggle('hidden', !(phase === PHASE.STARTED && game.awaitingNextTurn));
}

// ─── Helpers ───────────────────────────────────────────────────────────────

/**
 * Fetches available Spotify devices and populates the device select.
 * Auto-selects the active device and enables the start button if found.
 */
async function loadDevices() {
  try {
    const devices = await api.getDevices();
    const current = deviceSelect.value;
    deviceSelect.innerHTML = '<option value="">Select a device…</option>';
    devices.forEach(d => {
      const opt = document.createElement('option');
      opt.value = d.device_id;
      opt.textContent = d.name + (d.is_active ? ' ✓' : '');
      if (d.device_id === current) opt.selected = true;
      deviceSelect.appendChild(opt);
    });
    if (!deviceSelect.value) {
      const active = devices.find(d => d.is_active);
      if (active) {
        deviceSelect.value = active.device_id;
        await api.setDevice(active.device_id).catch(() => {});
        btnStart.disabled = false;
        btnCatalog.disabled = false;
        if (sessionStorage.getItem('vv-autostart')) {
          sessionStorage.removeItem('vv-autostart');
          btnStart.click();
        }
      }
    }
  } catch {
    showError('Could not load Spotify devices.');
  }
}

/** Sets text only when it changes, so live regions are not re-announced. */
function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

function showError(msg) {
  errorMsg.textContent = msg;
  errorMsg.classList.remove('hidden');
}

function hideError() {
  errorMsg.textContent = '';
  errorMsg.classList.add('hidden');
}

btnCatalog.addEventListener('click', () => { window.location.href = '/catalog.html'; });

deviceSelect.addEventListener('change', async e => {
  const deviceId = e.target.value;
  btnStart.disabled = !deviceId;
  btnCatalog.disabled = !deviceId;
  if (!deviceId) return;
  try {
    await api.setDevice(deviceId);
  } catch {
    showError('Could not select device.');
    btnStart.disabled = true;
    btnCatalog.disabled = true;
  }
});

document.getElementById('btn-refresh-devices').addEventListener('click', loadDevices); // no cached ref needed — event wired once

loadDevices();
