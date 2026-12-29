const PHASE = Object.freeze({
  IDLE: 'idle', STARTED: 'started', PLACING: 'placing',
  PLACED: 'placed', WRONG: 'wrong', WON: 'won', LIGHTNING: 'lightning',
  SOUNDTRACK: 'soundtrack', CLASSICAL: 'classical',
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
  WRONG: 'wrong', CORRECT: 'correct', LIGHTNING: 'lightning',
  SOUNDTRACK: 'soundtrack', CLASSICAL: 'classical',
});

const LIGHTNING_STEP = Object.freeze({
  INTRO: 'intro', GUESS: 'guess', RESULT: 'result',
});

// Steps of the rounds played by ear: soundtrack and classical.
const LISTEN_STEP = Object.freeze({
  INTRO: 'intro', LISTEN: 'listen', RESULT: 'result',
});

const NOBODY = 'nobody'; // "Who got it?" value when no one scores

const MIN_REPORT_YEAR = 1900;
const MIN_CLASSICAL_YEAR = 1600; // for reports of classical pieces only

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
    return Object.assign(new Error(detail || 'Request failed.'), { status: res.status });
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
  // Without an index the current player scores; with one, the turn is unchanged.
  addScore:      (playerIndex) => api._post(
    playerIndex === undefined ? '/api/score/add' : `/api/score/add?player_index=${playerIndex}`,
  ),
  removeScore:   () => api._post('/api/score/remove'),
  reportSong:    (trackUri, body) => api._post(`/api/songs/${encodeURIComponent(trackUri)}/report`, body),
  addWildcard:   () => api._post('/api/wildcard/add'),
  useWildcard:   () => api._post('/api/wildcard/use'),
  getSong:    () => api._get('/api/song'),
  getSoundtrackSong: () => api._get('/api/soundtrack/song'),
  getClassicalSong: () => api._get('/api/classical/song'),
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
  lightning: null,          // open lightning round state, see startLightning()
  lightningEnabled: document.getElementById('lightning-select').value === 'on',
  soundtrack: null,         // open soundtrack round state, see startSoundtrack()
  soundtrackEnabled: document.getElementById('soundtrack-select').value === 'on',
  classical: null,          // open classical round state, see startClassical()
  classicalEnabled: document.getElementById('classical-select').value === 'on',
  classicalBag: [],         // player indices still to be picked, see pickClassicalPlayer()
  lastPicked: null,         // player index of the latest classical pick
  eventDue: false,          // a full round has ended and its event has not opened yet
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
const lightningPopup         = document.getElementById('lightning-popup');
const lightningSteps         = lightningPopup.querySelectorAll('[data-lightning-step]');
const lightningOrder         = document.getElementById('lightning-order');
const lightningRows          = document.getElementById('lightning-rows');
const lightningInputError    = document.getElementById('lightning-input-error');
const lightningError         = document.getElementById('lightning-error');
const lightningTrackName     = document.getElementById('lightning-track-name');
const lightningTrackArtist   = document.getElementById('lightning-track-artist');
const lightningTrackYear     = document.getElementById('lightning-track-year');
const lightningResults       = document.getElementById('lightning-results');
const lightningWinner        = document.getElementById('lightning-winner');
const btnLightningStart      = document.getElementById('btn-lightning-start');
const btnLightningPlay       = document.getElementById('btn-lightning-play');
const btnLightningSubmit     = document.getElementById('btn-lightning-submit');
const btnLightningReport     = document.getElementById('btn-lightning-report');
const btnLightningContinue   = document.getElementById('btn-lightning-continue');
const soundtrackPopup        = document.getElementById('soundtrack-popup');
const soundtrackSteps        = soundtrackPopup.querySelectorAll('[data-soundtrack-step]');
const soundtrackError        = document.getElementById('soundtrack-error');
const soundtrackCover        = document.getElementById('soundtrack-cover');
const soundtrackCaption      = document.getElementById('soundtrack-caption');
const soundtrackTrackName    = document.getElementById('soundtrack-track-name');
const soundtrackTrackArtist  = document.getElementById('soundtrack-track-artist');
const soundtrackTrackYear    = document.getElementById('soundtrack-track-year');
const soundtrackWinner       = document.getElementById('soundtrack-winner');
const soundtrackPicks        = document.getElementById('soundtrack-picks');
const btnSoundtrackStart     = document.getElementById('btn-soundtrack-start');
const btnSoundtrackPlay      = document.getElementById('btn-soundtrack-play');
const btnSoundtrackReveal    = document.getElementById('btn-soundtrack-reveal');
const btnSoundtrackReport    = document.getElementById('btn-soundtrack-report');
const btnSoundtrackContinue  = document.getElementById('btn-soundtrack-continue');
const classicalPopup         = document.getElementById('classical-popup');
const classicalSteps         = classicalPopup.querySelectorAll('[data-classical-step]');
const classicalError         = document.getElementById('classical-error');
const classicalPlayer        = document.getElementById('classical-player');
const classicalListenHeading = document.getElementById('classical-listen-heading');
const classicalResultHeading = document.getElementById('classical-result-heading');
const classicalQuestion      = document.getElementById('classical-question');
const classicalCover         = document.getElementById('classical-cover');
const classicalCaption       = document.getElementById('classical-caption');
const classicalTrackName     = document.getElementById('classical-track-name');
const classicalTrackArtist   = document.getElementById('classical-track-artist');
const classicalTrackYear     = document.getElementById('classical-track-year');
const btnClassicalStart      = document.getElementById('btn-classical-start');
const btnClassicalPlay       = document.getElementById('btn-classical-play');
const btnClassicalReveal     = document.getElementById('btn-classical-reveal');
const btnClassicalReport     = document.getElementById('btn-classical-report');
const btnClassicalMissed     = document.getElementById('btn-classical-missed');
const btnClassicalGotIt      = document.getElementById('btn-classical-got-it');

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

