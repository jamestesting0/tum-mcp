import data from '../../data.mjs';
import { askAvailable, pinMedia, setRoute, node, studyText, append, button } from '../shell/dom.mjs';
import { iconGlyph } from '../shell/navigation.mjs';

// The local preview builds the index on request; a published site carries it as a file.
let tracks = [], playlistName = '', volumes = 1;
export async function loadAudio() {
  try {
    const options = { signal: AbortSignal.timeout(10000) };
    if (!data.hosted) options.cache = 'no-store';
    const response = await fetch('audio/index.json', options);
    const value = response.ok ? await response.json() : null;
    if (Array.isArray(value?.tracks)) {
      tracks = value.tracks.map(item => {
        const previous = tracks.find(other => other.stem === item.stem);
        if (previous && previous.mediaRevision === item.mediaRevision && previous.revision === item.revision) return previous;
        return pinMedia(item);
      });
      recoverCompletions();
    }
    // The preview names the download in its header; a static host needs the name here.
    playlistName = typeof value?.download === 'string' ? value.download : '';
    volumes = value?.download === false ? 0
      : Number.isInteger(value?.volumes) && value.volumes > 1 && value.volumes <= 999 ? value.volumes : 1;
  } catch { /* opened without the local preview */ }
  return tracks;
}
export const hasAudio = () => tracks.length > 0;

const PLAYLISTS = [
  { key: 'lessons', kind: 'study', label: 'Lessons', singular: 'Lesson' },
  { key: 'exam', kind: 'exam', label: 'Exam', singular: 'Exam' },
  { key: 'exercises', kind: 'exercises', label: 'Exercises', singular: 'Exercise walkthrough' },
];
const playlistByKey = key => PLAYLISTS.find(item => item.key === key || item.kind === key) || PLAYLISTS[0];
function playlistOf(track) {
  if (!track) return PLAYLISTS[0];
  if (track.mode === 'study') return PLAYLISTS[0];
  if (track.mode === 'revision') return PLAYLISTS[1];
  if (track.mode === 'walkthrough') return PLAYLISTS[2];
  return PLAYLISTS.find(item => item.kind === track.kind) || PLAYLISTS[0];
}
function populatedPlaylists() {
  return PLAYLISTS.filter(pl => tracks.some(track => playlistOf(track).key === pl.key));
}
// Canonical per-playlist track order: plan order, keeping multi-part series parts consecutive in order.
function playlistTracks(key) {
  const pl = playlistByKey(key);
  const raw = tracks.filter(track => playlistOf(track).key === pl.key);
  const ordered = [], seenSeries = new Set();
  for (const track of raw) {
    const sk = track.series?.key;
    if (!sk) { ordered.push(track); continue; }
    if (seenSeries.has(sk)) continue;
    seenSeries.add(sk);
    ordered.push(...raw.filter(item => item.series?.key === sk).sort((a, b) => a.series.part - b.series.part));
  }
  return ordered;
}
function seriesOf(track) {
  if (!track?.series?.key) return [];
  return tracks.filter(item => item.series?.key === track.series.key).sort((a, b) => a.series.part - b.series.part);
}
function adjacentTrack(track, delta) {
  if (!track) return null;
  const list = playlistTracks(playlistOf(track).key);
  const index = list.indexOf(track);
  return index >= 0 ? list[index + delta] || null : null;
}
const prevTrack = track => adjacentTrack(track, -1);
const nextTrack = track => adjacentTrack(track, 1);

function withMode(track, text) {
  const label = track.mode === 'preview' ? 'Preview' : track.mode === 'walkthrough' ? 'Walkthrough' : '';
  return label && text ? `${label} · ${text}` : label || text;
}

const partLabel = track => (track?.series ? `Part ${track.series.part} of ${track.series.total}` : '');
const partShort = track => (track?.series ? `Part ${track.series.part}/${track.series.total}` : '');
const trackLink = track => `#audio/${encodeURIComponent(track.stem)}`;
const playlistLink = key => `#audio?type=${encodeURIComponent(key)}`;

function clock(seconds) {
  const whole = Math.max(0, Math.floor(seconds || 0));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}
const minutes = seconds => `${Math.max(1, Math.round((seconds || 0) / 60))} min`;
const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;

// Where each track stopped and which version was heard, per course; speed is shared with videos.
const stateKey = `course-app:${data.course.identity}:audio:v1`, prefsKey = 'study-space:player';
function readJson(key) { try { const value = JSON.parse(localStorage.getItem(key)); return value && typeof value === 'object' ? value : {}; } catch { return {}; } }
const state = readJson(stateKey);
state.tracks = state.tracks && typeof state.tracks === 'object' ? state.tracks : {};
function saveState(track, previous) {
  try {
    const saved = readJson(stateKey).tracks || {};
    const entries = { ...state.tracks, ...saved };
    if (track) {
      // A reload after an edit can replace the entry it read. A late pause from
      // an older player cannot overwrite progress already saved by a newer tab.
      const version = saved[track.stem]?.mediaRevision;
      if (version && version !== previous?.mediaRevision && version !== track.mediaRevision) return;
      entries[track.stem] = state.tracks[track.stem];
    }
    localStorage.setItem(stateKey, JSON.stringify({ ...state, tracks: entries }));
  } catch { /* lasts for this page */ }
}
function heard(track) { const entry = track ? state.tracks[track.stem] : null; return entry && entry.revision === track.revision ? entry : null; }
function updated(track) { const entry = track ? state.tracks[track.stem] : null; return Boolean(entry && entry.revision !== track.revision); }

// Older players overwrote completion on auto-advance with the final whole second.
function recoverCompletions() {
  // A new pause in that second is intentional. Only infer completion for legacy saves.
  if (state.completionVersion === 2) return;
  state.completionVersion = 2;
  for (const track of tracks) {
    const entry = heard(track);
    if (entry && !entry.done && entry.time > 0 && entry.time === Math.floor(track.duration)) {
      entry.time = 0;
      entry.done = true;
      saveState(track, entry);
    }
  }
}

// Ascending playback rates including slower 0.75× listening for dense material.
const RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];
function readSavedRate() {
  const r = readJson(prefsKey).rate;
  return RATES.includes(r) ? r : 1;
}

