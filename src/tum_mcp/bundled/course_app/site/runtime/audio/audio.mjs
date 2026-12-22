import data from '../../data.mjs';
import { node, studyText, append, button, topicRow } from '../shell/dom.mjs';
import { iconGlyph, nextStep } from '../shell/navigation.mjs';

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

const shelves = [['study', 'Study Lessons'], ['exam', 'Quick Revision'], ['exercises', 'Exercises']];
function shelfName(track) {
  if (track.mode === 'study') return 'Study Lesson';
  if (track.mode === 'revision') return 'Quick Revision';
  if (track.mode === 'walkthrough') return 'Exercise Walkthrough';
  return ({ study: 'Study Lesson', exercises: 'Exercise' })[track.kind] || 'Quick Revision';
}
const partLabel = track => (track.series ? `Part ${track.series.part} of ${track.series.total}` : '');
const trackLink = track => `#audio/${encodeURIComponent(track.stem)}`;
const shelfOf = track => tracks.filter(item => item.kind === track.kind);
function seriesOf(track) {
  if (!track?.series?.key) return [];
  return tracks.filter(item => item.series?.key === track.series.key).sort((a, b) => a.series.part - b.series.part);
}
function nextTrack(track) {
  const parts = seriesOf(track);
  if (parts.length > 1) {
    const afterPart = parts.find(item => item.series.part === track.series.part + 1);
    if (afterPart) return afterPart;
  }
  const shelf = shelfOf(track);
  return shelf[shelf.indexOf(track) + 1] || null;
}
function clock(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}
const minutes = seconds => `${Math.max(1, Math.round(seconds / 60))} min`;
const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;

// Where each track stopped and which version was heard, per course; speed is shared with videos.
const stateKey = `course-app:${data.course.identity}:audio:v1`, prefsKey = 'study-space:player';
function readJson(key) { try { const value = JSON.parse(localStorage.getItem(key)); return value && typeof value === 'object' ? value : {}; } catch { return {}; } }
const state = readJson(stateKey);
state.tracks = state.tracks && typeof state.tracks === 'object' ? state.tracks : {};
function saveState() { try { localStorage.setItem(stateKey, JSON.stringify(state)); } catch { /* lasts for this page */ } }
function heard(track) { const entry = state.tracks[track.stem]; return entry && entry.revision === track.revision ? entry : null; }
function updated(track) { const entry = state.tracks[track.stem]; return Boolean(entry && entry.revision !== track.revision); }

const rates = [1, 1.25, 1.5, 1.75, 2, 0.75];
const player = new Audio(); player.preload = 'metadata';
let current = null, frame = 0, savedAt = 0, dock = null, view = null, pageTrack = null;
let lastInteractedAt = 0, pageMountedAt = 0, restoring = false, lastNotifiedSecond = -1;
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
  const dockOpen = Boolean(current && !state.closed);
  const dockFreshOverPage = Boolean(
    onTrackPage && current && current !== pageTrack && dockOpen && lastInteractedAt > pageMountedAt
  );
  // Actively playing audio (e.g. after auto-advancing to Part 2) or a freshly interacted dock
  // takes precedence over an inactive track page; explicit Read-Along selection still wins via
  // `live.selection`. Ordinary playback omits `sentenceIndex` so the server keeps exact `time_s`.
  const track = (playingCurrent || dockFreshOverPage) ? current : (onTrackPage ? pageTrack : current);
  if (!track) return null;
  const dedicated = Boolean(onTrackPage && track === pageTrack);
  if (!dedicated && !dockOpen && !playingCurrent) return null;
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
    visible: dedicated || Boolean(dock && !dock.hidden),
    interactedAt: lastInteractedAt,
  };
}
if (askableAudio) {
  loadAsk().then(({ trackMedia }) => {
    if (!askMediaRegistered) { askMediaRegistered = true; trackMedia(audioAskSnapshot); }
  }).catch(() => {});
}
let savedRate = readJson(prefsKey).rate;
addEventListener('storage', event => { if (event.key === prefsKey) savedRate = readJson(prefsKey).rate; });

