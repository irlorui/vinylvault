const PHASE = Object.freeze({
  IDLE: 'idle', STARTED: 'started', PLACING: 'placing',
  PLACED: 'placed', WRONG: 'wrong', WON: 'won',
});

const PLAY = Object.freeze({
  IDLE: 'idle', PLAYING: 'playing', PAUSED: 'paused',
});

// ─── API client ────────────────────────────────────────────────────────────

const api = {
  async _get(path) {
    const res = await fetch(path);
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? 'Request failed.');
    return res.json();
  },
  async _post(path, body = null) {
    const res = await fetch(path, {
      method: 'POST',
      ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? 'Request failed.');
    return res.json().catch(() => null);
  },
  async _put(path) {
    const res = await fetch(path, { method: 'PUT' });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? 'Request failed.');
    return res.json().catch(() => null);
  },
  referenceYear: () => api._get('/api/reference-year'),
  initPlayers:   (names) => api._post('/api/players/init', { names }),
  nextTurn:      () => api._post('/api/turn/next'),
  addScore:      () => api._post('/api/score/add'),
  removeScore:   () => api._post('/api/score/remove'),
  reportSong:    (trackUri) => api._post(`/api/songs/${encodeURIComponent(trackUri)}/report`),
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

/** Callback stored when a report button is clicked; executed when the user confirms. */
let pendingReportAction = null;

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
  reportConfirmPopup.classList.add('hidden');
  pendingReportAction = null;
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

// ─── WRONG REPORT ──────────────────────────────────────────────────────────

btnWrongReport.addEventListener('click', () => {
  pendingReportAction = async () => {
    btnWrongReport.disabled = true;
    btnWrongCont.disabled = true;
    hideError();
    try {
      const trackUri = game.currentTrack.track_id;
      await api.reportSong(trackUri);
      if (game.playState === PLAY.PLAYING) {
        await api.pause();
        game.playState = PLAY.IDLE;
      }
      // Same player gets a new card — do NOT advance turn
      game.currentTrack = await api.getSong();
      game.phase = PHASE.PLACING;
      game.placedAtIndex = null;
      game.showAddWildcard = false;
      wrongPopup.classList.add('hidden');
      render();
    } catch (e) {
      showError(e.message);
    } finally {
      btnWrongReport.disabled = false;
      btnWrongCont.disabled = false;
    }
  };
  reportConfirmPopup.classList.remove('hidden');
  btnReportConfirmYes.focus();
});

// ─── REPORT CARD (after correct reveal) ────────────────────────────────────

btnReportCard.addEventListener('click', () => {
  pendingReportAction = async () => {
    btnReportCard.disabled = true;
    hideError();
    try {
      const trackUri = game.lastRevealedTrackId;
      // Reverse score and report track in parallel
      const [data] = await Promise.all([
        api.removeScore(),
        api.reportSong(trackUri),
      ]);
      syncPlayersFromResponse(data);

      // Remove the reported card from the current player's timeline
      const cp = currentPlayer();
      const lastIdx = cp.timeline.findLastIndex(c => !c.isReference && c.track_id === trackUri);
      if (lastIdx !== -1) cp.timeline.splice(lastIdx, 1);

      game.awaitingNextTurn = false;
      game.lastRevealedTrackId = null;
      game.showAddWildcard = false;
      if (game.playState === PLAY.PLAYING) {
        await api.pause();
        game.playState = PLAY.IDLE;
      }
      // Same player gets a new card — do NOT advance turn
      game.currentTrack = await api.getSong();
      game.phase = PHASE.PLACING;
      game.placedAtIndex = null;
      render();
    } catch (e) {
      showError(e.message);
    } finally {
      btnReportCard.disabled = false;
    }
  };
  reportConfirmPopup.classList.remove('hidden');
  btnReportConfirmYes.focus();
});

// ─── REPORT CONFIRM ────────────────────────────────────────────────────────

btnReportConfirmYes.addEventListener('click', async () => {
  reportConfirmPopup.classList.add('hidden');
  if (pendingReportAction) {
    const fn = pendingReportAction;
    pendingReportAction = null;
    await fn();
  }
});

btnReportConfirmNo.addEventListener('click', () => {
  reportConfirmPopup.classList.add('hidden');
  pendingReportAction = null;
});

// ─── NEXT TURN ─────────────────────────────────────────────────────────────

btnNextTurn.addEventListener('click', async () => {
  btnNextTurn.disabled = true;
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