const player = new Audio(); player.preload = 'metadata';
let current = null, frame = 0, savedAt = 0, dock = null, view = null, pageTrack = null;
let workspaceBarVisible = false;
let lastInteractedAt = 0, pageMountedAt = 0, lastNotifiedSecond = -1;
const expandedShelves = new Map();
let askModule = null, askMediaRegistered = false;
const loadAsk = () => (askModule ||= import('../ask/ask.mjs'));
function notifyAskMedia(interacted = false) {
  if (interacted) lastInteractedAt = performance.now();
  if (!askAvailable) return;
  loadAsk().then(({ trackMedia, notifyMedia }) => {
    if (!askMediaRegistered) { askMediaRegistered = true; trackMedia(audioAskSnapshot, null, player); }
    notifyMedia(interacted, audioAskSnapshot);
  }).catch(() => {});
}
function sentenceIndexAt(track, time) {
  const list = track?.sentences;
  if (!Array.isArray(list) || !list.length) return null;
  let lo = 0, hi = list.length - 1, found = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (list[mid].start <= time) { found = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return found;
}
function audioAskSnapshot() {
  const onTrackPage = Boolean(pageTrack && view?.root?.isConnected);
  const playingCurrent = Boolean(current && !player.paused);
  const barVisible = Boolean(workspaceBarVisible && view?.root?.isConnected);
  const dockOpen = Boolean(current && !state.closed && (barVisible || (dock && !dock.hidden)));
  const dockFreshOverPage = Boolean(
    onTrackPage && current && current !== pageTrack && dockOpen && lastInteractedAt > pageMountedAt
  );
  // Actively playing audio (e.g. after auto-advancing) or a freshly interacted bar/dock
  // takes precedence over an inactive track page; explicit Read-Along selection still wins via
  // `live.selection`. Ordinary playback omits `sentenceIndex` so the server keeps exact `time_s`.
  const track = (playingCurrent || dockFreshOverPage) ? current : (onTrackPage ? pageTrack : current);
  if (!track) return null;
  const dedicated = Boolean(onTrackPage && track === pageTrack);
  const visible = dedicated || Boolean(barVisible && track === current) || Boolean(dock && !dock.hidden && track === current);
  if (!visible && !playingCurrent) return null;
  const isCurrent = track === current;
  const now = position(track);
  const playing = isCurrent && !player.paused;
  const ch = track.chapters.length ? track.chapters[chapterIndex(track, now)] : null;
  return {
    kind: 'audio',
    stem: track.stem, revision: track.mediaRevision,
    title: track.title,
    partLabel: partLabel(track),
    chapter: ch?.title || '',
    time: now,
    duration: track.duration,
    paused: !playing,
    playing,
    dedicated,
    visible,
    interactedAt: lastInteractedAt,
  };
}
if (askAvailable) {
  loadAsk().then(({ trackMedia }) => {
    if (!askMediaRegistered) { askMediaRegistered = true; trackMedia(audioAskSnapshot, null, player); }
  }).catch(() => {});
}
let savedRate = readSavedRate();
addEventListener('storage', event => { if (event.key === prefsKey) { savedRate = readSavedRate(); paint(); } });

function chapterIndex(track, time) {
  if (!track?.chapters?.length) return 0;
  let index = 0;
  while (index + 1 < track.chapters.length && time >= track.chapters[index + 1].start) index++;
  return index;
}
function position(track) {
  if (!track) return 0;
  if (track === current && player.readyState > 0) return player.currentTime;
  return heard(track)?.time || 0;
}
function remember() {
  // Until a newly chosen track has loaded, its position is not yet the student's.
  if (!current || !player.readyState || !tracks.includes(current)) return;
  // Pause, ended and loading the next track can all save the same position.
  const done = player.ended || (player.currentTime === 0 && Boolean(heard(current)?.done));
  const previous = state.tracks[current.stem];
  state.tracks[current.stem] = { time: done ? 0 : Math.floor(player.currentTime), revision: current.revision, mediaRevision: current.mediaRevision, done };
  state.last = current.stem; saveState(current, previous); savedAt = Date.now();
}
let pendingSeek = null;
function cancelPendingSeek() {
  pendingSeek?.abort();
  pendingSeek = null;
}
function seekOnMetadata(target) {
  cancelPendingSeek();
  pendingSeek = new AbortController();
  player.addEventListener('loadedmetadata', () => {
    pendingSeek = null;
    const clamped = Number.isFinite(player.duration) ? Math.max(0, Math.min(player.duration, target)) : target;
    player.currentTime = clamped;
    paint();
  }, { once: true, signal: pendingSeek.signal });
}
function load(track, at, { restore = false } = {}) {
  if (!track) return;
  savedRate = readSavedRate();
  if (track === current) {
    if (player.playbackRate !== savedRate) player.defaultPlaybackRate = player.playbackRate = savedRate;
    if (!restore && state.closed) {
      state.closed = false;
      saveState();
      syncDock();
    }
    if (at !== undefined) {
      cancelPendingSeek();
      if (player.readyState) { player.currentTime = at; paint(); }
      else seekOnMetadata(at);
    }
    return;
  }
  cancelPendingSeek();
  cancelArrow();
  if (current) remember();
  current = track; state.last = track.stem; state.closed = false; saveState();
  player.src = track.track;
  player.defaultPlaybackRate = player.playbackRate = savedRate;
  // Resume a few seconds back, so the sentence the student stopped in starts again.
  const entry = heard(track);
  const target = at !== undefined ? at : (entry && !entry.done && entry.time > 5 ? entry.time - 3 : undefined);
  if (target !== undefined) seekOnMetadata(target);
  session(); paint(); syncDock();
  notifyAskMedia(false);
}
function play(track, at, deliberate = true) {
  if (!track) return;
  load(track, at);
  const pending = player.play();
  notifyAskMedia(deliberate);
  paint();
  pending?.catch(() => { paint(); });
}
function pauseTrack() {
  player.pause();
  notifyAskMedia(true);
}
const toggle = track => {
  if (!track) return;
  if (track === current && !player.paused) pauseTrack();
  else play(track);
};
const skipSeconds = 15;
function skip(track, seconds) {
  if (!track) return;
  const target = position(track) + seconds;
  load(track);
  seek(target);
}
function seek(seconds) {
  if (!current) return;
  cancelPendingSeek();
  const target = Math.max(0, Math.min(current.duration, seconds));
  if (player.readyState) { player.currentTime = target; paint(); }
  else seekOnMetadata(target);
  notifyAskMedia(true);
}
function switchTrack(delta, { followRoute = false, base = current || pageTrack } = {}) {
  const target = adjacentTrack(base, delta);
  if (!target) return;
  const wasPlaying = Boolean(current && !player.paused);
  if (wasPlaying) play(target, heard(target) && !heard(target).done ? undefined : 0);
  else {
    load(target, heard(target) && !heard(target).done ? undefined : 0);
    notifyAskMedia(true);
  }
  if (followRoute && pageTrack && pageTrack.stem !== target.stem) {
    location.hash = trackLink(target);
  }
}
// Wait for the second tap before seeking. A speculative seek near the end could
// finish this lesson and advance the playlist before the next key arrives.
let pendingArrow = null;
function cancelArrow() {
  clearTimeout(pendingArrow?.timer);
  pendingArrow = null;
}
function arrowShortcut(track, direction, followRoute) {
  const prior = pendingArrow;
  cancelArrow();
  if (prior?.track === track && prior.direction === direction) {
    switchTrack(direction, { base: track, followRoute });
    return;
  }
  if (prior?.track === track) skip(track, prior.direction * skipSeconds);
  const timer = setTimeout(() => {
    pendingArrow = null;
    skip(track, direction * skipSeconds);
  }, 260);
  pendingArrow = { track, direction, timer };
}

export async function replayAudio(change) {
  const prior = tracks.find(track => track.stem === change.stem);
  await loadAudio();
  const next = tracks.find(track => track.stem === change.stem);
  if (!next || next.mediaRevision !== change.revision) throw new Error('This track changed again. Open the latest recording.');
  if (prior !== next) {
    const entry = heard(prior);
    if (entry) {
      const index = sentenceIndexAt(prior, entry.time);
      state.tracks[next.stem] = { ...entry, time: entry.done ? 0 : next.sentences[index]?.start ?? entry.time,
        revision: next.revision, mediaRevision: next.mediaRevision };
      saveState(next, entry);
    }
  }
  load(next, change.at);
  if (pageTrack === prior) dispatchEvent(new Event('audio-refresh'));
  await player.play();
}

export function audioShortcut(event) {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  if (![' ', 'ArrowLeft', 'ArrowRight'].includes(event.key) || window.getSelection()?.type === 'Range') return;
  const target = event.target;
  if (!(target instanceof Element) || target.closest(
    'input, textarea, select, [contenteditable], [data-comment-ui], dialog, [role="dialog"], [role="menu"], summary, video, audio, [role="separator"]'
  )) return;
  if (target.closest('[role="slider"]') && !target.closest('.audio-seek')) return;
  // Leave native activation with focused controls. The card face can still be
  // opened with Enter or a click while the dock owns the deck's shortcuts.
  if (event.key === ' ' && target.closest('button, a, [role="button"]') &&
      !target.closest('.audio-main, .flashcard, #tab-flashcards[aria-selected="true"]')) return;

  const inAudio = view?.root.isConnected && workspaceBarVisible;
  const track = inAudio ? view.getTrack(target) : dock && !dock.hidden ? current : null;
  if (!track) return;
  event.preventDefault();
  if (event.repeat) return;
  if (event.key === ' ') toggle(track);
  else arrowShortcut(track, event.key === 'ArrowLeft' ? -1 : 1, inAudio && track === pageTrack);
}

function setRate(rate) {
  savedRate = rate;
  player.defaultPlaybackRate = player.playbackRate = rate;
  try { localStorage.setItem(prefsKey, JSON.stringify({ ...readJson(prefsKey), rate })); } catch { /* lasts for this page */ }
  paint();
}

function session() {
  if (!('mediaSession' in navigator) || !current) return;
  const chapter = current.chapters[chapterIndex(current, player.currentTime)];
  navigator.mediaSession.metadata = new MediaMetadata({ title: chapter?.title || current.title, artist: data.course.title, album: `${playlistOf(current).label} · ${current.title}` });
  const actions = {
    play: () => play(current), pause: pauseTrack,
    seekbackward: () => skip(current, -skipSeconds), seekforward: () => skip(current, skipSeconds),
    previoustrack: () => { if (player.currentTime > 4) seek(0); else switchTrack(-1, { followRoute: Boolean(pageTrack) }); },
    nexttrack: () => switchTrack(1, { followRoute: Boolean(pageTrack) }),
    seekto: details => seek(details.seekTime),
  };
  for (const [action, handler] of Object.entries(actions)) { try { navigator.mediaSession.setActionHandler(action, handler); } catch { /* unsupported action */ } }
}
let sessionChapter = -1;
function paint() {
  let activeChapter = 0;
  if (current) {
    activeChapter = current.chapters.length ? chapterIndex(current, player.currentTime) : 0;
    if (activeChapter !== sessionChapter) { sessionChapter = activeChapter; session(); }
    if (Date.now() - savedAt > 5000 && !player.paused) remember();
    const whole = Math.floor(player.currentTime);
    if (!player.paused && whole !== lastNotifiedSecond) {
      lastNotifiedSecond = whole;
      notifyAskMedia(false);
    }
  }
  dock?.paint(activeChapter);
  if (view?.root.isConnected) view.paint(activeChapter);
  else { view = null; workspaceBarVisible = false; }
}
function loop() { paint(); frame = player.paused ? 0 : requestAnimationFrame(loop); }
// Playback callbacks also fire for restores, auto-advance and dictation. Only
// transport actions above may take ownership from a reading choice.
player.addEventListener('play', () => { if (!frame) frame = requestAnimationFrame(loop); paint(); notifyAskMedia(); });
player.addEventListener('pause', () => { remember(); paint(); notifyAskMedia(); });
for (const name of ['seeked', 'durationchange', 'loadedmetadata', 'ratechange']) {
  player.addEventListener(name, () => { paint(); if (name === 'seeked') notifyAskMedia(); });
}
player.addEventListener('ended', () => {
  cancelArrow();
  const finished = current; remember();
  const next = nextTrack(finished);
  // Let the student attempt the sheet before a solution starts playing.
  if (next && (finished?.mode !== 'preview' || next.mode === 'preview')) {
    play(next, heard(next) && !heard(next).done ? undefined : 0, false);
    if (pageTrack && pageTrack.stem === finished?.stem) location.hash = trackLink(next);
  } else paint();
});

function control(label, icon, handler, className = '') {
  const element = button('', handler, `audio-button ${className}`.trim());
  element.setAttribute('aria-label', label); element.append(iconGlyph(icon));
  return element;
}
function skipControl(seconds, getTrack) {
  const element = control(
    seconds < 0 ? `Back ${-seconds} seconds` : `Forward ${seconds} seconds`,
    seconds < 0 ? 'back' : 'ahead',
    () => skip(getTrack(), seconds),
    'audio-skip',
  );
  element.setAttribute('aria-keyshortcuts', seconds < 0 ? 'ArrowLeft' : 'ArrowRight');
  element.append(node('span', 'audio-skip-label', String(Math.abs(seconds))));
  return element;
}
function playbackControls(getTrack, followRoute) {
  const prev = control('Previous track', 'chapterBack', () => switchTrack(-1, { followRoute, base: getTrack() }), 'audio-track-nav');
  const play = control('Play', 'play', () => toggle(getTrack()), 'audio-main');
  const next = control('Next track', 'chapterNext', () => switchTrack(1, { followRoute, base: getTrack() }), 'audio-track-nav');
  prev.setAttribute('aria-description', 'Press Left twice');
  next.setAttribute('aria-description', 'Press Right twice');
  play.setAttribute('aria-keyshortcuts', 'Space');
  const row = append(node('div', 'audio-controls'),
    prev, skipControl(-skipSeconds, getTrack), play, skipControl(skipSeconds, getTrack), next);
  row.paint = (track, playing) => {
    setPlayControl(play, playing);
    prev.disabled = !prevTrack(track);
    next.disabled = !nextTrack(track);
  };
  return row;
}
function setPlayControl(element, playing) {
  if (element.dataset.playing === String(playing)) return;
  element.dataset.playing = String(playing);
  const label = playing ? 'Pause' : 'Play';
  element.setAttribute('aria-label', label); element.replaceChildren(iconGlyph(playing ? 'pause' : 'play'));
}

// Accessible speed selector menu (0.75× through 2×), matching the workspace picker's upward menu.
function speedMenu(signal) {
  const picker = node('details', 'audio-speed-picker');
  const trigger = node('summary', 'audio-speed-trigger');
  trigger.setAttribute('aria-haspopup', 'menu'); trigger.setAttribute('aria-expanded', 'false');
  const label = node('span', 'audio-speed-value', '1×');
  trigger.append(label);
  const menu = node('div', 'audio-speed-menu');
  menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'Playback speed');
  const options = RATES.map(rate => {
    const item = button('', () => { setRate(rate); picker.open = false; trigger.focus({ preventScroll: true }); }, 'audio-speed-item');
    item.setAttribute('role', 'menuitemradio'); item.dataset.rate = String(rate);
    item.append(node('span', '', `${rate}×`), iconGlyph('check'));
    menu.append(item);
    return item;
  });
  picker.append(trigger, menu);
  picker.addEventListener('toggle', () => {
    trigger.setAttribute('aria-expanded', String(picker.open));
    if (picker.open) {
      const checked = options.find(opt => opt.getAttribute('aria-checked') === 'true') || options[0];
      checked.focus({ preventScroll: true });
    }
  });
  picker.addEventListener('keydown', event => {
    if (event.key === 'Escape' && picker.open) {
      event.preventDefault(); event.stopPropagation(); picker.open = false; trigger.focus({ preventScroll: true });
      return;
    }
    if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault(); event.stopPropagation();
    if (!picker.open) picker.open = true;
    const idx = options.indexOf(document.activeElement);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? options.length - 1 : (idx + (event.key === 'ArrowUp' ? -1 : 1) + options.length) % options.length;
    options[next].focus();
  });
  document.addEventListener('pointerdown', event => { if (picker.open && !picker.contains(event.target)) picker.open = false; }, { signal });
  picker.paint = rate => {
    const text = `${rate}×`;
    if (label.textContent !== text) {
      label.textContent = text;
      trigger.setAttribute('aria-label', `Speed ${text}`);
    }
    for (const opt of options) opt.setAttribute('aria-checked', String(Number(opt.dataset.rate) === rate));
  };
  return picker;
}

