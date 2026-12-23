import data from '../../data.mjs';
import { node, studyText, append, button } from '../shell/dom.mjs';
import { iconGlyph } from '../shell/navigation.mjs';

// The local preview builds the index on request; a published site carries it as a file.
let tracks = [], playlistName = '';
export async function loadAudio() {
  try {
    const options = { signal: AbortSignal.timeout(10000) };
    if (!data.hosted) options.cache = 'no-store';
    const response = await fetch('audio/index.json', options);
    const value = response.ok ? await response.json() : null;
    if (Array.isArray(value?.tracks)) tracks = value.tracks;
    // The preview names the download in its header; a static host needs the name here.
    if (typeof value?.download === 'string') playlistName = value.download;
  } catch { /* opened without the local preview */ }
  return tracks;
}
export const hasAudio = () => tracks.length > 0;

const PLAYLISTS = [
  { key: 'lessons', kind: 'study', label: 'Lessons', singular: 'Lesson', desc: 'Teach course topics from scratch by ear', icon: 'book' },
  { key: 'exam', kind: 'exam', label: 'Exam', singular: 'Exam', desc: 'Fast refreshers for cheatsheet entries, patterns and traps', icon: 'target' },
  { key: 'exercises', kind: 'exercises', label: 'Exercises', singular: 'Exercise walkthrough', desc: 'Spoken walkthroughs of weekly exercises', icon: 'pencil' },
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
function saveState() { try { localStorage.setItem(stateKey, JSON.stringify(state)); } catch { /* lasts for this page */ } }
function heard(track) { const entry = track ? state.tracks[track.stem] : null; return entry && entry.revision === track.revision ? entry : null; }
function updated(track) { const entry = track ? state.tracks[track.stem] : null; return Boolean(entry && entry.revision !== track.revision); }

// Ascending playback rates including slower 0.75× listening for dense material.
const RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];
function readSavedRate() {
  const r = readJson(prefsKey).rate;
  return RATES.includes(r) ? r : 1;
}