function chapterIndex(track, time) {
  let index = 0;
  while (index + 1 < track.chapters.length && time >= track.chapters[index + 1].start) index++;
  return index;
}
function position(track) { return track === current ? player.currentTime : heard(track)?.time || 0; }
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
  if (track === current) {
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
  savedRate = readJson(prefsKey).rate;
  const entry = heard(track);
  player.defaultPlaybackRate = player.playbackRate = rates.includes(savedRate) ? savedRate : 1;
  // Resume a few seconds back, so the sentence the student stopped in starts again.
  const target = at !== undefined ? at : (entry && !entry.done && entry.time > 5 ? entry.time - 3 : undefined);
  if (target !== undefined) seekOnMetadata(target, restore);
  else if (restore) restoring = false;
  session(); paint(); syncDock();
  if (!restore) notifyAskMedia(true);
}
function play(track, at) {
  restoring = false;
  load(track, at);
  notifyAskMedia(true);
  player.play().catch(() => {});
}
const toggle = track => {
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
function chapterJump(step) {
  if (!current) return;
  const index = chapterIndex(current, player.currentTime);
  // Back from inside a chapter restarts it; from its first seconds, it goes to the one before.
  const target = step < 0 && player.currentTime - current.chapters[index].start > 3 ? index : index + step;
  seek(current.chapters[Math.max(0, Math.min(current.chapters.length - 1, target))]?.start || 0);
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
  navigator.mediaSession.metadata = new MediaMetadata({ title: chapter?.title || current.title, artist: data.course.title, album: current.title });
  const actions = {
    play: () => player.play().catch(() => {}), pause: () => player.pause(),
    seekbackward: () => seek(player.currentTime - 15), seekforward: () => seek(player.currentTime + 30),
    previoustrack: () => chapterJump(-1), nexttrack: () => chapterJump(1),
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
  dock?.paint(activeChapter); if (view?.root.isConnected) view.paint(activeChapter); else view = null;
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
  if (next) play(next, heard(next) && !heard(next).done ? undefined : 0); else paint();
});

function control(label, icon, handler, className = '') {
  const element = button('', handler, `audio-button ${className}`);
  element.setAttribute('aria-label', label); element.title = label; element.append(iconGlyph(icon));
  return element;
}
function skipControl(seconds) {
  const element = control(seconds < 0 ? `Back ${-seconds} seconds` : `Forward ${seconds} seconds`, seconds < 0 ? 'back' : 'ahead', () => seek(player.currentTime + seconds), 'audio-skip');
  element.append(node('span', 'audio-skip-label', String(Math.abs(seconds))));
  return element;
}
function setPlayControl(element, playing) {
  if (element.dataset.playing === String(playing)) return;
  element.dataset.playing = String(playing);
  const label = playing ? 'Pause' : 'Play';
  element.setAttribute('aria-label', label); element.title = label; element.replaceChildren(iconGlyph(playing ? 'pause' : 'play'));
}

// A seek bar split at the chapters, as on the video player; the gaps between segments map to
// the nearer chapter edge.
function seekBar(track, onSeek) {
  const bar = node('div', 'audio-seek'); bar.tabIndex = 0;
  for (const [name, value] of Object.entries({ role: 'slider', 'aria-label': 'Seek', 'aria-valuemin': 0, 'aria-valuemax': Math.round(track.duration) })) bar.setAttribute(name, value);
  const chapters = track.chapters.length ? track.chapters : [{ title: '', start: 0, end: track.duration }];
  const segments = chapters.map(chapter => {
    const segment = node('span', 'audio-segment');
    segment.style.setProperty('--a', chapter.start / track.duration); segment.style.setProperty('--b', chapter.end / track.duration);
    segment.style.flexGrow = chapter.end - chapter.start;
    return segment;
  });
  bar.append(append(node('span', 'audio-track'), ...segments));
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
  let scrubbing = false;
  bar.addEventListener('pointerdown', event => {
    if (event.button) return;
    event.preventDefault(); bar.setPointerCapture(event.pointerId); scrubbing = true; onSeek(timeAt(event.clientX));
  });
  bar.addEventListener('pointermove', event => { if (scrubbing) onSeek(timeAt(event.clientX)); });
  for (const name of ['pointerup', 'pointercancel']) bar.addEventListener(name, () => { scrubbing = false; });
  bar.addEventListener('keydown', event => {
    const now = position(track), index = chapterIndex(track, now);
    const target = { ArrowLeft: now - 5, ArrowDown: now - 5, ArrowRight: now + 5, ArrowUp: now + 5, Home: 0, End: track.duration,
      PageDown: chapters[Math.max(0, index - 1)].start, PageUp: chapters[Math.min(chapters.length - 1, index + 1)].start }[event.key];
    if (target === undefined) return;
    event.preventDefault(); event.stopPropagation(); onSeek(Math.max(0, Math.min(track.duration, target)));
  });
  let lastWhole = -1, lastChapter = -1;
  bar.paint = (now, index = chapterIndex(track, now)) => {
    bar.style.setProperty('--played', now / track.duration);
    const whole = Math.floor(now), chapter = Math.max(0, index);
    if (whole !== lastWhole || chapter !== lastChapter) {
      lastWhole = whole; lastChapter = chapter;
      bar.setAttribute('aria-valuenow', whole);
      const title = chapters[chapter]?.title;
      bar.setAttribute('aria-valuetext', `${clock(now)} of ${clock(track.duration)}${title ? `, ${title}` : ''}`);
    }
  };
  return bar;
}

// Where a chapter's teaching lives: its cheatsheet entry, pattern or exercise, or the Study passage.
function recallTarget(chapter) {
  for (const item of chapter.recall) {
    if (item.kind === 'concept' || item.kind === 'pattern') {
      const entry = (item.kind === 'concept' ? data.exam?.concepts : data.exam?.patterns)?.find(value => value.key === item.key);
      if (entry) return { href: `#exam/${item.kind === 'concept' ? 'sheet' : 'patterns'}/${entry.key}`, title: entry.title };
      continue;
    }
    if (item.kind === 'exercise') {
      const group = data.exercises?.sets.find(value => value.key === item.set), exercise = group?.exercises.find(value => value.key === item.key);
      if (exercise) return { href: `#exercises/${group.key}/${exercise.key}`, title: `${exercise.label} · ${exercise.title}` };
      continue;
    }
    const unit = data.units.find(value => value.key === item.unit), block = unit?.blocks[item.index];
    if (block?.title) return { href: `#study/${unit.key}/content/${block.key}`, title: block.title };
  }
  const unit = data.units.find(value => chapter.recall.some(item => item.unit === value.key));
  return unit ? { href: `#study/${unit.key}/content`, title: unit.title } : null;
}

function trackStatus(track) {
  if (updated(track)) return 'Updated';
  if (track === current && !player.paused) return 'Playing';
  const entry = heard(track);
  if (entry?.done) return 'Finished';
  return entry?.time > 5 ? `${minutes(track.duration - entry.time)} left` : '';
}

function libraryPage(missing) {
  const root = node('div', 'audio-workspace'), heading = node('h1', '', 'Audio');
  const header = append(node('div', 'unit-header'), node('p', 'eyebrow', data.course.title), heading);
  root.append(header);
  if (missing) root.append(node('p', 'notice', 'That track is no longer here.'));
  if (!tracks.length) {
    root.append(node('p', '', 'No audio notes have been made for this course.'));
    return { root, heading, title: 'Audio', empty: true };
  }
  const total = tracks.reduce((sum, track) => sum + track.duration, 0);
  const download = node('a', 'audio-download small'); download.href = 'audio/playlist.zip'; download.download = playlistName;
  download.append(iconGlyph('download'), node('span', '', 'Download playlist'));
  header.append(append(node('p', 'small audio-meta'), node('span', '', `${plural(tracks.length, 'track')} · ${minutes(total)}`), download));
  for (const [kind, label] of shelves) {
    const shelf = tracks.filter(track => track.kind === kind);
    if (!shelf.length) continue;
    const section = node('section', 'read-section audio-shelf'), title = node('h2', '', label);
    title.id = `audio-${kind}`; section.setAttribute('aria-labelledby', title.id);
    const all = button('', () => { const first = shelf.find(track => !heard(track)?.done) || shelf[0]; play(first); }, 'quiet audio-play-all');
    all.append(iconGlyph('play'), node('span', '', 'Play all'));
    section.append(append(node('div', 'section-heading'), title, all));
    const list = node('ul', 'topic-list');
    const rows = shelf.map(track => {
      const part = partLabel(track);
      const detail = `${part ? `${part} · ` : ''}${minutes(track.duration)} · ${plural(track.chapters.length, 'chapter')}`;
      const row = topicRow(trackLink(track), track.title, [detail], trackStatus(track));
      row.dataset.audioRow = track.stem;
      return row;
    });
    list.append(...rows); section.append(list); root.append(section);
  }
  const statuses = () => {
    for (const row of root.querySelectorAll('[data-audio-row]')) {
      const track = tracks.find(item => item.stem === row.dataset.audioRow), text = trackStatus(track);
      let status = row.querySelector('.topic-status');
      if (!text) { status?.remove(); continue; }
      if (!status) { status = node('span', 'small topic-status'); row.querySelector('a').append(status); }
      if (status.textContent !== text) status.textContent = text;
    }
  };
  view = { root, paint: statuses };
  pageTrack = null;
  notifyAskMedia(false);
  return { root, heading, title: 'Audio' };
}

function trackPage(track) {
  const controller = new AbortController();
  const root = node('div', 'audio-workspace'); root.dataset.audioTrack = track.stem;
  const heading = studyText('h1', '', track.title), header = node('div', 'unit-header');
  const download = node('a', 'audio-download small'); download.href = track.track; download.download = '';
  download.append(iconGlyph('download'), node('span', '', 'Download'));
  const eyebrowText = [shelfName(track), partLabel(track)].filter(Boolean).join(' · ');
  header.append(node('p', 'eyebrow', eyebrowText), heading,
    append(node('p', 'small audio-meta'), node('span', '', `${minutes(track.duration)} · ${plural(track.chapters.length, 'chapter')}`), download));
  if (updated(track)) header.append(node('p', 'notice', 'Updated since you last listened.'));
  const parts = seriesOf(track);
  if (parts.length > 1) {
    const nav = node('nav', 'audio-series');
    nav.setAttribute('aria-label', 'Series parts');
    for (const part of parts) {
      const link = node('a', 'audio-series-part small', `Part ${part.series.part}`);
      link.href = trackLink(part);
      link.title = part.title;
      if (part.stem === track.stem) link.setAttribute('aria-current', 'page');
      nav.append(link);
    }
    header.append(nav);
  }
  root.append(header);

  const panel = node('section', 'audio-player'); panel.setAttribute('aria-label', 'Player');
  const bar = seekBar(track, seconds => { load(track); seek(seconds); });
  const time = node('span', 'audio-time'), chapterName = node('span', 'audio-chapter-name');
  const playButton = control('Play', 'play', () => toggle(track), 'audio-main');
  const speed = button('', () => { const rate = player.playbackRate; setRate(rates[(rates.indexOf(rate) + 1) % rates.length] || 1); }, 'audio-button audio-speed');
  speed.title = 'Playback speed';
  const jump = step => () => { load(track); chapterJump(step); };
  const back = skipControl(-15), ahead = skipControl(30);
  for (const element of [back, ahead]) element.addEventListener('click', () => load(track), { capture: true });
  panel.append(bar, append(node('div', 'audio-readout'), time, chapterName),
    append(node('div', 'audio-controls'), node('span', 'audio-gap'), control('Previous chapter', 'chapterBack', jump(-1)), back, playButton, ahead,
      control('Next chapter', 'chapterNext', jump(1)), append(node('span', 'audio-gap audio-gap-end'), speed)));
  // The video player's keys, while the player has focus: Space or k, j and l, the arrows.
  panel.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey || (event.target.closest('button') && (event.key === ' ' || event.key === 'Enter'))) return;
    const action = { ' ': () => toggle(track), k: () => toggle(track), j: () => { load(track); seek(player.currentTime - 15); }, l: () => { load(track); seek(player.currentTime + 30); } }[event.key.length === 1 ? event.key.toLowerCase() : event.key];
    if (!action) return;
    event.preventDefault(); action();
  });
  root.append(panel);

  if (Array.isArray(track.concepts) && track.concepts.length) {
    const box = node('details', 'audio-concepts');
    box.append(node('summary', 'small', `Key ideas before you listen (${track.concepts.length})`));
    const list = node('dl', 'audio-concepts-list');
    for (const concept of track.concepts) {
      list.append(studyText('dt', '', concept.term), studyText('dd', 'small', concept.meaning));
    }
    box.append(list);
    root.append(box);
  }

  const chapterItems = track.chapters.map(chapter => {
    const item = node('li', 'audio-chapter');
    const go = button('', () => play(track, chapter.start), 'audio-chapter-go');
    go.append(node('span', 'audio-chapter-time', clock(chapter.start)), studyText('span', 'audio-chapter-title', chapter.title));
    item.append(go);
    const target = recallTarget(chapter);
    if (target) {
      const link = node('a', 'audio-recall small', 'Recall'); link.href = target.href;
      link.setAttribute('aria-label', `Recall: ${target.title}`); link.title = target.title;
      item.append(link);
    }
    return item;
  });
  if (chapterItems.length) root.append(append(node('section', 'read-section'), node('h2', '', 'Chapters'), append(node('ol', 'audio-chapters'), ...chapterItems)));

  savedRate = readJson(prefsKey).rate;
  const sentenceButtons = [];
  if (track.sentences.length) {
    const transcript = node('div', 'audio-transcript');
    for (const chapter of track.chapters) {
      const lines = track.sentences.filter(sentence => sentence.chapter === chapter.key);
      if (!lines.length) continue;
      const paragraph = node('p');
      for (const sentence of lines) {
        // Inline, so a sentence wraps like the text around it; Enter or Space plays from it.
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
    root.append(append(node('section', 'read-section'), node('h2', '', 'Read along'), transcript));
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
  const following = nextTrack(track);
  if (following) {
    const detail = [partLabel(following) || shelfName(following), minutes(following.duration)].join(' · ');
    root.append(nextStep({ href: trackLink(following), title: following.title, detail }));
  }

  let shownChapter = -1, shownSentence = null, shownText = '', activeSentenceIndex = -1;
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
    const now = position(track), playing = track === current && !player.paused;
    const index = track.chapters.length ? (track === current && activeChapter !== undefined ? activeChapter : chapterIndex(track, now)) : -1;
    bar.paint(now, index < 0 ? 0 : index);
    const text = `${clock(now)} / ${clock(track.duration)}`;
    if (text !== shownText) { shownText = text; time.textContent = text; }
    setPlayControl(playButton, playing);
    const rate = track === current ? player.playbackRate : savedRate || 1;
    if (speed.textContent !== `${rate}×`) { speed.textContent = `${rate}×`; speed.setAttribute('aria-label', `Speed ${rate}×`); }
    if (index !== shownChapter) {
      shownChapter = index; chapterName.textContent = track.chapters[index]?.title || '';
      chapterItems.forEach((item, position) => (position === index ? item.setAttribute('aria-current', 'true') : item.removeAttribute('aria-current')));
    }
    activeSentenceIndex = track === current && player.currentTime > 0 ? findSentence(now) : -1;
    const active = activeSentenceIndex >= 0 ? sentenceButtons[activeSentenceIndex] : null;
    if (active?.[1] !== shownSentence) {
      const previous = shownSentence, rect = previous?.getBoundingClientRect();
      // Follow along only while the student is looking at the passage being read.
      const watching = rect && rect.bottom > 0 && rect.top < innerHeight;
      previous?.removeAttribute('aria-current');
      shownSentence = active?.[1] || null;
      shownSentence?.setAttribute('aria-current', 'true');
      if (watching && shownSentence) shownSentence.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    }
  }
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
    dispose() {
      controller.abort();
      if (pageTrack === track) pageTrack = null;
      notifyAskMedia(false);
    },
  };
}