// Chapter-segmented scrub bar with hover chapter tooltip and keyboard slider support.
function seekBar(getTrack) {
  const elapsed = node('span', 'audio-time'), duration = node('span', 'audio-time');
  const onSeek = seconds => {
    const track = getTrack();
    if (!track) return;
    load(track);
    seek(seconds);
  };
  const bar = node('div', 'audio-seek'); bar.tabIndex = 0;
  bar.setAttribute('role', 'slider'); bar.setAttribute('aria-label', 'Seek'); bar.setAttribute('aria-valuemin', '0');
  const trackEl = node('span', 'audio-track');
  const tip = node('span', 'audio-seek-tip');
  const tipTitle = node('span', 'audio-seek-tip-title'), tipTime = node('span', 'audio-seek-tip-time');
  tip.append(tipTitle, tipTime);
  bar.append(trackEl, tip);

  let builtFor = null, chapters = [], segments = [];
  function rebuild(track) {
    builtFor = track;
    if (!track) { chapters = []; segments = []; trackEl.replaceChildren(); return; }
    bar.setAttribute('aria-valuemax', String(Math.round(track.duration)));
    chapters = track.chapters.length ? track.chapters : [{ title: '', start: 0, end: track.duration }];
    segments = chapters.map(ch => {
      const seg = node('span', 'audio-segment');
      seg.style.setProperty('--a', ch.start / track.duration);
      seg.style.setProperty('--b', ch.end / track.duration);
      seg.style.flexGrow = Math.max(0.1, ch.end - ch.start);
      return seg;
    });
    trackEl.replaceChildren(...segments);
  }
  function timeAt(clientX) {
    const x = clientX - bar.getBoundingClientRect().left;
    for (const [index, segment] of segments.entries()) {
      const next = segments[index + 1], left = segment.offsetLeft, width = segment.offsetWidth;
      if (!next || x < left + width + (next.offsetLeft - left - width) / 2) {
        if (width <= 0) return 0;
        const { start, end } = chapters[index];
        return start + Math.min(1, Math.max(0, (x - left) / width)) * (end - start);
      }
    }
    return 0;
  }
  function hoverAt(clientX) {
    const track = getTrack();
    if (!track || !chapters.length) return;
    const sec = timeAt(clientX);
    const idx = chapterIndex(track, sec);
    tipTitle.textContent = chapters[idx]?.title || '';
    tipTime.textContent = clock(sec);
    const rect = bar.getBoundingClientRect();
    const x = Math.max(0, Math.min(rect.width, clientX - rect.left));
    const half = tip.offsetWidth / 2;
    tip.style.transform = `translateX(${Math.min(Math.max(half, x), Math.max(half, rect.width - half)) - half}px)`;
    bar.dataset.hover = '';
  }
  let scrubbing = false;
  bar.addEventListener('pointerdown', event => {
    if (event.button || !event.isPrimary || !getTrack()) return;
    event.preventDefault(); bar.setPointerCapture(event.pointerId); scrubbing = true;
    hoverAt(event.clientX); onSeek(timeAt(event.clientX));
  });
  bar.addEventListener('pointermove', event => {
    if (!event.isPrimary) return;
    if (scrubbing) { hoverAt(event.clientX); onSeek(timeAt(event.clientX)); }
    else if (event.pointerType === 'mouse' && getTrack()) hoverAt(event.clientX);
  });
  const endScrub = event => {
    if (!event.isPrimary) return;
    scrubbing = false;
    if (event.pointerType !== 'mouse' || !bar.matches(':hover')) delete bar.dataset.hover;
  };
  bar.addEventListener('pointerup', endScrub);
  bar.addEventListener('pointercancel', endScrub);
  bar.addEventListener('lostpointercapture', endScrub);
  bar.addEventListener('pointerleave', () => { if (!scrubbing) delete bar.dataset.hover; });
  bar.addEventListener('keydown', event => {
    const track = getTrack();
    if (!track) return;
    const now = position(track), index = chapterIndex(track, now);
    const target = {
      ArrowLeft: now - 5, ArrowDown: now - 5, ArrowRight: now + 5, ArrowUp: now + 5,
      Home: 0, End: track.duration,
      PageDown: chapters[Math.max(0, index - 1)]?.start ?? 0,
      PageUp: chapters[Math.min(chapters.length - 1, index + 1)]?.start ?? 0,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault(); event.stopPropagation();
    onSeek(Math.max(0, Math.min(track.duration, target)));
  });
  const timeline = append(node('div', 'audio-timeline'), elapsed, bar, duration);
  let lastWhole = -1, lastChapter = -1;
  timeline.paint = (track, now, index) => {
    if (track !== builtFor) {
      rebuild(track); lastWhole = -1; lastChapter = -1;
      duration.textContent = clock(track?.duration);
    }
    if (!track) return;
    bar.style.setProperty('--played', now / track.duration);
    const whole = Math.floor(now), chapter = Math.max(0, index);
    if (chapter !== lastChapter) {
      segments[lastChapter]?.classList.remove('current');
      segments[chapter]?.classList.add('current');
    }
    if (whole !== lastWhole || chapter !== lastChapter) {
      elapsed.textContent = clock(now);
      lastWhole = whole; lastChapter = chapter;
      bar.setAttribute('aria-valuenow', String(whole));
      const title = chapters[chapter]?.title;
      bar.setAttribute('aria-valuetext', `${clock(now)} of ${clock(track.duration)}${title ? `, ${title}` : ''}`);
    }
  };
  return timeline;
}

// Where a chapter's teaching lives: its cheatsheet entry, pattern or exercise, or the Lesson passage.
function recallTarget(chapter) {
  for (const item of chapter.recall || []) {
    if (item.kind === 'concept' || item.kind === 'pattern') {
      const entry = (item.kind === 'concept' ? data.exam?.concepts : data.exam?.patterns)?.find(value => value.key === item.key);
      if (entry) return { href: `#exam/${item.kind === 'concept' ? 'sheet' : 'patterns'}/${entry.key}`, title: entry.title, label: item.kind === 'concept' ? 'Cheatsheet' : 'Pattern' };
      continue;
    }
    if (item.kind === 'exercise') {
      const group = data.exercises?.sets.find(value => value.key === item.set), exercise = group?.exercises.find(value => value.key === item.key);
      if (exercise) return { href: `#exercises/${group.key}/${exercise.key}`, title: `${exercise.label} · ${exercise.title}`, label: 'Exercise' };
      continue;
    }
    const unit = data.units.find(value => value.key === item.unit);
    if (item.kind === 'unit' && unit) return { href: `#lessons/${unit.key}/content`, title: unit.title, label: 'Lesson' };
    const block = unit?.blocks[item.index];
    if (block?.title && block.key) return { href: `#lessons/${unit.key}/content/${block.key}`, title: block.title, label: 'Lesson' };
  }
  const unit = data.units.find(value => (chapter.recall || []).some(item => item.unit === value.key));
  return unit ? { href: `#lessons/${unit.key}/content`, title: unit.title, label: 'Lesson' } : null;
}

function trackPreviewLine(track) {
  const entry = heard(track);
  if (entry && !entry.done && entry.time > 5 && track.chapters.length) {
    const idx = chapterIndex(track, entry.time);
    const ch = track.chapters[idx];
    if (ch?.title) return `Ch. ${idx + 1} · ${ch.title}`;
  }
  return track.chapters.length ? plural(track.chapters.length, 'chapter') : '';
}

function equalizerGlyph() {
  const eq = node('span', 'audio-eq');
  eq.setAttribute('aria-hidden', 'true');
  eq.append(node('i'), node('i'), node('i'));
  return eq;
}

// One unified player bar/deck used in both Playlist view (bottom transport) and Track Detail
// (pinned bottom transport on desktop, thumb-zone Now Playing stage on mobile).
function buildPlayerBar({ getTrack, playlist, isDetail, signal }) {
  const bar = node('section', 'audio-player audio-transport ' + (isDetail ? 'is-detail' : 'is-library'));
  bar.setAttribute('aria-label', 'Player');
  const seekEl = seekBar(getTrack);
  // A student can be browsing a different playlist while the current track plays.
  const openTrack = () => {
    const track = getTrack();
    const origin = playlist.key === playlistOf(track).key ? '' : '?type=' + encodeURIComponent(playlist.key);
    location.hash = trackLink(track) + origin;
  };
  const infoLink = isDetail ? node('div', 'audio-now is-static') : button('', openTrack, 'audio-now');
  const nowText = node('span', 'audio-now-text');
  const nowTitle = node('span', 'audio-now-title');
  const nowSub = node('span', 'audio-now-sub small');
  nowText.append(nowTitle, nowSub);
  infoLink.append(nowText);

  const transport = playbackControls(getTrack, isDetail);
  const speed = speedMenu(signal);
  const viewAction = isDetail
    ? control('Back to playlist', 'left', () => { location.hash = playlistLink(playlist.key); }, 'audio-view-switch')
    : control('Read along', 'section', openTrack, 'audio-view-switch');
  const right = append(node('div', 'audio-transport-right'), speed, viewAction);

  // Subtle ribbon shown on a Track Detail page only if a *different* track is actively playing.
  const otherRibbon = node('div', 'audio-other-playing');
  otherRibbon.hidden = true;
  const otherLink = button('', () => { if (current) location.hash = trackLink(current); }, 'audio-other-link small');
  const otherPause = control('Pause current track', 'pause', pauseTrack, 'audio-other-pause');
  otherRibbon.append(otherLink, otherPause);

  bar.append(otherRibbon, seekEl, append(node('div', 'audio-transport-row'), infoLink, transport, right));

  // Additional shortcuts scoped to the focused player.
  bar.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.target.closest('button, a, summary') && (event.key === ' ' || event.key === 'Enter')) return;
    const t = getTrack();
    if (!t) return;
    if (event.shiftKey && event.key.toLowerCase() === 'n') { event.preventDefault(); switchTrack(1, { followRoute: isDetail, base: t }); return; }
    if (event.shiftKey && event.key.toLowerCase() === 'p') { event.preventDefault(); switchTrack(-1, { followRoute: isDetail, base: t }); return; }
    const action = {
      k: () => toggle(t),
      j: () => skip(t, -skipSeconds),
      l: () => skip(t, skipSeconds),
    }[event.key.length === 1 ? event.key.toLowerCase() : event.key];
    if (!action) return;
    event.preventDefault(); action();
  });

  let shownTrack = null, shownChapter = '';
  bar.paint = activeChapter => {
    const track = getTrack();
    if (!track) { bar.hidden = true; return; }
    bar.hidden = false;
    const isCur = track === current;
    const playing = isCur && !player.paused;
    const now = position(track);
    const chIdx = track.chapters.length ? (isCur && activeChapter !== undefined ? activeChapter : chapterIndex(track, now)) : 0;
    const chTitle = withMode(track, track.chapters[chIdx]?.title || '');

    if (track !== shownTrack) {
      shownTrack = track;
      nowTitle.textContent = track.title;
      if (!isDetail) infoLink.setAttribute('aria-label', `${withMode(track, track.title)}, open chapters and read along`);
    }

    const otherActive = Boolean(isDetail && current && current !== track && !player.paused);
    otherRibbon.hidden = !otherActive;
    if (otherActive) otherLink.textContent = `Playing: ${withMode(current, current.title)}`;
    if (chTitle !== shownChapter) { shownChapter = chTitle; nowSub.textContent = chTitle; }
    seekEl.paint(track, now, chIdx);
    transport.paint(track, playing);
    speed.paint(isCur ? player.playbackRate : readSavedRate());
  };
  return bar;
}