const player = new Audio(); player.preload = 'metadata';
let current = null, frame = 0, savedAt = 0, dock = null, view = null, pageTrack = null;
let workspaceBarVisible = false;
let lastInteractedAt = 0, pageMountedAt = 0, restoring = false, lastNotifiedSecond = -1;
const expandedShelves = new Map();
const askableAudio = !data.hosted && !matchMedia('(pointer: coarse)').matches;
let askModule = null, askMediaRegistered = false;
const loadAsk = () => (askModule ||= import('../ask/ask.mjs'));
function notifyAskMedia(interacted = false) {
  if (interacted) lastInteractedAt = performance.now();
  if (!askableAudio) return;
  loadAsk().then(({ trackMedia, notifyMedia }) => {
    if (!askMediaRegistered) { askMediaRegistered = true; trackMedia(audioAskSnapshot); }
    notifyMedia(interacted);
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
    stem: track.stem,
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
if (askableAudio) {
  loadAsk().then(({ trackMedia }) => {
    if (!askMediaRegistered) { askMediaRegistered = true; trackMedia(audioAskSnapshot); }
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
function remember(done = false) {
  // Until a newly chosen track has loaded, its position is not yet the student's.
  if (!current || !player.readyState) return;
  state.tracks[current.stem] = { time: done ? 0 : Math.floor(player.currentTime), revision: current.revision, done: done || Boolean(heard(current)?.done && !player.currentTime) };
  state.last = current.stem; saveState(); savedAt = Date.now();
}
let pendingSeek = null;
function cancelPendingSeek() {
  pendingSeek?.abort();
  pendingSeek = null;
}
function seekOnMetadata(target, isRestore = false) {
  cancelPendingSeek();
  pendingSeek = new AbortController();
  player.addEventListener('loadedmetadata', () => {
    pendingSeek = null;
    const clamped = Number.isFinite(player.duration) ? Math.max(0, Math.min(player.duration, target)) : target;
    if (isRestore && restoring) restoring = Math.abs(player.currentTime - clamped) >= 0.01;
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
      else seekOnMetadata(at, restore);
    }
    return;
  }
  cancelPendingSeek();
  if (current) remember();
  restoring = restore;
  current = track; state.last = track.stem; state.closed = false; saveState();
  player.src = track.track;
  player.defaultPlaybackRate = player.playbackRate = savedRate;
  // Resume a few seconds back, so the sentence the student stopped in starts again.
  const entry = heard(track);
  const target = at !== undefined ? at : (entry && !entry.done && entry.time > 5 ? entry.time - 3 : undefined);
  if (target !== undefined) seekOnMetadata(target, restore);
  else if (restore) restoring = false;
  session(); paint(); syncDock();
  if (!restore) notifyAskMedia(true);
}
function play(track, at) {
  if (!track) return;
  restoring = false;
  load(track, at);
  notifyAskMedia(true);
  const pending = player.play();
  paint();
  pending?.catch(() => { paint(); });
}
const toggle = track => {
  if (!track) return;
  restoring = false;
  if (track === current && !player.paused) player.pause();
  else play(track);
};
function seek(seconds) {
  if (!current) return;
  restoring = false;
  cancelPendingSeek();
  const target = Math.max(0, Math.min(current.duration, seconds));
  if (player.readyState) { player.currentTime = target; paint(); }
  else seekOnMetadata(target);
  notifyAskMedia(true);
}
function switchTrack(delta, { followRoute = false } = {}) {
  const base = current || pageTrack;
  const target = adjacentTrack(base, delta);
  if (!target) return;
  const wasPlaying = Boolean(current && !player.paused);
  if (wasPlaying) play(target, heard(target) && !heard(target).done ? undefined : 0);
  else load(target, heard(target) && !heard(target).done ? undefined : 0);
  if (followRoute && pageTrack && pageTrack.stem !== target.stem) {
    location.hash = trackLink(target);
  }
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
    play: () => player.play().catch(() => {}), pause: () => player.pause(),
    seekbackward: () => seek(player.currentTime - 15), seekforward: () => seek(player.currentTime + 30),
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
player.addEventListener('play', () => { restoring = false; if (!frame) frame = requestAnimationFrame(loop); paint(); notifyAskMedia(true); });
player.addEventListener('pause', () => { remember(); paint(); if (!restoring && !player.ended) notifyAskMedia(true); });
for (const name of ['seeked', 'durationchange', 'loadedmetadata', 'ratechange']) {
  player.addEventListener(name, () => {
    paint();
    if (name === 'seeked') {
      if (restoring) { restoring = false; notifyAskMedia(false); return; }
      notifyAskMedia(true);
    }
  });
}
player.addEventListener('ended', () => {
  const finished = current; remember(true);
  const next = nextTrack(finished);
  if (next) {
    play(next, heard(next) && !heard(next).done ? undefined : 0);
    if (pageTrack && pageTrack.stem === finished?.stem) location.hash = trackLink(next);
  } else paint();
});

function control(label, icon, handler, className = '') {
  const element = button('', handler, `audio-button ${className}`.trim());
  element.setAttribute('aria-label', label); element.title = label; element.append(iconGlyph(icon));
  return element;
}
function skipControl(seconds, getTrack = () => current) {
  const element = control(
    seconds < 0 ? `Back ${-seconds} seconds` : `Forward ${seconds} seconds`,
    seconds < 0 ? 'back' : 'ahead',
    () => { const t = getTrack(); if (!t) return; load(t); seek(player.currentTime + seconds); },
    'audio-skip',
  );
  element.append(node('span', 'audio-skip-label', String(Math.abs(seconds))));
  return element;
}
function setPlayControl(element, playing) {
  if (element.dataset.playing === String(playing)) return;
  element.dataset.playing = String(playing);
  const label = playing ? 'Pause' : 'Play';
  element.setAttribute('aria-label', label); element.title = label; element.replaceChildren(iconGlyph(playing ? 'pause' : 'play'));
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
      trigger.title = `Playback speed (${text})`;
    }
    for (const opt of options) opt.setAttribute('aria-checked', String(Number(opt.dataset.rate) === rate));
  };
  return picker;
}

// Chapter-segmented scrub bar with hover chapter tooltip and keyboard slider support.
function seekBar(getTrack, onSeek, signal) {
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
    if (event.button || !getTrack()) return;
    event.preventDefault(); bar.setPointerCapture(event.pointerId); scrubbing = true;
    hoverAt(event.clientX); onSeek(timeAt(event.clientX));
  });
  bar.addEventListener('pointermove', event => {
    if (scrubbing) { hoverAt(event.clientX); onSeek(timeAt(event.clientX)); }
    else if (event.pointerType === 'mouse' && getTrack()) hoverAt(event.clientX);
  });
  const endScrub = event => { scrubbing = false; if (event.pointerType !== 'mouse') delete bar.dataset.hover; };
  bar.addEventListener('pointerup', endScrub);
  bar.addEventListener('pointercancel', endScrub);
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
  let lastWhole = -1, lastChapter = -1;
  bar.paint = (track, now, index) => {
    if (track !== builtFor) { rebuild(track); lastWhole = -1; lastChapter = -1; }
    if (!track) return;
    bar.style.setProperty('--played', now / track.duration);
    const whole = Math.floor(now), chapter = Math.max(0, index);
    if (whole !== lastWhole || chapter !== lastChapter) {
      lastWhole = whole; lastChapter = chapter;
      bar.setAttribute('aria-valuenow', String(whole));
      const title = chapters[chapter]?.title;
      bar.setAttribute('aria-valuetext', `${clock(now)} of ${clock(track.duration)}${title ? `, ${title}` : ''}`);
    }
  };
  return bar;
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
    const unit = data.units.find(value => value.key === item.unit), block = unit?.blocks[item.index];
    if (block?.title) return { href: `#lessons/${unit.key}/content/${block.key}`, title: block.title, label: 'Lesson' };
  }
  const unit = data.units.find(value => (chapter.recall || []).some(item => item.unit === value.key));
  return unit ? { href: `#lessons/${unit.key}/content`, title: unit.title, label: 'Lesson' } : null;
}

function trackPreviewLine(track) {
  const entry = heard(track);
  const parts = [];
  if (entry && !entry.done && entry.time > 5 && track.chapters.length) {
    const ch = track.chapters[chapterIndex(track, entry.time)];
    if (ch?.title) parts.push(`Ch. ${chapterIndex(track, entry.time) + 1}: ${ch.title}`);
  }
  if (track.chapters.length) {
    const names = track.chapters.slice(0, 3).map(c => c.title).filter(Boolean);
    if (!parts.length && names.length) parts.push(`${plural(track.chapters.length, 'chapter')} · ${names.join(', ')}`);
    else parts.push(plural(track.chapters.length, 'chapter'));
  }
  if (track.concepts?.length) parts.push(plural(track.concepts.length, 'key idea'));
  return parts.join(' · ') || minutes(track.duration);
}

function equalizerGlyph() {
  const eq = node('span', 'audio-eq');
  eq.setAttribute('aria-hidden', 'true');
  eq.append(node('i'), node('i'), node('i'));
  return eq;
}

// One unified player bar/deck used in both Playlist view (bottom transport) and Track Detail
// (pinned bottom transport on desktop, thumb-zone Now Playing stage on mobile).
function buildPlayerBar({ getTrack, isDetail, signal, mobileMini = false }) {
  const bar = node('section', `audio-player ${mobileMini ? 'audio-mobile-mini' : isDetail ? 'audio-transport is-detail' : 'audio-transport is-library'}`);
  bar.setAttribute('aria-label', 'Player');
  const getActive = () => getTrack();
  const seekEl = seekBar(getActive, seconds => {
    const t = getActive(); if (!t) return;
    load(t); seek(seconds);
  }, signal);

  let infoHref = '', viewHref = '', otherHref = '';
  const goHash = hash => { if (hash) location.hash = hash; };

  const infoLink = button('', () => goHash(infoHref), 'audio-now');
  const art = node('span', 'audio-art xs');
  const nowText = node('span', 'audio-now-text');
  const nowTitle = node('span', 'audio-now-title');
  const nowSub = node('span', 'audio-now-sub small');
  nowText.append(nowTitle, nowSub);
  infoLink.append(art, nowText);

  const prevBtn = control('Previous track', 'chapterBack', () => switchTrack(-1, { followRoute: isDetail }), 'audio-track-nav');
  const backBtn = skipControl(-15, getActive);
  const playBtn = control('Play', 'play', () => toggle(getActive()), 'audio-main');
  const aheadBtn = skipControl(30, getActive);
  const nextBtn = control('Next track', 'chapterNext', () => switchTrack(1, { followRoute: isDetail }), 'audio-track-nav');
  const transport = append(node('div', 'audio-controls'), prevBtn, backBtn, playBtn, aheadBtn, nextBtn);

  const readout = node('div', 'audio-readout');
  const timeEl = node('span', 'audio-time'), chapterEl = node('span', 'audio-chapter-name');
  readout.append(timeEl, chapterEl);

  const speed = speedMenu(signal);
  let downloadLink = null;
  if (isDetail && !mobileMini) {
    downloadLink = node('a', 'audio-button audio-download small');
    downloadLink.download = '';
    downloadLink.setAttribute('aria-label', 'Download audio');
    downloadLink.title = 'Download audio';
    downloadLink.append(iconGlyph('download'), node('span', 'audio-download-label', 'Download'));
  }
  const viewAction = button('', () => goHash(viewHref), 'audio-view-switch small');
  const right = append(node('div', 'audio-transport-right'), speed, ...(downloadLink ? [downloadLink] : []), viewAction);

  // Subtle ribbon shown on a Track Detail page only if a *different* track is actively playing.
  const otherRibbon = node('div', 'audio-other-playing');
  otherRibbon.hidden = true;
  const otherLink = button('', () => goHash(otherHref), 'audio-other-link small');
  const otherPause = control('Pause current track', 'pause', () => player.pause(), 'audio-other-pause');
  otherRibbon.append(otherLink, otherPause);

  const mobileProgress = node('span', 'audio-mini-progress');
  const mobileBtns = append(
    node('div', 'audio-mini-controls'),
    control('Play', 'play', () => toggle(getActive()), 'audio-mini-play'),
    control('Next track', 'chapterNext', () => switchTrack(1, { followRoute: false }), 'audio-track-nav'),
  );

  if (mobileMini) {
    bar.append(mobileProgress, infoLink, mobileBtns);
  } else {
    bar.append(otherRibbon, seekEl, readout, append(node('div', 'audio-transport-row'), infoLink, transport, right));
  }

  // Player keyboard shortcuts when focused inside the player: Space/k, j/l, Shift+P/N for tracks.
  bar.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.target.closest('button, a, summary') && (event.key === ' ' || event.key === 'Enter')) return;
    const t = getActive();
    if (!t) return;
    if (event.shiftKey && event.key.toLowerCase() === 'n') { event.preventDefault(); switchTrack(1, { followRoute: isDetail }); return; }
    if (event.shiftKey && event.key.toLowerCase() === 'p') { event.preventDefault(); switchTrack(-1, { followRoute: isDetail }); return; }
    const action = {
      ' ': () => toggle(t),
      k: () => toggle(t),
      j: () => { load(t); seek(player.currentTime - 15); },
      l: () => { load(t); seek(player.currentTime + 30); },
    }[event.key.length === 1 ? event.key.toLowerCase() : event.key];
    if (!action) return;
    event.preventDefault(); action();
  });

  let shownTrack = null, shownTime = '', shownSub = '', shownChapter = '';
  bar.paint = activeChapter => {
    const track = getActive();
    if (!track) { bar.hidden = true; return; }
    bar.hidden = false;
    const isCur = track === current;
    const playing = isCur && !player.paused;
    const now = position(track);
    const chIdx = track.chapters.length ? (isCur && activeChapter !== undefined ? activeChapter : chapterIndex(track, now)) : 0;
    const chTitle = track.chapters[chIdx]?.title || '';
    const pl = playlistOf(track);

    if (track !== shownTrack) {
      shownTrack = track;
      art.replaceChildren(iconGlyph(pl.icon));
      nowTitle.textContent = track.title;
      infoHref = isDetail ? playlistLink(pl.key) : trackLink(track);
      infoLink.setAttribute('aria-label', isDetail ? `${track.title}, back to ${pl.label} playlist` : `${track.title}, open chapters and read along`);
      if (downloadLink) downloadLink.href = track.track;
      viewHref = isDetail ? playlistLink(pl.key) : trackLink(track);
      const actionLabel = isDetail ? 'Playlist' : 'Read along';
      viewAction.setAttribute('aria-label', actionLabel);
      viewAction.title = actionLabel;
      viewAction.replaceChildren(iconGlyph('contents'), node('span', '', actionLabel));
    }

    const otherActive = Boolean(isDetail && !mobileMini && current && current !== track && !player.paused);
    otherRibbon.hidden = !otherActive;
    if (otherActive) {
      otherHref = trackLink(current);
      otherLink.textContent = `Playing: ${current.title}`;
    }

    const timeText = `${clock(now)} / ${clock(track.duration)}`;
    const subText = chTitle ? `${chTitle} · ${timeText}` : timeText;
    if (subText !== shownSub) { shownSub = subText; nowSub.textContent = subText; }
    if (timeText !== shownTime) { shownTime = timeText; timeEl.textContent = timeText; }
    if (chTitle !== shownChapter) { shownChapter = chTitle; chapterEl.textContent = chTitle; }

    if (mobileMini) {
      mobileProgress.style.setProperty('--played', now / track.duration);
      setPlayControl(mobileBtns.children[0], playing);
      mobileBtns.children[1].disabled = !nextTrack(track);
    } else {
      seekEl.paint(track, now, chIdx);
      setPlayControl(playBtn, playing);
      prevBtn.disabled = !prevTrack(track);
      nextBtn.disabled = !nextTrack(track);
      const rate = isCur ? player.playbackRate : readSavedRate();
      speed.paint(rate);
    }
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
    inner.append(tabs);
  }

  // Playlist hero: emblem, title, description, track count & total minutes, primary Play/Continue button.
  const firstUnfinished = plTracks.find(t => !heard(t)?.done) || plTracks[0];
  const hero = node('section', 'audio-pl-hero');
  hero.setAttribute('aria-label', `${pl.label} playlist`);
  const heroArt = append(node('span', 'audio-art'), iconGlyph(pl.icon));
  const heroInfo = append(
    node('div', 'audio-pl-info'),
    node('h2', 'audio-pl-title', pl.label),
    node('p', 'small audio-pl-desc', `${pl.desc} · ${plural(plTracks.length, 'track')} · ${minutes(plDuration)}`),
  );
  const heroPlay = button('', () => {
    const inThis = current && playlistOf(current).key === pl.key ? current : firstUnfinished;
    toggle(inThis);
  }, 'primary audio-pl-play');
  const heroPlayIcon = node('span', 'audio-pl-play-icon');
  const heroPlayText = node('span', '', 'Play');
  heroPlay.append(heroPlayIcon, heroPlayText);
  const download = node('a', 'audio-download audio-action-pill small');
  download.href = 'audio/playlist.zip';
  download.download = playlistName;
  download.setAttribute('aria-label', 'Download playlist');
  download.title = 'Download all audio (.zip)';
  download.append(iconGlyph('download'), node('span', 'audio-download-label', 'Download'));
  const heroActions = append(node('div', 'audio-pl-actions'), heroPlay, download);
  hero.append(heroArt, heroInfo, heroActions);
  inner.append(hero);

  // Rich playlist rows.
  const shelfSection = node('section', 'audio-shelf');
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
    const sub = node('span', 'audio-row-sub small', trackPreviewLine(track));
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
  const desktopBar = buildPlayerBar({ getTrack: activeBarTrack, isDetail: false, signal: controller.signal });
  const mobileBar = buildPlayerBar({ getTrack: activeBarTrack, isDetail: false, signal: controller.signal, mobileMini: true });
  root.append(scroll, desktopBar, mobileBar);

  function paintLibrary(activeChapter) {
    const activeInPlaylist = current && playlistOf(current).key === pl.key ? current : null;
    const plPlaying = Boolean(activeInPlaylist && !player.paused);
    heroPlayIcon.replaceChildren(iconGlyph(plPlaying ? 'pause' : 'play'));
    const resumable = activeInPlaylist || plTracks.find(t => heard(t)?.time > 5 && !heard(t)?.done);
    heroPlayText.textContent = plPlaying ? 'Pause' : resumable ? 'Continue' : `Play ${pl.label}`;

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
      lead.setAttribute('aria-label', `${isPlaying ? 'Pause' : 'Play'} ${track.title}`);

      let statusText = clock(track.duration);
      status.classList.remove('is-playing', 'is-done', 'is-updated');
      if (isUpd) { statusText = 'Updated'; status.classList.add('is-updated'); }
      else if (isPlaying) { statusText = 'Playing'; status.classList.add('is-playing'); }
      else if (isDone) { statusText = `✓ ${clock(track.duration)}`; status.classList.add('is-done'); }
      else if (now > 5) { statusText = `${minutes(track.duration - now)} left`; }
      if (status.textContent !== statusText) status.textContent = statusText;

      const showProg = !isDone && now > 5 && pct > 0 && pct < 99;
      prog.hidden = !showProg;
      if (showProg) progFill.style.width = `${pct.toFixed(1)}%`;

      if (isCur && track.chapters.length) {
        const idx = activeChapter !== undefined ? activeChapter : chapterIndex(track, now);
        const ch = track.chapters[idx];
        const liveSub = ch?.title ? `Ch. ${idx + 1}: ${ch.title} · ${plural(track.chapters.length, 'chapter')}` : trackPreviewLine(track);
        if (sub.textContent !== liveSub) sub.textContent = liveSub;
      }
    }
    desktopBar.paint(activeChapter);
    mobileBar.paint(activeChapter);
  }

  workspaceBarVisible = true;
  view = { root, paint: paintLibrary };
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