document.getElementById('lightning-select').addEventListener('change', e => {
  game.lightningEnabled = e.target.value === 'on';
});

document.getElementById('soundtrack-select').addEventListener('change', e => {
  game.soundtrackEnabled = e.target.value === 'on';
});

document.getElementById('classical-select').addEventListener('change', e => {
  game.classicalEnabled = e.target.value === 'on';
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
    clearEventProgress();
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
  const { players } = game;
  btnNewSong.disabled = true;
  hideError();
  try {
    if (game.playState === PLAY.PLAYING) {
      await api.pause();
      if (game.players !== players) return;
      game.playState = PLAY.IDLE;
    }

    if (game.awaitingNextTurn) {
      const data = await api.nextTurn();
      if (game.players !== players) return;
      endTurn(data);
    }

    game.lastRevealedTrackId = null;
    const draw = await drawTurn();
    if (draw) openDraw(draw);
  } catch (e) {
    if (game.players === players) showError(e.message);
  } finally {
    btnNewSong.disabled = false;
  }
});

// ─── PLAY / PAUSE ──────────────────────────────────────────────────────────

btnPlayPause.addEventListener('click', async () => {
  if (!game.currentTrack) return;
  hideError();

  try {
    await togglePlayback(game.currentTrack.track_id);
    render();
  } catch (e) {
    showError(e.message);
  }
});

/**
 * Plays, pauses or resumes a track according to game.playState. The new state is
 * dropped if the game was reset while the request was in flight.
 * @param {string} trackId - Track to start when nothing is playing yet.
 */
async function togglePlayback(trackId) {
  const { players, playState } = game;
  if (playState === PLAY.IDLE) await api.play(trackId);
  else if (playState === PLAY.PLAYING) await api.pause();
  else await api.resume();
  if (game.players !== players) return;
  game.playState = playState === PLAY.PLAYING ? PLAY.PAUSED : PLAY.PLAYING;
}

/** Returns the static PLAY/PAUSE button markup for the current play state. */
function playPauseLabel() {
  return game.playState === PLAY.PLAYING
    ? '<span class="btn-label"><span aria-hidden="true">⏸</span> PAUSE</span>'
    : '<span class="btn-label"><span aria-hidden="true">▶</span> PLAY</span>';
}

/**
 * Puts a freshly drawn song into play for the current player.
 * @param {Object} track - A TrackResponse.
 */
function startPlacing(track) {
  game.currentTrack = track;
  game.phase = PHASE.PLACING;
  game.placedAtIndex = null;
  game.playState = PLAY.IDLE;
  game.showAddWildcard = false;
}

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
    player.timeline.splice(game.placedAtIndex, 0, makeSongCard(player, game.currentTrack));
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
      declareWinner(currentPlayer());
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

/**
 * Builds the timeline card for a won song, taking a colour from the player's pool.
 * @param {Object} player - Owner of the timeline the card goes into.
 * @param {Object} track - A TrackResponse.
 * @returns {Object} Timeline card.
 */
function makeSongCard(player, track) {
  return {
    year: parseInt(track.year, 10),
    name: track.name,
    artist: track.artist,
    album: track.album,
    track_id: track.track_id,
    isReference: false,
    colorIndex: player.colorPool.shift() ?? Math.floor(Math.random() * 10),
  };
}

/**
 * Ends the game with the given player as winner; render() shows the win screen.
 * @param {Object} player - The winner, who need not be the current player.
 */
function declareWinner(player) {
  game.phase = PHASE.WON;
  winTitle.textContent = game.players.length > 1 ? `${player.name} wins!` : 'You win!';
  winScoreStat.textContent = `${player.score} / ${game.winScore}`;
}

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
  clearRounds();
  clearEventProgress();
  renderLightning();
  renderSoundtrack();
  renderClassical();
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
    startPlacing(track);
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
    await advanceTurn();
  } finally {
    btnWrongCont.disabled = false;
    btnWrongReport.disabled = false;
  }
});

// ─── REPORT ────────────────────────────────────────────────────────────────

/**
 * Opens the report dialog for a track. Shared by all report buttons.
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
    minYear: source === REPORT_SOURCE.CLASSICAL ? MIN_CLASSICAL_YEAR : MIN_REPORT_YEAR,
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
  const opener = {
    [REPORT_SOURCE.WRONG]: btnWrongReport,
    [REPORT_SOURCE.CORRECT]: btnReportCard,
    [REPORT_SOURCE.LIGHTNING]: btnLightningReport,
    [REPORT_SOURCE.SOUNDTRACK]: btnSoundtrackReport,
    [REPORT_SOURCE.CLASSICAL]: btnClassicalReport,
  }[game.report.source];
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
  const { year, minYear, maxYear } = game.report;
  const error = validateYear(value, minYear, maxYear);
  if (error) return error;
  if (Number(value) === year) return `${year} is already the year of this song.`;
  return '';
}

/**
 * Checks that a typed year has four digits and is in range.
 * @param {string} value - Raw input value.
 * @param {number} minYear - Earliest accepted year.
 * @param {number} maxYear - Latest accepted year.
 * @returns {string} Error message, or "" if the year is valid.
 */