function renderKeyIdeasGlossary(concepts) {
  const list = node('dl', 'video-ideas-list audio-concepts-dl');
  for (const concept of concepts) {
    const row = node('div', 'video-idea-row audio-concept-row');
    row.append(studyText('dt', 'video-idea-term', concept.term), studyText('dd', 'video-idea-meaning', concept.meaning));
    list.append(row);
  }
  return list;
}

function libraryPage(missing, requestedType) {
  const controller = new AbortController();
  const root = node('div', 'audio-workspace audio-library');
  const heading = node('h1', '', 'Audio');
  if (!tracks.length) {
    const emptyWrap = node('div', 'audio-empty');
    emptyWrap.append(append(node('div', 'unit-header'), node('p', 'eyebrow', data.course.title), heading));
    if (missing) emptyWrap.append(node('p', 'notice', 'That track is no longer here.'));
    emptyWrap.append(node('p', '', 'No audio notes have been made for this course.'));
    root.append(emptyWrap);
    workspaceBarVisible = false;
    pageTrack = null;
    view = { root, paint: () => {} };
    notifyAskMedia(false);
    return { root, heading, title: 'Audio', empty: true, dispose: () => controller.abort() };
  }

  const available = populatedPlaylists();
  let activeKey = available[0].key;
  const fromQuery = requestedType && available.find(pl => pl.key === requestedType || pl.kind === requestedType);
  if (fromQuery) { activeKey = fromQuery.key; state.playlist = activeKey; saveState(); }
  else if (state.playlist && available.some(pl => pl.key === state.playlist)) activeKey = state.playlist;
  else if (current && available.some(pl => pl.key === playlistOf(current).key)) activeKey = playlistOf(current).key;

  const pl = playlistByKey(activeKey);
  const plTracks = playlistTracks(pl.key);
  const plDuration = plTracks.reduce((sum, t) => sum + t.duration, 0);

  const scroll = node('div', 'audio-scroll');
  const inner = node('div', 'audio-inner');

  const topBar = node('div', 'audio-lib-top');
  const headerCopy = append(node('div', 'audio-lib-head'), node('p', 'eyebrow', data.course.title), heading);
  topBar.append(headerCopy);
  inner.append(topBar);
  if (missing) inner.append(node('p', 'notice', 'That track is no longer here.'));

  const firstUnfinished = plTracks.find(t => !heard(t)?.done) || plTracks[0];
  const toolbar = node('div', 'audio-lib-bar');
  if (available.length > 1) {
    const tabs = node('div', 'audio-pl-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Audio playlists');
    for (const item of available) {
      const count = playlistTracks(item.key).length;
      const tab = button('', () => { location.hash = playlistLink(item.key); }, 'audio-pl-tab');
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-selected', String(item.key === pl.key));
      tab.append(node('span', '', item.label), node('span', 'audio-pl-count', String(count)));
      tabs.append(tab);
    }
    toolbar.append(tabs);
  } else {
    toolbar.append(node('p', 'small audio-pl-summary', `${pl.label} · ${plural(plTracks.length, 'track')} · ${minutes(plDuration)}`));
  }

  const heroPlay = button('', () => {
    const inThis = current && playlistOf(current).key === pl.key ? current : firstUnfinished;
    toggle(inThis);
  }, 'primary audio-pl-play');
  const heroPlayIcon = node('span', 'audio-pl-play-icon');
  const heroPlayText = node('span', '', 'Play');
  heroPlay.append(heroPlayIcon, heroPlayText);
  const download = node('a', 'audio-button audio-download');
  download.href = 'audio/playlist.zip';
  download.download = playlistName;
  download.setAttribute('aria-label', 'Download all audio (.zip)');
  download.append(iconGlyph('download'));
  const heroActions = node('div', 'audio-pl-actions');
  if (available.length > 1) heroActions.append(node('span', 'small audio-pl-meta', minutes(plDuration)));
  heroActions.append(heroPlay);
  if (volumes === 1) heroActions.append(download);
  if (volumes > 1) {
    const parts = node('details', 'audio-volumes');
    parts.append(node('summary', '', 'Download audio (' + volumes + ' parts)'));
    for (let i = 1; i <= volumes; i++) {
      const link = node('a', '', 'Part ' + i + ' of ' + volumes + ' (.zip)');
      link.href = 'audio/playlist-' + i + '.zip';
      link.download = '';
      parts.append(node('div', '', ''), link);
    }
    inner.append(parts);
  }
  toolbar.append(heroActions);
  inner.append(toolbar);

  // Rich playlist rows.
  const shelfSection = node('section', 'audio-shelf');
  shelfSection.setAttribute('aria-label', `${pl.label} playlist`);
  const list = node('ul', 'audio-track-list');
  const rowRefs = plTracks.map((track, index) => {
    const li = node('li', 'audio-track-row topic-row');
    li.dataset.audioRow = track.stem;

    const lead = button('', event => {
      event.preventDefault(); event.stopPropagation();
      toggle(track);
    }, 'audio-row-lead');
    const numSpan = node('span', 'audio-row-num', String(index + 1));
    const hovSpan = append(node('span', 'audio-row-hov'), iconGlyph('play'));
    const eqSpan = equalizerGlyph();
    lead.append(numSpan, hovSpan, eqSpan);

    const link = button('', () => { location.hash = trackLink(track); }, 'audio-row-main');
    const titleLine = node('span', 'audio-row-title-line');
    titleLine.append(studyText('span', 'audio-row-title', track.title));
    if (track.series) titleLine.append(node('span', 'audio-row-badge', partShort(track)));
    const sub = node('span', 'audio-row-sub small', withMode(track, trackPreviewLine(track)));
    const copy = append(node('span', 'audio-row-copy'), titleLine, sub);

    const right = node('span', 'audio-row-right');
    const status = node('span', 'small topic-status audio-row-status');
    const prog = node('span', 'audio-row-prog');
    const progFill = node('i');
    prog.append(progFill);
    right.append(status, prog);
    link.append(copy, right);
    li.append(lead, link);
    list.append(li);
    return { track, li, lead, eqSpan, status, prog, progFill, sub };
  });
  shelfSection.append(list);
  inner.append(shelfSection);
  scroll.append(inner);

  const activeBarTrack = () => current || firstUnfinished;
  const playerBar = buildPlayerBar({ getTrack: activeBarTrack, playlist: pl, isDetail: false, signal: controller.signal });
  root.append(scroll, playerBar);

  function paintLibrary(activeChapter) {
    const activeInPlaylist = current && playlistOf(current).key === pl.key ? current : null;
    const plPlaying = Boolean(activeInPlaylist && !player.paused);
    heroPlayIcon.replaceChildren(iconGlyph(plPlaying ? 'pause' : 'play'));
    const resumable = activeInPlaylist || plTracks.find(t => heard(t)?.time > 5 && !heard(t)?.done);
    heroPlayText.textContent = plPlaying ? 'Pause' : resumable ? 'Continue' : 'Play';

    for (const row of rowRefs) {
      const { track, li, lead, eqSpan, status, prog, progFill, sub } = row;
      const isCur = track === current;
      const isPlaying = isCur && !player.paused;
      const entry = heard(track);
      const isDone = Boolean(entry?.done);
      const isUpd = updated(track);
      const now = position(track);
      const pct = track.duration > 0 ? Math.min(100, Math.max(0, (now / track.duration) * 100)) : 0;

      li.classList.toggle('is-active', isCur);
      li.classList.toggle('is-playing', isPlaying);
      eqSpan.classList.toggle('paused', !isPlaying);
      lead.setAttribute('aria-label', `${isPlaying ? 'Pause' : 'Play'} ${withMode(track, track.title)}`);

      let statusText = clock(track.duration);
      status.classList.remove('is-playing', 'is-done', 'is-updated');
      if (isUpd) { statusText = 'Updated'; status.classList.add('is-updated'); }
      else if (isPlaying) { status.classList.add('is-playing'); }
      else if (isDone) { statusText = `✓ ${clock(track.duration)}`; status.classList.add('is-done'); }
      else if (now > 5 && now < track.duration) {
        const left = Math.ceil(track.duration - now);
        statusText = left < 60 ? `${left} sec left` : `${minutes(left)} left`;
      }
      if (status.textContent !== statusText) status.textContent = statusText;

      const showProg = !isDone && now > 5 && pct > 0 && pct < 99;
      prog.hidden = !showProg;
      if (showProg) progFill.style.width = `${pct.toFixed(1)}%`;

      let rowSub = trackPreviewLine(track);
      if (isCur && track.chapters.length) {
        const idx = activeChapter !== undefined ? activeChapter : chapterIndex(track, now);
        const ch = track.chapters[idx];
        if (ch?.title) rowSub = `Ch. ${idx + 1} · ${ch.title}`;
      }
      rowSub = withMode(track, rowSub);
      if (sub.textContent !== rowSub) sub.textContent = rowSub;
      sub.hidden = !rowSub;
    }
    playerBar.paint(activeChapter);
  }

  workspaceBarVisible = true;
  view = { root, paint: paintLibrary, getTrack: activeBarTrack };
  pageTrack = null;
  paintLibrary();
  notifyAskMedia(false);
  return {
    root,
    heading,
    title: 'Audio',
    workspace: true,
    scrollContainer: scroll,
    dispose() {
      controller.abort();
      workspaceBarVisible = false;
    },
  };
}