function decode(value) { try { return decodeURIComponent(value || ''); } catch { return ''; } }
export function renderAudio(hash) {
  const key = decode(hash.split('/')[1]), track = tracks.find(item => item.stem === key);
  const page = track ? trackPage(track) : libraryPage(Boolean(key));
  queueMicrotask(syncDock);
  return page;
}
export function audioOutline(currentStem = '') {
  const nav = node('nav', 'unit-list'); nav.setAttribute('aria-label', 'Audio');
  for (const track of shelves.flatMap(([kind]) => tracks.filter(item => item.kind === kind))) {
    const link = node('a', 'unit-link'); link.href = trackLink(track);
    const meta = [partLabel(track) || shelfName(track), minutes(track.duration)].join(' · ');
    link.append(node('span', 'small', meta), studyText('span', 'unit-title', track.title));
    if (track.stem === currentStem) link.setAttribute('aria-current', 'page');
    nav.append(link);
  }
  return nav;
}

// The mini player sits outside the app's page, so it keeps playing while the student moves
// between workspaces. It hides on the page of the track it is playing.
export function mountAudioDock() {
  if (dock || !tracks.length) return;
  dock = node('section', 'audio-dock'); dock.setAttribute('aria-label', 'Now playing'); dock.hidden = true;
  const progress = node('span', 'audio-dock-progress'), title = node('a', 'audio-dock-title');
  const name = node('span', 'audio-dock-name'), chapter = node('span', 'audio-dock-chapter small');
  title.append(name, chapter);
  const playButton = control('Play', 'play', () => current && toggle(current), 'audio-main');
  const close = control('Close player', 'close', () => { player.pause(); state.closed = true; saveState(); syncDock(); notifyAskMedia(false); }, 'audio-close');
  dock.append(progress, title, append(node('div', 'audio-dock-controls'), skipControl(-15), playButton, control('Next chapter', 'chapterNext', () => chapterJump(1)), close));
  let shown = '';
  dock.paint = activeChapter => {
    if (!current) return;
    progress.style.setProperty('--played', player.currentTime / current.duration);
    setPlayControl(playButton, !player.paused);
    const index = activeChapter !== undefined ? activeChapter : chapterIndex(current, player.currentTime);
    const parts = [current.title, current.chapters[index]?.title || ''];
    if (parts.join('\n') !== shown) {
      shown = parts.join('\n'); [name.textContent, chapter.textContent] = parts;
      title.href = trackLink(current); title.setAttribute('aria-label', `${current.title}, open track`);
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
  const visible = Boolean(current) && !state.closed && !document.querySelector(`[data-audio-track="${CSS.escape(current?.stem || '')}"]`);
  if (dock.hidden === visible) dock.hidden = !visible;
  document.documentElement.toggleAttribute('data-audio-dock', visible);
}