function trackPage(track) {
  const controller = new AbortController();
  const pl = playlistOf(track);
  state.playlist = pl.key; saveState();
  const root = node('div', 'audio-workspace audio-detail');
  root.dataset.audioTrack = track.stem;

  const scroll = node('div', 'audio-scroll');
  const inner = node('div', 'audio-inner audio-detail-inner');

  const topRow = node('div', 'audio-detail-nav');
  const back = button('', () => { location.hash = playlistLink(pl.key); }, 'audio-back small');
  back.append(iconGlyph('left'), node('span', '', pl.label));
  topRow.append(back);

  const heading = studyText('h1', '', track.title);
  const header = node('div', 'audio-detail-head');
  const metaBits = [pl.singular, partLabel(track), minutes(track.duration), plural(track.chapters.length, 'chapter')].filter(Boolean);
  header.append(topRow, node('p', 'eyebrow', metaBits.join(' · ')), heading);
  if (updated(track)) header.append(node('p', 'notice', 'Updated since you last listened.'));

  const parts = seriesOf(track);
  if (parts.length > 1) {
    const nav = node('nav', 'audio-series');
    nav.setAttribute('aria-label', 'Series parts');
    for (const part of parts) {
      const link = button(`Part ${part.series.part}`, () => { location.hash = trackLink(part); }, 'audio-series-part small');
      link.title = part.title;
      if (part.stem === track.stem) link.setAttribute('aria-current', 'page');
      nav.append(link);
    }
    header.append(nav);
  }
  inner.append(header);

  // One unified player bar: pinned bottom transport on desktop, right under the header on mobile.
  const playerBar = buildPlayerBar({
    getTrack: () => track,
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
      link.setAttribute('aria-label', label); link.title = label;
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
    if (askableAudio) {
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
          stem: track.stem,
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
        if (!controller.signal.aborted) trackAsk({ selection: readAlongSelection, section: () => null }, controller.signal);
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
      studyText('span', 'audio-upnext-title', item.title),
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
    ...(chapterItems.length ? [{ key: 'chapters', label: `Chapters (${chapterItems.length})`, mobileOnly: true }] : []),
    ...(hasIdeas ? [{ key: 'ideas', label: `Key ideas (${track.concepts.length})`, mobileOnly: false }] : []),
    ...(hasQueue ? [{ key: 'queue', label: `Up next (${queueTracks.length})`, mobileOnly: true }] : []),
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
  if (hasRead) readPane.append(transcript); else readPane.hidden = true;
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
    playerBar.paint(activeChapter);
    const now = position(track);
    const index = track.chapters.length ? (track === current && activeChapter !== undefined ? activeChapter : chapterIndex(track, now)) : -1;
    if (index !== shownChapter) {
      shownChapter = index;
      chapterItems.forEach((item, pos) => (pos === index ? item.setAttribute('aria-current', 'true') : item.removeAttribute('aria-current')));
    }
    activeSentenceIndex = track === current && player.currentTime > 0 ? findSentence(now) : -1;
    const active = activeSentenceIndex >= 0 ? sentenceButtons[activeSentenceIndex] : null;
    if (active?.[1] !== shownSentence) {
      const previous = shownSentence, rect = previous?.getBoundingClientRect();
      const watching = rect && rect.bottom > 0 && rect.top < innerHeight;
      previous?.removeAttribute('aria-current');
      shownSentence = active?.[1] || null;
      shownSentence?.setAttribute('aria-current', 'true');
      if (watching && shownSentence) shownSentence.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    }
  }

  workspaceBarVisible = true;
  view = { root, paint: paintTrack };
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
  const page = track ? trackPage(track) : libraryPage(Boolean(key), requestedType);
  queueMicrotask(syncDock);
  return page;
}

export function audioOutline(currentStem = '') {
  const nav = node('nav', 'unit-list'); nav.setAttribute('aria-label', 'Audio');
  const available = populatedPlaylists();
  const activeTrack = tracks.find(t => t.stem === currentStem) || current;
  const activePlKey = activeTrack ? playlistOf(activeTrack).key : state.playlist || available[0]?.key;

  const makeLink = track => {
    const link = node('a', 'unit-link'); link.href = trackLink(track);
    const meta = [partShort(track) || (available.length === 1 ? playlistOf(track).singular : ''), minutes(track.duration)].filter(Boolean).join(' · ');
    link.append(node('span', 'small', meta), studyText('span', 'unit-title', track.title));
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
  const progress = node('span', 'audio-dock-progress'), title = button('', () => { if (dockHref) location.hash = dockHref; }, 'audio-dock-title');
  const name = node('span', 'audio-dock-name'), chapter = node('span', 'audio-dock-chapter small');
  title.append(name, chapter);
  const prevBtn = control('Previous track', 'chapterBack', () => switchTrack(-1), 'audio-dock-prev');
  const playButton = control('Play', 'play', () => current && toggle(current), 'audio-main');
  const nextBtn = control('Next track', 'chapterNext', () => switchTrack(1), 'audio-dock-next');
  const close = control('Close player', 'close', () => { player.pause(); state.closed = true; saveState(); syncDock(); notifyAskMedia(false); }, 'audio-close');
  dock.append(progress, title, append(node('div', 'audio-dock-controls'), prevBtn, skipControl(-15), playButton, nextBtn, close));
  let shown = '';
  dock.paint = activeChapter => {
    if (!current) return;
    progress.style.setProperty('--played', player.currentTime / current.duration);
    setPlayControl(playButton, !player.paused);
    prevBtn.disabled = !prevTrack(current);
    nextBtn.disabled = !nextTrack(current);
    const index = activeChapter !== undefined ? activeChapter : chapterIndex(current, player.currentTime);
    const parts = [current.title, current.chapters[index]?.title || ''];
    if (parts.join('\n') !== shown) {
      shown = parts.join('\n'); [name.textContent, chapter.textContent] = parts;
      dockHref = trackLink(current); title.setAttribute('aria-label', `${current.title}, open track`);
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
  if (dock.hidden === visible) dock.hidden = !visible;
  document.documentElement.toggleAttribute('data-audio-dock', visible);
}