function trackPage(track, requestedType) {
  const controller = new AbortController();
  const pl = playlistOf(track);
  const origin = populatedPlaylists().find(item => item.key === requestedType) || pl;
  state.playlist = origin.key; saveState();
  const root = node('div', 'audio-workspace audio-detail');
  root.dataset.audioTrack = track.stem;

  const scroll = node('div', 'audio-scroll');
  const inner = node('div', 'audio-inner audio-detail-inner');

  const topRow = node('div', 'audio-detail-nav');
  const back = button('', () => { location.hash = playlistLink(origin.key); }, 'audio-back small');
  back.append(iconGlyph('left'), node('span', '', origin.label));
  const download = node('a', 'audio-button audio-download');
  download.href = track.track;
  download.download = '';
  download.setAttribute('aria-label', 'Download audio');
  download.append(iconGlyph('download'));
  topRow.append(back, download);

  const heading = studyText('h1', '', track.title);
  const header = node('div', 'audio-detail-head');
  const parts = seriesOf(track);
  const metaBits = [parts.length > 1 ? '' : partLabel(track), minutes(track.duration), plural(track.chapters.length, 'chapter')].filter(Boolean);
  header.append(topRow, node('p', 'eyebrow', withMode(track, metaBits.join(' · '))), heading);
  if (updated(track)) header.append(node('p', 'notice', 'Updated since you last listened.'));

  if (parts.length > 1) {
    const nav = node('nav', 'audio-series');
    nav.setAttribute('aria-label', 'Series parts');
    for (const part of parts) {
      const link = button(`Part ${part.series.part}`, () => { location.hash = trackLink(part); }, 'audio-series-part small');
      link.setAttribute('aria-description', part.title);
      if (part.stem === track.stem) link.setAttribute('aria-current', 'page');
      nav.append(link);
    }
    header.append(nav);
  }
  inner.append(header);

  // One unified player bar: pinned bottom transport on desktop, right under the header on mobile.
  const playerBar = buildPlayerBar({
    getTrack: () => track,
    playlist: origin,
    isDetail: true,
    signal: controller.signal,
  });

  // Chapters column (always visible beside Read Along on desktop; tabbed on mobile).
  const chapterItems = track.chapters.map(chapter => {
    const item = node('li', 'audio-chapter');
    const go = button('', () => play(track, chapter.start), 'audio-chapter-go');
    go.append(node('span', 'audio-chapter-time', clock(chapter.start)), studyText('span', 'audio-chapter-title', chapter.title));
    item.append(go);
    const target = recallTarget(chapter);
    if (target) {
      const link = button('', () => { location.hash = target.href; }, 'audio-recall');
      link.append(iconGlyph('external'));
      const label = `Open ${target.label}: ${target.title}`;
      link.setAttribute('aria-label', label);
      item.append(link);
    }
    return item;
  });

  const chaptersSection = node('section', 'audio-pane audio-pane-chapters');
  chaptersSection.setAttribute('aria-label', 'Chapters');
  if (chapterItems.length) {
    chaptersSection.append(node('h2', 'audio-pane-title', 'Chapters'), append(node('ol', 'audio-chapters'), ...chapterItems));
  }

  // Read Along sentences (immediately mounted and active by default for Ask Agent + tests).
  const sentenceButtons = [];
  const transcript = node('div', 'audio-transcript');
  if (track.sentences.length) {
    for (const chapter of track.chapters) {
      const lines = track.sentences.filter(sentence => sentence.chapter === chapter.key);
      if (!lines.length) continue;
      const paragraph = node('p');
      for (const sentence of lines) {
        const line = studyText('span', 'audio-sentence', sentence.text);
        line.setAttribute('role', 'button'); line.tabIndex = 0;
        line.dataset.sentenceIndex = String(sentenceButtons.length);
        sentenceButtons.push([sentence, line]); paragraph.append(line, ' ');
      }
      transcript.append(append(node('div', 'audio-passage'), studyText('p', 'eyebrow', chapter.title), paragraph));
    }
    const triggerSentence = target => {
      if (!getSelection()?.isCollapsed) return;
      const line = target.closest?.('.audio-sentence');
      if (!line || !transcript.contains(line)) return;
      const entry = sentenceButtons[Number(line.dataset.sentenceIndex)];
      if (entry) play(track, entry[0].start);
    };
    transcript.addEventListener('click', event => triggerSentence(event.target));
    transcript.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      if (event.target.closest?.('button, a')) return;
      const line = event.target.closest?.('.audio-sentence');
      if (!line || !transcript.contains(line)) return;
      event.preventDefault();
      const entry = sentenceButtons[Number(line.dataset.sentenceIndex)];
      if (entry) play(track, entry[0].start);
    });
    if (askAvailable) {
      const readAlongSelection = () => {
        const sel = getSelection();
        if (!sel || sel.isCollapsed || sel.rangeCount !== 1 || !root.isConnected) return null;
        const range = sel.getRangeAt(0);
        if (!transcript.contains(range.commonAncestorContainer)) return null;
        const quote = sel.toString().replace(/\s+/g, ' ').trim().slice(0, 2000);
        if (!quote) return null;
        const anchorEl = (range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement)?.closest?.('.audio-sentence');
        const idx = anchorEl ? Number(anchorEl.dataset.sentenceIndex) : -1;
        const chosen = idx >= 0 ? sentenceButtons[idx]?.[0] : null;
        const time = chosen ? chosen.start : position(track);
        const ch = track.chapters.length ? track.chapters[chapterIndex(track, time)] : null;
        return {
          kind: 'audio',
          stem: track.stem, revision: track.mediaRevision,
          title: track.title,
          partLabel: partLabel(track),
          chapter: ch?.title || '',
          time,
          duration: track.duration,
          paused: track !== current || player.paused,
          playing: track === current && !player.paused,
          dedicated: true,
          visible: true,
          interactedAt: performance.now(),
          sentenceIndex: idx >= 0 ? idx : sentenceIndexAt(track, time),
          quote,
        };
      };
      loadAsk().then(({ trackAsk }) => {
        if (!controller.signal.aborted) trackAsk(controller.signal, readAlongSelection);
      }).catch(() => {});
    }
  }

  // Up next queue (for mobile tab and easy jumping within the same playlist).
  const queueTracks = playlistTracks(pl.key);
  const queueList = node('ul', 'audio-upnext-list');
  for (const [idx, item] of queueTracks.entries()) {
    const li = node('li', 'audio-upnext-row');
    const a = button('', () => { location.hash = trackLink(item); }, 'audio-upnext-link');
    if (item.stem === track.stem) a.setAttribute('aria-current', 'page');
    a.append(
      node('span', 'audio-upnext-num small', String(idx + 1)),
      studyText('span', 'audio-upnext-title', withMode(item, item.title)),
      node('span', 'audio-upnext-dur small', clock(item.duration)),
    );
    li.append(a);
    queueList.append(li);
  }

  const hasIdeas = Array.isArray(track.concepts) && track.concepts.length > 0;
  const hasRead = track.sentences.length > 0;
  const hasQueue = queueTracks.length > 1;

  // Detail body: split Chapters + (Read along | Key ideas) on wide screens;
  // single clean tab bar (Read along | Chapters | Up next | Key ideas) on narrow screens.
  const body = node('div', 'audio-detail-body');
  const tabDefs = [
    ...(hasRead ? [{ key: 'read', label: 'Read along', mobileOnly: false }] : []),
    ...(chapterItems.length ? [{ key: 'chapters', label: `Chapters · ${chapterItems.length}`, mobileOnly: true }] : []),
    ...(hasIdeas ? [{ key: 'ideas', label: `Key ideas · ${track.concepts.length}`, mobileOnly: false }] : []),
    ...(hasQueue ? [{ key: 'queue', label: 'Up next', mobileOnly: true }] : []),
  ];
  let activeTab = hasRead ? 'read' : chapterItems.length ? 'chapters' : hasIdeas ? 'ideas' : 'queue';

  const tabBar = node('div', 'audio-sub-tabs');
  tabBar.setAttribute('role', 'tablist');
  tabBar.setAttribute('aria-label', 'Track sections');
  const tabBtns = new Map();
  for (const def of tabDefs) {
    const btn = button(def.label, () => selectTab(def.key), `audio-sub-tab${def.mobileOnly ? ' mobile-only' : ''}`);
    btn.setAttribute('role', 'tab');
    btn.setAttribute('aria-selected', String(def.key === activeTab));
    tabBtns.set(def.key, btn);
    tabBar.append(btn);
  }

  const readPane = node('section', 'audio-pane audio-pane-read');
  if (hasRead) {
    if (!hasIdeas) readPane.append(node('h2', 'audio-pane-title audio-desktop-only', 'Read along'));
    readPane.append(transcript);
  } else readPane.hidden = true;
  const ideasPane = node('section', 'audio-pane audio-pane-ideas');
  if (hasIdeas) ideasPane.append(renderKeyIdeasGlossary(track.concepts)); else ideasPane.hidden = true;
  const queuePane = node('section', 'audio-pane audio-pane-queue mobile-only');
  if (hasQueue) queuePane.append(queueList); else queuePane.hidden = true;

  const rightCol = node('div', 'audio-detail-right');
  const showDesktopTabs = (hasRead && hasIdeas) || tabDefs.some(d => d.mobileOnly);
  if (showDesktopTabs) {
    if (!(hasRead && hasIdeas)) tabBar.classList.add('mobile-only');
    rightCol.append(tabBar);
  }
  rightCol.append(readPane, ideasPane, queuePane);

  function selectTab(key) {
    activeTab = key;
    body.dataset.tab = key;
    for (const [k, btn] of tabBtns) btn.setAttribute('aria-selected', String(k === key));
    chaptersSection.dataset.mobileActive = String(key === 'chapters');
    // On entry the shell still has to mount the page and restore its scroll position.
    // Align once after that, without moving focus or changing the playback position.
    if (key === 'read') queueMicrotask(() => requestAnimationFrame(() => {
      if (controller.signal.aborted || !shownSentence || !shownSentence.getClientRects().length) return;
      const { top, bottom } = readingBounds();
      const rect = shownSentence.getBoundingClientRect();
      if (rect.top < top || rect.bottom > bottom) {
        shownSentence.scrollIntoView({ block: 'center', behavior: 'instant' });
      }
    }));
  }
  selectTab(activeTab);

  // Desktop: scroll holds Header + Split Body, playerBar is pinned Row 2 of root.
  // Mobile (< 800px): playerBar moves directly below Header for natural DOM & thumb-zone order.
  body.append(chaptersSection, rightCol);
  inner.append(header, body);
  scroll.append(inner);
  root.append(scroll);
  const mobileMq = matchMedia('(max-width: 799px)');
  const placePlayer = () => {
    if (mobileMq.matches) {
      if (playerBar.previousElementSibling !== header) header.after(playerBar);
    } else if (playerBar.parentElement !== root) {
      root.append(playerBar);
    }
  };
  placePlayer();
  mobileMq.addEventListener('change', placePlayer, { signal: controller.signal });
  addEventListener('resize', placePlayer, { signal: controller.signal });

  let shownChapter = -1, shownSentence = null, activeSentenceIndex = -1;
  let followsPlayer = false;
  function readingBounds() {
    if (!mobileMq.matches) return scroll.getBoundingClientRect();
    return { top: document.querySelector('.sidebar')?.getBoundingClientRect().bottom || 0, bottom: innerHeight };
  }
  function findSentence(now) {
    const len = sentenceButtons.length;
    if (!len) return -1;
    const matches = pos => pos >= 0 && pos < len && now >= sentenceButtons[pos][0].start - 0.15
      && now < (pos + 1 < len ? sentenceButtons[pos + 1][0].start - 0.15 : Infinity);
    if (matches(activeSentenceIndex)) return activeSentenceIndex;
    if (matches(activeSentenceIndex + 1)) return activeSentenceIndex + 1;
    let lo = 0, hi = len - 1, found = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (now >= sentenceButtons[mid][0].start - 0.15) { found = mid; lo = mid + 1; }
      else hi = mid - 1;
    }
    return matches(found) ? found : -1;
  }
  function paintTrack(activeChapter) {
    // Keep targeting what was playing across a pause, even before its event fires.
    // Opening a lesson with no playback still starts that lesson.
    if (!player.paused) followsPlayer = true;
    playerBar.paint(activeChapter);
    const now = position(track);
    const index = track.chapters.length ? (track === current && activeChapter !== undefined ? activeChapter : chapterIndex(track, now)) : -1;
    if (index !== shownChapter) {
      shownChapter = index;
      chapterItems.forEach((item, pos) => (pos === index ? item.setAttribute('aria-current', 'true') : item.removeAttribute('aria-current')));
    }
    activeSentenceIndex = now > 0 ? findSentence(now) : -1;
    const active = activeSentenceIndex >= 0 ? sentenceButtons[activeSentenceIndex] : null;
    if (active?.[1] !== shownSentence) {
      const previous = shownSentence, rect = previous?.getBoundingClientRect();
      const bounds = rect && readingBounds();
      const watching = rect && rect.bottom > bounds.top && rect.top < bounds.bottom;
      previous?.removeAttribute('aria-current');
      shownSentence = active?.[1] || null;
      shownSentence?.setAttribute('aria-current', 'true');
      if (watching && shownSentence) shownSentence.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    }
  }

  workspaceBarVisible = true;
  view = {
    root, paint: paintTrack,
    getTrack(target) {
      // Reading a different lesson should not switch what Space pauses or resumes.
      if (current && followsPlayer && !playerBar.contains(target)) return current;
      return track;
    },
  };
  pageTrack = track;
  pageMountedAt = performance.now();
  paintTrack();
  notifyAskMedia(false);
  return {
    root,
    heading,
    title: track.title,
    current: track.stem,
    workspace: true,
    scrollContainer: scroll,
    dispose() {
      controller.abort();
      workspaceBarVisible = false;
      if (pageTrack === track) pageTrack = null;
      notifyAskMedia(false);
    },
  };
}