function validateYear(value, minYear, maxYear) {
  if (!/^\d{4}$/.test(value)) return 'Enter a four-digit year.';
  const year = Number(value);
  if (year < minYear || year > maxYear) {
    return `Year must be between ${minYear} and ${maxYear}.`;
  }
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
 * A special round's song has no card or point yet, so the round just
 * stays beneath the dialog until continueAfterReport() replaces it.
 * @param {Object} report - The report dialog state.
 */
function discardReportedCard(report) {
  if (REPORT_ROUNDS[report.source]) return;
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

/**
 * Draws the next song for the same player and closes the dialog. After a report
 * from a special round the song opens a new round of that kind, with the same
 * picked player in a classical one; without a soundtrack or classical song left,
 * it is played as a normal turn.
 */
async function continueAfterReport() {
  const report = game.report;
  if (!report || report.busy || report.step !== REPORT_STEP.DONE) return;
  report.busy = true;
  render();

  const failures = [];
  if (report.scoreOwed) {
    await takeBackPoint(report).catch(e => failures.push(`The point could not be removed: ${e.message}`));
  }
  const round = REPORT_ROUNDS[report.source];
  let phase = round ?? PHASE.PLACING;
  let track = null;
  // A lightning round plays an ordinary song, so it needs no draw of its own.
  if (round && round !== PHASE.LIGHTNING) {
    track = await EVENTS[round].draw().catch(() => null);
    if (!track) phase = PHASE.PLACING;
  }
  if (game.report !== report) return;
  if (!track) {
    try {
      track = await api.getSong();
    } catch (e) {
      failures.push(e.message);
    }
    if (game.report !== report) return;
  }

  const playerIndex = game.classical?.playerIndex;
  game.report = null;
  if (track) {
    clearRounds();
    openDraw({ phase, track }, playerIndex);
  } else {
    if (round) abandonTurnDraw();
    render();
  }
  if (failures.length) showError(failures.join(' '));
  if (!track) btnNewSong.focus();
  else if (phase === PHASE.PLACING) btnPlayPause.focus();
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
  reportYearInput.min = report.minYear;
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

/**
 * The one radio of a group that Tab stops on: the checked one, else the first.
 * @param {HTMLInputElement} radio - Any radio of the group.
 * @param {HTMLElement} dialog - The dialog holding the group.
 */
function radioTabStop(radio, dialog) {
  const group = Array.from(dialog.querySelectorAll('input[type="radio"]'))
    .filter(el => el.name === radio.name);
  return group.find(el => el.checked) ?? group[0];
}

/**
 * Keeps Tab and Shift+Tab inside a dialog.
 * @param {KeyboardEvent} e - A Tab keydown.
 * @param {HTMLElement} dialog - The open dialog.
 */
function trapFocus(e, dialog) {
  const items = Array.from(dialog.querySelectorAll('input, select, button'))
    // :disabled also covers controls inside a disabled fieldset.
    .filter(el => !el.matches(':disabled') && el.offsetParent !== null)
    .filter(el => el.type !== 'radio' || el === radioTabStop(el, dialog));
  e.preventDefault();
  if (!items.length) return;
  const idx = items.indexOf(document.activeElement);
  let next = idx + (e.shiftKey ? -1 : 1);
  if (idx === -1) next = e.shiftKey ? items.length - 1 : 0;
  items[(next + items.length) % items.length].focus();
}

// The report dialog sits above the special rounds, so it takes the keys first.
// Escape cancels a report but never closes a round.
document.addEventListener('keydown', (e) => {
  const dialog = (game.report && reportConfirmPopup)
    || (game.lightning && lightningPopup)
    || (game.soundtrack && soundtrackPopup)
    || (game.classical && classicalPopup);
  if (!dialog) return;
  if (e.key === 'Escape') {
    e.preventDefault();
    cancelReport();
  } else if (e.key === 'Tab') {
    trapFocus(e, dialog);
  }
});

// ─── NEXT TURN ─────────────────────────────────────────────────────────────

/**
 * Ends the current turn, then opens the due event or draws the next song.
 * If the turn cannot be advanced the screen is left as is for a retry. If it
 * advanced but drawing failed, falls back to STARTED so no player is skipped.
 */
async function advanceTurn() {
  const { players } = game;
  let turnAdvanced = false;
  hideError();
  try {
    if (game.playState === PLAY.PLAYING) {
      await api.pause();
      if (game.players !== players) return;
      game.playState = PLAY.IDLE;
    }
    const data = await api.nextTurn();
    if (game.players !== players) return;
    turnAdvanced = true;
    endTurn(data);
    game.lastRevealedTrackId = null;

    const draw = await drawTurn();
    if (!draw) return;
    wrongPopup.classList.add('hidden');
    openDraw(draw);
  } catch (e) {
    if (game.players !== players) return;
    if (turnAdvanced) {
      wrongPopup.classList.add('hidden');
      abandonTurnDraw();
      render();
      btnNewSong.focus();
    }
    showError(e.message);
  }
}

/**
 * Applies a turn change. A turn that comes back to the first player completes a
 * full round, which makes one event due (2+ players).
 * @param {Object} data - The PlayersResponse of the turn change.
 */
function endTurn(data) {
  syncPlayersFromResponse(data);
  game.awaitingNextTurn = false;
  if (game.players.length > 1 && game.currentPlayerIndex === 0) game.eventDue = true;
}

/**
 * Draws what the current player gets next. A due event tries the enabled types
 * in random order until one has a song, and otherwise gives a normal turn. It
 * stays due after a failed request, and is dropped when no type has songs left.
 * @returns {Promise<?{phase: string, track: Object}>} Null if the game was reset.
 * @throws {Error} If not even a normal song can be drawn.
 */
async function drawTurn() {
  const { players } = game;
  if (game.eventDue) {
    const types = shuffle(Object.keys(EVENTS).filter(phase => EVENTS[phase].enabled()));
    let failed = false;
    for (const phase of types) {
      try {
        const track = await EVENTS[phase].draw();
        return game.players === players ? { phase, track } : null;
      } catch (e) {
        if (game.players !== players) return null;
        failed ||= e.status !== 404; // 404 means there is no song left
      }
    }
    if (!failed) game.eventDue = false;
  }
  const track = await api.getSong();
  return game.players === players ? { phase: PHASE.PLACING, track } : null;
}

/**
 * Puts a drawn song on screen, as a normal turn or as a special round.
 * @param {{phase: string, track: Object}} draw - PHASE.PLACING or a round's phase.
 * @param {number} [playerIndex] - Keeps the picked player of a classical round.
 */
function openDraw({ phase, track }, playerIndex) {
  if (phase === PHASE.PLACING) {
    startPlacing(track);
    render();
    return;
  }
  game.eventDue = false;
  EVENTS[phase].start(track, playerIndex);
  render();
  EVENTS[phase].startButton.focus();
}

/** Leaves the current player with no song in play, so NEW SONG draws one. */
function abandonTurnDraw() {
  clearRounds();
  game.currentTrack = null;
  game.placedAtIndex = null;
  game.awaitingNextTurn = false;
  game.showAddWildcard = false;
  game.playState = PLAY.IDLE;
  game.phase = PHASE.STARTED;
}

btnNextTurn.addEventListener('click', async () => {
  btnNextTurn.disabled = true;
  btnReportCard.disabled = true;
  try {
    await advanceTurn();
  } finally {
    btnNextTurn.disabled = false;
    btnReportCard.disabled = false;
  }
});

// ─── SPECIAL ROUNDS ────────────────────────────────────────────────────────

/** The special rounds, keyed by phase: one of them follows every full round. */
const EVENTS = Object.freeze({
  [PHASE.LIGHTNING]: {
    enabled: () => game.lightningEnabled,
    draw: () => api.getSong(),
    start: (track) => startLightning(track),
    startButton: btnLightningStart,
  },
  [PHASE.SOUNDTRACK]: {
    enabled: () => game.soundtrackEnabled,
    draw: () => api.getSoundtrackSong(),
    start: (track) => startSoundtrack(track),
    startButton: btnSoundtrackStart,
  },
  [PHASE.CLASSICAL]: {
    enabled: () => game.classicalEnabled,
    draw: () => api.getClassicalSong(),
    start: (track, playerIndex) => startClassical(track, playerIndex),
    startButton: btnClassicalStart,
  },
});

/** Which round a report came from; card reports are not listed. */
const REPORT_ROUNDS = Object.freeze({
  [REPORT_SOURCE.LIGHTNING]: PHASE.LIGHTNING,
  [REPORT_SOURCE.SOUNDTRACK]: PHASE.SOUNDTRACK,
  [REPORT_SOURCE.CLASSICAL]: PHASE.CLASSICAL,
});

/** Drops any open special round. */
function clearRounds() {
  game.lightning = null;
  game.soundtrack = null;
  game.classical = null;
}

/** Forgets the due event and the player picks, for a new game. */
function clearEventProgress() {
  game.eventDue = false;
  game.classicalBag = [];
  game.lastPicked = null;
}

/**
 * Plays or pauses the song of a special round.
 * @param {Object|null} round - game.lightning, game.soundtrack or game.classical.
 */
async function toggleRoundPlayback(round) {
  if (!round || round.busy) return;
  Object.assign(round, { busy: true, error: '' });
  render();
  try {
    await togglePlayback(round.track.track_id);
  } catch (e) {
    round.error = e.message;
  }
  if (![game.lightning, game.soundtrack, game.classical].includes(round)) return;
  round.busy = false;
  render();
}

/**
 * Closes a special round: gives the winner the point and the card, then either
 * ends the game or draws the next song for the current player. A failed score
 * request keeps the result open for a retry; once it succeeds the round stays
 * busy until it is gone, so it cannot score twice.
 * @param {string} key - Which round in game: 'lightning', 'soundtrack' or 'classical'.
 * @param {number|null} playerIndex - The winner, or null if nobody scores.
 */
async function closeRound(key, playerIndex) {
  const round = game[key];
  Object.assign(round, { busy: true, error: '' });
  render();

  if (game.playState === PLAY.PLAYING) {
    // A failed pause must not block the point; the next song replaces the audio.
    await api.pause().catch(() => {});
    if (game[key] !== round) return;
    game.playState = PLAY.IDLE;
  }

  if (playerIndex !== null) {
    let data;
    try {
      data = await api.addScore(playerIndex);
    } catch (e) {
      if (game[key] !== round) return;
      Object.assign(round, { busy: false, error: `The point could not be added: ${e.message}` });
      render();
      return;
    }
    if (game[key] !== round) return;
    syncPlayersFromResponse(data);

    const player = game.players[playerIndex];
    const card = makeSongCard(player, round.track);
    const later = player.timeline.findIndex(c => c.year > card.year);
    player.timeline.splice(later === -1 ? player.timeline.length : later, 0, card);

    if (player.score >= game.winScore) {
      game[key] = null;
      declareWinner(player);
      render();
      return;
    }
  }

  let track;
  try {
    track = await api.getSong();
  } catch (e) {
    if (game[key] !== round) return;
    abandonTurnDraw();
    render();
    showError(e.message);
    btnNewSong.focus();
    return;
  }
  if (game[key] !== round) return;
  game[key] = null;
  startPlacing(track);
  render();
  btnPlayPause.focus();
}

// ─── LIGHTNING ROUND ───────────────────────────────────────────────────────

/**
 * Opens a lightning round on its INTRO step with a new random guessing order.
 * The song is kept in game.lightning so the regular controls never see it.
 * @param {Object} track - A TrackResponse.
 */
function startLightning(track) {
  game.phase = PHASE.LIGHTNING;
  game.currentTrack = null;
  game.placedAtIndex = null;
  game.playState = PLAY.IDLE;
  game.showAddWildcard = false;
  game.lightning = {
    track,
    order: shuffle([...game.players.keys()]), // player indices, in guessing order
    guesses: [],                              // years, parallel to order
    step: LIGHTNING_STEP.INTRO,
    inputError: '',
    error: '',
    busy: false,                              // a request is in flight
  };
}

/**
 * Position in the guessing order of the highest guess not after the real year,
 * or -1 if every guess is later.
 */
function lightningWinnerPosition(round) {
  const year = parseInt(round.track.year, 10);
  const best = Math.max(...round.guesses.filter(guess => guess <= year));
  return round.guesses.indexOf(best);
}

/**
 * Locks the guess of the player whose turn it is to guess.
 * @param {HTMLInputElement} input - That player's year input.
 */
function lockGuess(input) {
  const round = game.lightning;
  if (!round || round.step !== LIGHTNING_STEP.GUESS) return;

  const value = input.value.trim();
  const year = Number(value);
  const taken = round.guesses.indexOf(year);
  round.inputError = validateYear(value, MIN_REPORT_YEAR, new Date().getFullYear())
    || (taken === -1 ? '' : `${game.players[round.order[taken]].name} already guessed ${year}.`);

  if (round.inputError) {
    render();
    input.focus();
    lightningInputError.scrollIntoView({ block: 'nearest' });
    return;
  }
  input.value = value;
  round.guesses.push(year);
  render();
  const next = lightningRows.querySelectorAll('input')[round.guesses.length];
  (next ?? btnLightningSubmit).focus();
}

/** Closes the round, scoring the winning guess if there is one. */
function continueLightning() {
  const round = game.lightning;
  if (!round || round.busy || game.report || round.step !== LIGHTNING_STEP.RESULT) return;
  const position = lightningWinnerPosition(round);
  closeRound('lightning', position === -1 ? null : round.order[position]);
}

/**
 * Builds the guessing order list and one guess form per player. Runs once per
 * round so that later renders never wipe typed text or move focus.
 * @param {Object|null} round - game.lightning.
 */
function buildLightningRound(round) {
  const names = round ? round.order.map(i => game.players[i].name) : [];

  lightningOrder.replaceChildren(...names.map(name => {
    const item = document.createElement('li');
    item.textContent = name;
    return item;
  }));

  lightningRows.replaceChildren(...names.map((name, position) => {
    const item = document.createElement('li');
    const form = document.createElement('form');
    form.className = 'lightning-row';
    form.noValidate = true;

    const label = document.createElement('label');
    label.className = 'lightning-name';
    label.htmlFor = `lightning-guess-${position}`;
    label.textContent = name;

    const input = document.createElement('input');
    input.id = label.htmlFor;
    input.className = 'lightning-input';
    input.type = 'text';
    input.inputMode = 'numeric';
    input.autocomplete = 'off';
    input.placeholder = 'Year';

    const ok = document.createElement('button');
    ok.type = 'submit';
    ok.className = 'btn-report-secondary lightning-ok';
    ok.textContent = 'OK';
    ok.setAttribute('aria-label', `Lock the guess of ${name}`);

    const locked = document.createElement('span');
    locked.className = 'lightning-locked';
    locked.textContent = 'LOCKED';

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      lockGuess(input);
    });
    input.addEventListener('input', () => {
      if (!game.lightning?.inputError) return;
      game.lightning.inputError = '';
      render();
    });

    form.append(label, input, ok, locked);
    item.appendChild(form);
    return item;
  }));
}

/** Re-renders the lightning dialog from game.lightning. */
function renderLightning() {
  const round = game.lightning;
  lightningPopup.classList.toggle('hidden', !round);
  if (lightningRows.round !== round) {
    buildLightningRound(round);
    lightningRows.round = round;
  }

  const step = round?.step ?? LIGHTNING_STEP.INTRO;
  lightningSteps.forEach(el => el.classList.toggle('hidden', el.dataset.lightningStep !== step));
  lightningPopup.setAttribute('aria-labelledby', `lightning-${step}-heading`);

  setText(lightningInputError, round?.inputError ?? '');
  lightningInputError.classList.toggle('hidden', !round?.inputError);
  setText(lightningError, round?.error ?? '');
  lightningError.classList.toggle('hidden', !round?.error);

  // aria-disabled rather than disabled, so a busy button keeps keyboard focus.
  [btnLightningPlay, btnLightningReport, btnLightningContinue].forEach(btn => {
    btn.setAttribute('aria-disabled', String(Boolean(round?.busy)));
  });
  btnLightningPlay.innerHTML = playPauseLabel();

  lightningRows.querySelectorAll('.lightning-row').forEach((row, position) => {
    const input = row.querySelector('input');
    const locked = position < round.guesses.length;
    const active = position === round.guesses.length;
    const invalid = active && Boolean(round.inputError);

    row.classList.toggle('lightning-row--locked', locked);
    input.disabled = !active;
    row.querySelector('button').disabled = !active;
    input.setAttribute('aria-invalid', String(invalid));
    if (invalid) input.setAttribute('aria-describedby', lightningInputError.id);
    else input.removeAttribute('aria-describedby');
  });
  btnLightningSubmit.disabled = !round || round.guesses.length < round.order.length;

  // The answer is only written to the page once everyone has guessed.
  const reveal = step === LIGHTNING_STEP.RESULT;
  setText(lightningTrackName, reveal ? round.track.name : '');
  setText(lightningTrackArtist, reveal ? round.track.artist : '');
  setText(lightningTrackYear, reveal ? String(round.track.year) : '');

  const winner = reveal ? lightningWinnerPosition(round) : -1;
  lightningResults.replaceChildren(...(reveal ? round.order : []).map((playerIndex, position) => {
    const item = document.createElement('li');
    const name = document.createElement('span');
    name.className = 'lightning-name';
    name.textContent = game.players[playerIndex].name;
    const year = document.createElement('span');
    year.className = 'lightning-guess';
    year.textContent = round.guesses[position];
    item.append(name, year);

    if (position === winner) {
      item.className = 'lightning-result--winner';
      const tag = document.createElement('span');
      tag.className = 'lightning-winner-tag';
      tag.textContent = round.guesses[position] === parseInt(round.track.year, 10)
        ? '✓ CORRECT'
        : '✓ CLOSEST';
      item.appendChild(tag);
    }
    return item;
  }));

  let verdict = '';
  if (reveal) {
    verdict = winner === -1
      ? 'Everyone guessed too late. Nobody scores.'
      : `${game.players[round.order[winner]].name} wins the round!`;
  }
  setText(lightningWinner, verdict);
}

btnLightningStart.addEventListener('click', () => {
  if (!game.lightning) return;
  game.lightning.step = LIGHTNING_STEP.GUESS;
  render();
  btnLightningPlay.focus();
});

btnLightningSubmit.addEventListener('click', () => {
  const round = game.lightning;
  if (!round || round.guesses.length < round.order.length) return;
  Object.assign(round, { step: LIGHTNING_STEP.RESULT, inputError: '' });
  render();
  // Start at the top so a short screen shows the answer before the buttons.
  btnLightningContinue.focus({ preventScroll: true });
  lightningPopup.scrollTop = 0;
});

btnLightningPlay.addEventListener('click', () => toggleRoundPlayback(game.lightning));
btnLightningContinue.addEventListener('click', continueLightning);
btnLightningReport.addEventListener('click', () => {
  const round = game.lightning;
  if (round && !round.busy) openReport(REPORT_SOURCE.LIGHTNING, round.track);
});

// ─── SOUNDTRACK ROUND ──────────────────────────────────────────────────────

/**
 * Preloads a round's cover detached from the page, so no part of the answer is
 * in the DOM before the reveal. round.cover stays null if there is none.
 * @param {Object} round - Round state holding the track.
 * @param {Function} rerender - Renders the round again if the image fails.
 */
function preloadCover(round, rerender) {
  if (!round.track.image_url) return;
  const cover = new Image(640, 640);
  cover.addEventListener('error', () => {
    round.cover = null;
    rerender();
  });
  cover.src = round.track.image_url;
  round.cover = cover;
}

/**
 * Writes a round's answer into its result step, or empties it before the reveal.
 * @param {{cover: Element, caption: Element, name: Element, artist: Element,
 *   year: Element}} els - The answer elements of the round.
 * @param {Object|null} round - Round state.
 * @param {boolean} reveal - Whether the answer may be shown.
 * @param {string} caption - Main answer text, also the alt text of the cover.
 */
function renderAnswer(els, round, reveal, caption) {
  setText(els.caption, reveal ? caption : '');
  setText(els.name, reveal ? round.track.name : '');
  setText(els.artist, reveal ? round.track.artist : '');
  setText(els.year, reveal ? String(round.track.year) : '');

  const cover = reveal ? round.cover : null;
  els.cover.classList.toggle('hidden', !cover);
  if (!cover) {
    els.cover.replaceChildren();
  } else if (cover.parentNode !== els.cover) {
    cover.alt = caption;
    els.cover.replaceChildren(cover);
  }
}

/**
 * Opens a soundtrack round on its INTRO step.
 * @param {Object} track - A soundtrack song: TrackResponse plus image_url and media_title.
 */
function startSoundtrack(track) {
  game.phase = PHASE.SOUNDTRACK;
  game.currentTrack = null;
  game.placedAtIndex = null;
  game.playState = PLAY.IDLE;
  game.showAddWildcard = false;
  const round = {
    track,
    cover: null,        // preloaded <img>, or null if there is none to show
    step: LISTEN_STEP.INTRO,
    winner: '',         // "Who got it?" value: '', a player index or NOBODY
    error: '',
    busy: false,        // a request is in flight
  };
  preloadCover(round, () => {
    if (game.soundtrack === round) renderSoundtrack();
  });
  game.soundtrack = round;
}

/**
 * Builds the "Who got it?" radio pills, one per player plus Nobody. Runs once
 * per round so that later renders never reset the choice or move focus.
 * @param {Object|null} round - game.soundtrack.
 */
function buildSoundtrackWinners(round) {
  const choices = round
    ? [...game.players.map((p, i) => [String(i), p.name]), [NOBODY, 'Nobody']]
    : [];
  soundtrackPicks.replaceChildren(...choices.map(([value, text]) => {
    const pick = document.createElement('label');
    pick.className = 'round-pick';

    const input = document.createElement('input');
    input.type = 'radio';
    input.name = 'soundtrack-winner';
    input.value = value;
    input.checked = round.winner === value;

    const name = document.createElement('span');
    name.textContent = text;

    pick.append(input, name);
    return pick;
  }));
}

/** Re-renders the soundtrack dialog from game.soundtrack. */
function renderSoundtrack() {
  const round = game.soundtrack;
  soundtrackPopup.classList.toggle('hidden', !round);
  if (soundtrackPicks.round !== round) {
    buildSoundtrackWinners(round);
    soundtrackPicks.round = round;
  }

  const step = round?.step ?? LISTEN_STEP.INTRO;
  soundtrackSteps.forEach(el => el.classList.toggle('hidden', el.dataset.soundtrackStep !== step));
  soundtrackPopup.setAttribute('aria-labelledby', `soundtrack-${step}-heading`);

  setText(soundtrackError, round?.error ?? '');
  soundtrackError.classList.toggle('hidden', !round?.error);

  // aria-disabled rather than disabled, so a busy button keeps keyboard focus.
  btnSoundtrackPlay.setAttribute('aria-disabled', String(Boolean(round?.busy)));
  btnSoundtrackReport.setAttribute('aria-disabled', String(Boolean(round?.busy)));
  btnSoundtrackContinue.setAttribute('aria-disabled', String(Boolean(round?.busy) || !round?.winner));
  soundtrackWinner.disabled = Boolean(round?.busy);
  btnSoundtrackPlay.innerHTML = playPauseLabel();

  // The answer is only written to the page once it is revealed.
  const reveal = step === LISTEN_STEP.RESULT;
  renderAnswer({
    cover: soundtrackCover,
    caption: soundtrackCaption,
    name: soundtrackTrackName,
    artist: soundtrackTrackArtist,
    year: soundtrackTrackYear,
  }, round, reveal, round?.track.media_title || round?.track.album || '');
}

btnSoundtrackStart.addEventListener('click', () => {
  if (!game.soundtrack) return;
  game.soundtrack.step = LISTEN_STEP.LISTEN;
  render();
  btnSoundtrackPlay.focus();
});

btnSoundtrackPlay.addEventListener('click', () => toggleRoundPlayback(game.soundtrack));

btnSoundtrackReveal.addEventListener('click', () => {
  const round = game.soundtrack;
  if (!round || round.step !== LISTEN_STEP.LISTEN) return;
  round.step = LISTEN_STEP.RESULT;
  render();
  // Start at the top so a short screen shows the answer before the buttons.
  soundtrackPicks.querySelector('input').focus({ preventScroll: true });
  soundtrackPopup.scrollTop = 0;
});

soundtrackWinner.addEventListener('change', (e) => {
  if (!game.soundtrack) return;
  game.soundtrack.winner = e.target.value;
  render();
});

btnSoundtrackContinue.addEventListener('click', () => {
  const round = game.soundtrack;
  if (!round || round.busy || game.report || round.step !== LISTEN_STEP.RESULT) return;
  if (!round.winner) return;
  closeRound('soundtrack', round.winner === NOBODY ? null : Number(round.winner));
});

btnSoundtrackReport.addEventListener('click', () => {
  const round = game.soundtrack;
  if (round && !round.busy) openReport(REPORT_SOURCE.SOUNDTRACK, round.track);
});

// ─── CLASSICAL MUSIC ROUND ─────────────────────────────

/**
 * Takes the next player from a shuffled bag, so nobody is picked twice until
 * everyone has been, nor twice in a row when the bag is refilled.
 * @returns {number} Player index.
 */
function pickClassicalPlayer() {
  if (!game.classicalBag.length) {
    const bag = shuffle([...game.players.keys()]);
    // Picks come off the end of the bag.
    if (bag.length > 1 && bag.at(-1) === game.lastPicked) bag.unshift(bag.pop());
    game.classicalBag = bag;
  }
  game.lastPicked = game.classicalBag.pop();
  return game.lastPicked;
}

/**
 * Opens a classical round on its INTRO step.
 * @param {Object} track - A classical piece; media_title is the composer.
 * @param {number} [playerIndex] - Who answers; picked from the bag if omitted.
 */
function startClassical(track, playerIndex = pickClassicalPlayer()) {
  game.phase = PHASE.CLASSICAL;
  game.currentTrack = null;
  game.placedAtIndex = null;
  game.playState = PLAY.IDLE;
  game.showAddWildcard = false;
  const round = {
    track,
    playerIndex,        // the only player who may answer
    cover: null,        // preloaded <img>, or null if there is none to show
    step: LISTEN_STEP.INTRO,
    error: '',
    busy: false,        // a request is in flight
  };
  preloadCover(round, () => {
    if (game.classical === round) renderClassical();
  });
  game.classical = round;
}

/** Re-renders the classical dialog from game.classical. */
function renderClassical() {
  const round = game.classical;
  classicalPopup.classList.toggle('hidden', !round);

  const step = round?.step ?? LISTEN_STEP.INTRO;
  classicalSteps.forEach(el => el.classList.toggle('hidden', el.dataset.classicalStep !== step));
  classicalPopup.setAttribute('aria-labelledby', `classical-${step}-heading`);

  setText(classicalError, round?.error ?? '');
  classicalError.classList.toggle('hidden', !round?.error);

  const name = round ? game.players[round.playerIndex].name : '';
  setText(classicalPlayer, name);
  setText(classicalListenHeading, round ? `${name}, who is the composer?` : '');
  setText(classicalQuestion, round ? `Did ${name} get it?` : '');

  // aria-disabled rather than disabled, so a busy button keeps keyboard focus.
  [btnClassicalPlay, btnClassicalReport, btnClassicalMissed, btnClassicalGotIt].forEach(btn => {
    btn.setAttribute('aria-disabled', String(Boolean(round?.busy)));
  });
  btnClassicalPlay.innerHTML = playPauseLabel();

  // The answer is only written to the page once it is revealed.
  renderAnswer({
    cover: classicalCover,
    caption: classicalCaption,
    name: classicalTrackName,
    artist: classicalTrackArtist,
    year: classicalTrackYear,
  }, round, step === LISTEN_STEP.RESULT, round?.track.media_title || round?.track.artist || '');
}

/**
 * Closes the round after the picked player's answer.
 * @param {boolean} gotIt - Whether the answer was right.
 */
function answerClassical(gotIt) {
  const round = game.classical;
  if (!round || round.busy || game.report || round.step !== LISTEN_STEP.RESULT) return;
  closeRound('classical', gotIt ? round.playerIndex : null);
}

btnClassicalStart.addEventListener('click', () => {
  if (!game.classical) return;
  game.classical.step = LISTEN_STEP.LISTEN;
  render();
  btnClassicalPlay.focus();
});

btnClassicalPlay.addEventListener('click', () => toggleRoundPlayback(game.classical));

btnClassicalReveal.addEventListener('click', () => {
  const round = game.classical;
  if (!round || round.step !== LISTEN_STEP.LISTEN) return;
  round.step = LISTEN_STEP.RESULT;
  render();
  // The heading takes focus, so a repeated Enter cannot press a scoring button.
  classicalResultHeading.focus({ preventScroll: true });
  classicalPopup.scrollTop = 0;
});

btnClassicalGotIt.addEventListener('click', () => answerClassical(true));
btnClassicalMissed.addEventListener('click', () => answerClassical(false));
btnClassicalReport.addEventListener('click', () => {
  const round = game.classical;
  if (round && !round.busy) openReport(REPORT_SOURCE.CLASSICAL, round.track);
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

/** Returns indices 0–9 in a uniformly random order. */
function shuffledColors() {
  return shuffle([...Array(10).keys()]);
}

/** Shuffles an array in place (Fisher-Yates) and returns it. */
function shuffle(arr) {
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
  renderLightning();
  renderSoundtrack();
  renderClassical();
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

  const hasPending = phase === PHASE.PLACED || phase === PHASE.WRONG;
  const needsTwoRows = timeline.length + (hasPending ? 1 : 0) > 5;
  timelineEl.classList.toggle('timeline--two-row', needsTwoRows);

  let row = timelineEl;
  let cardsInRow = 0;

  // A card and the drop zone or spacer before it always go in the same row.
  const appendCard = (card, lead) => {
    if (needsTwoRows && (row === timelineEl || cardsInRow === 5)) {
      row = document.createElement('div');
      row.className = 'tl-row';
      timelineEl.appendChild(row);
      cardsInRow = 0;
    }
    if (lead) row.appendChild(lead);
    row.appendChild(card);
    cardsInRow++;
  };

  // While PLACED, spacers stand in for the missing drop zones to keep columns aligned.
  const makeLead = () => (needsTwoRows && phase === PHASE.PLACED ? makeSpacer() : null);

  for (let i = 0; i <= timeline.length; i++) {
    let lead = null;

    if (hasPending && placedAtIndex === i) {
      const isWrong = phase === PHASE.WRONG;
      appendCard(makePendingCard(isWrong, !isWrong), makeLead());
      lead = makeLead();
    } else if (phase === PHASE.PLACING || phase === PHASE.PLACED) {
      lead = makeDropZone(i);
    }

    if (i < timeline.length) {
      appendCard(makeTimelineCard(timeline[i]), lead);
    } else if (lead?.classList.contains('drop-zone')) {
      // The trailing drop zone stays in the last card's row.
      row.appendChild(lead);
    }
  }
}

function makeSpacer() {
  const el = document.createElement('div');
  el.className = 'tl-spacer';
  el.setAttribute('aria-hidden', 'true');
  return el;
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

  btnPlayPause.innerHTML = playPauseLabel();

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