function decode(value) { try { return decodeURIComponent(value || ''); } catch { return ''; } }
export function renderAudio(hash) {
  const [pathPart, queryPart = ''] = String(hash || '').split('?');
  const key = decode(pathPart.split('/')[1]);
  const requestedType = new URLSearchParams(queryPart).get('type');
  const track = key ? tracks.find(item => item.stem === key) : null;
  const page = track ? trackPage(track, requestedType) : libraryPage(Boolean(key), requestedType);
  queueMicrotask(syncDock);
  return page;
}

export function audioOutline(currentStem = '') {
  const nav = node('nav', 'unit-list'); nav.setAttribute('aria-label', 'Audio');
  const available = populatedPlaylists();
  const activeTrack = tracks.find(t => t.stem === currentStem) || current;
  const activePlKey = activeTrack ? playlistOf(activeTrack).key : state.playlist || available[0]?.key;

  const makeLink = track => {
    const link = node('a', 'unit-link'); setRoute(link, trackLink(track));
    const meta = [partShort(track), minutes(track.duration)].filter(Boolean).join(' · ');
    link.append(node('span', 'small', withMode(track, meta)), studyText('span', 'unit-title', track.title));
    if (track.stem === currentStem) link.setAttribute('aria-current', 'page');
    return link;
  };

  if (available.length <= 1) {
    for (const pl of available) for (const track of playlistTracks(pl.key)) nav.append(makeLink(track));
    return nav;
  }

  for (const pl of available) {
    const items = playlistTracks(pl.key);
    const group = node('details', 'unit-group audio-outline-group');
    const summary = node('summary');
    const entry = append(node('span', 'unit-entry'), node('span', 'unit-title', pl.label));
    summary.append(entry, node('span', 'small audio-outline-count', String(items.length)));
    const children = node('div', 'group-children');
    for (const track of items) children.append(makeLink(track));
    group.append(summary, children);
    group.open = expandedShelves.has(pl.key) ? expandedShelves.get(pl.key) : pl.key === activePlKey;
    group.addEventListener('toggle', () => expandedShelves.set(pl.key, group.open));
    nav.append(group);
  }
  return nav;
}

// The floating mini player sits outside the app's page, so it keeps playing while the student
// moves between workspaces. Inside Audio, the workspace's own transport bar owns playback.
export function mountAudioDock() {
  if (dock || !tracks.length) return;
  dock = node('section', 'audio-dock'); dock.setAttribute('aria-label', 'Now playing'); dock.hidden = true;
  let dockHref = '';
  const progress = seekBar(() => current);
  const title = button('', () => { if (dockHref) location.hash = dockHref; }, 'audio-dock-title');
  const name = node('span', 'audio-dock-name'), chapter = node('span', 'audio-dock-chapter small');
  title.append(name, chapter);
  const transport = playbackControls(() => current, false);
  const close = control('Close player', 'close', () => {
    // Relinquish focus immediately, before the next key can reactivate the hidden button.
    close.blur();
    player.pause(); state.closed = true; saveState(); syncDock(); notifyAskMedia(false);
  }, 'audio-close');
  close.setAttribute('aria-description', 'Close player and restore page shortcuts');
  const actions = node('div', 'audio-dock-actions');
  if (askAvailable) actions.append(control('Ask about this audio', 'sparkle', () => {
    notifyAskMedia(true);
    loadAsk().then(({ openAsk }) => openAsk());
  }, 'audio-ask'));
  actions.append(close);
  dock.append(title, transport, actions, progress);
  dock.addEventListener('click', event => {
    if (event.target === dock || event.target === transport) notifyAskMedia(true);
  });
  // Pointer clicks can leave Space bound to a previous skip or sentence.
  // Keep normal Space activation for controls reached by keyboard.
  document.addEventListener('click', event => {
    if (!event.detail) return;
    const control = event.target.closest('.audio-skip, .audio-track-nav, .audio-row-lead, .audio-chapter-go, .audio-sentence');
    if (control && control === document.activeElement) control.blur();
  }, true);
  for (const name of ['pointerdown', 'focusin', 'blur', 'hashchange', 'pagehide', 'study-activity-change']) {
    window.addEventListener(name, cancelArrow);
  }
  let shown = '';
  dock.paint = activeChapter => {
    if (!current) return;
    const now = position(current);
    const index = activeChapter !== undefined ? activeChapter : chapterIndex(current, now);
    progress.paint(current, now, index);
    transport.paint(current, !player.paused);
    const parts = [current.title, withMode(current, current.chapters[index]?.title || '')];
    if (parts.join('\n') !== shown) {
      shown = parts.join('\n'); [name.textContent, chapter.textContent] = parts;
      dockHref = trackLink(current); title.setAttribute('aria-label', `${withMode(current, current.title)}, open track`);
    }
  };
  document.body.append(dock);
  // A reload keeps the last track ready where it stopped, paused, unless the student closed it.
  const last = tracks.find(track => track.stem === state.last);
  if (last && !state.closed) load(last, undefined, { restore: true });
  syncDock();
}
export function syncDock() {
  if (!dock) return;
  const inAudioWorkspace = Boolean(document.querySelector('.audio-workspace'));
  const visible = Boolean(current) && !state.closed && !inAudioWorkspace;
  if (dock.hidden !== visible) return;
  cancelArrow();
  dock.hidden = !visible;
  document.documentElement.toggleAttribute('data-audio-dock', visible);
  document.dispatchEvent(new Event('audio-dock-change'));
}
