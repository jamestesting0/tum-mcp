import data from '../../data.mjs';
import { pinMedia, setRoute, node, studyText, append, button } from '../shell/dom.mjs';
import { cycleIndex, iconGlyph } from '../shell/navigation.mjs';

// The local preview builds the index on request; a published site carries it as a file. It loads
// beside the app rather than holding it back, so a busy server only delays the video panel.
let videos = null;
let index = null;
// Ask edits and Undo replace data without reloading the document.
addEventListener('course-data', () => { videos = null; index = null; }, { capture: true });
const askableVideo = !data.hosted && !matchMedia('(pointer: coarse)').matches;
let askModule = null;
const loadAsk = () => (askModule ||= import('../ask/ask.mjs'));
function loadIndex() {
  if (!index) {
    const options = { signal: AbortSignal.timeout(30000) };
    if (!data.hosted) options.cache = 'no-store';
    const request = fetch('videos/index.json', options)
      .then(response => (response.ok ? response.json() : {}))
      .catch(() => ({}))
      .then(value => {
        const result = { videos: value?.videos || {}, exercises: value?.exercises || {}, patterns: value?.patterns || {} };
        for (const group of Object.values(result)) {
          for (const entry of Object.values(group)) (entry.series || [entry]).forEach(pinMedia);
        }
        if (index === request) videos = result;
        return result;
      });
    index = request;
  }
  return index;
}

function clock(seconds) {
  // Floor like media players and the generated README, so the same time reads the same.
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

// The panel when the index is known; until then a placeholder that becomes the panel, or goes.
export function videoPanel(unit, signal) {
  if (signal?.aborted) return null;
  if (videos) return panel(unit, signal);
  const slot = node('div', 'video-slot');
  loadIndex().then(() => {
    if (signal?.aborted || !slot.isConnected) return;
    const made = panel(unit, signal);
    if (made) slot.replaceWith(made); else slot.remove();
  });
  return slot;
}

function panel(unit, signal) {
  const entry = videos.videos[unit.key];
  if (!entry) return null;
  if (!entry.series) return player(entry, unit, 'Video explainer', { signal }).section;
  return seriesPanel(entry.series, unit, signal);
}

function seriesPanel(parts, unit, signal) {
  const series = node('section', 'video-series');
  const heading = node('h2', '', 'Video explainers');
  heading.id = `video-${unit.key}`;
  series.setAttribute('aria-labelledby', heading.id);
  const duration = parts.reduce((total, part) => total + part.duration, 0);
  series.append(append(node('div', 'section-heading'), heading,
    node('span', 'small video-length', `${parts.length} videos · ${clock(duration)} total`)));
  const tabs = node('div', 'video-tabs');
  tabs.setAttribute('role', 'tablist');
  tabs.setAttribute('aria-label', 'Video parts');
  series.append(tabs);
  const orientationObserver = new ResizeObserver(() => {
    const orientation = getComputedStyle(tabs).getPropertyValue('--video-tab-orientation').trim();
    if (orientation !== tabs.getAttribute('aria-orientation')) tabs.setAttribute('aria-orientation', orientation);
  });
  orientationObserver.observe(tabs);
  signal?.addEventListener('abort', () => orientationObserver.disconnect(), { once: true });

  let active;
  const items = parts.map((part, index) => {
    const id = `${heading.id}-part-${part.part}`;
    const tab = button('', () => {
      setTabStop(index);
      tab.focus({ preventScroll: true });
      activate(index);
    }, 'video-tab');
    tab.id = `${id}-tab`;
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', id);
    tab.setAttribute('aria-selected', 'false');
    tab.setAttribute('aria-label', `Part ${part.part}: ${part.title}, ${clock(part.duration)}`);
    const title = node('span', 'video-tab-title', part.title);
    title.lang = part.language;
    tab.append(node('span', 'small video-part', String(part.part)), title,
      node('span', 'small video-tab-time', clock(part.duration)));
    tabs.append(tab);

    const pane = node('div');
    pane.id = id;
    pane.hidden = true;
    pane.setAttribute('role', 'tabpanel');
    pane.setAttribute('aria-labelledby', tab.id);
    series.append(pane);
    return { part, tab, pane, note: null };
  });

  function setTabStop(index) {
    items.forEach(({ tab }, position) => { tab.tabIndex = position === index ? 0 : -1; });
  }
  function activate(index) {
    const next = items[index];
    if (active === next) return;
    const switched = Boolean(active);
    if (active) {
      active.note.video.pause();
      active.tab.setAttribute('aria-selected', 'false');
      active.pane.hidden = true;
    }
    active = next;
    active.tab.setAttribute('aria-selected', 'true');
    active.pane.hidden = false;
    if (!active.note) {
      active.note = player(active.part, unit, `Part ${active.part.part}`, { series: true, partCount: parts.length, signal });
      active.pane.append(active.note.section);
    } else active.note.syncPreferences();
    if (switched) active.note.touch?.();
  }
  tabs.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const index = items.findIndex(({ tab }) => tab === event.target);
    if (index < 0) return;
    const vertical = tabs.getAttribute('aria-orientation') === 'vertical';
    const previous = cycleIndex(index - 1, items.length), following = cycleIndex(index + 1, items.length);
    const next = { ArrowLeft: previous, ArrowRight: following,
      ArrowUp: vertical ? previous : undefined, ArrowDown: vertical ? following : undefined,
      Home: 0, End: items.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    event.stopPropagation();
    setTabStop(next);
    items[next].tab.focus();
  });
  tabs.addEventListener('focusout', event => {
    if (!tabs.contains(event.relatedTarget)) setTabStop(items.indexOf(active));
  });
  setTabStop(0);
  activate(0);
  return series;
}

// An Exam pattern's walkthrough; a changed pattern is reported by the index as sourceStale.
export function patternVideo(pattern, signal) {
  if (signal?.aborted) return node('div', 'video-slot');
  const made = () => {
    const entry = videos.patterns[pattern.key];
    return entry ? player(entry, { ...pattern, revision: entry.madeForRevision }, 'Video walkthrough', { signal }).section : null;
  };
  if (videos) return made() || node('div', 'video-slot');
  const slot = node('div', 'video-slot');
  loadIndex().then(() => {
    if (signal?.aborted || !slot.isConnected) return;
    const panel = made();
    if (panel) slot.replaceWith(panel); else slot.remove();
  });
  return slot;
}

// A walkthrough is mounted only inside an opened Solution, never into the Exam caller.
export function exerciseVideo(exercise, identity, solution = null, signal = undefined) {
  const slot = node('div', 'video-slot');
  // Inside an opened Solution the video joins its panel; on its own it gets a panel of its own.
  if (solution) (solution.querySelector(':scope > .disclosure-panel') || solution).append(slot);
  loadIndex().then(() => {
    if (signal?.aborted) return;
    const entry = videos.exercises[identity];
    if (!entry) { slot.remove(); return; }
    const details = solution || node('details', 'disclosure exercise-disclosure');
    if (!solution) {
      const summary = node('summary', '', 'Video solution (all parts)');
      summary.dataset.contentsEntry = '';
      details.append(summary);
      slot.append(details);
    }
    let made = null;
    function toggle() {
      if (signal?.aborted) return;
      if (details.open && !made) {
        made = player(entry, { ...exercise, revision: exercise.videoRevision }, solution ? 'Video solution' : null, { signal }).section;
        if (solution) slot.append(made); else details.append(append(node('div', 'disclosure-panel'), made));
      } else if (!details.open && made) made.querySelector('video')?.pause();
      if (askableVideo) loadAsk().then(({ notifyMedia }) => { if (!signal?.aborted) notifyMedia(false); }).catch(() => {});
    }
    details.addEventListener('toggle', toggle, { signal });
    toggle();
  });
  return slot;
}

export async function replayVideo(change) {
  index = null;
  const entries = Object.values(await loadIndex()).flatMap(group => Object.values(group)).flatMap(entry => entry.series || [entry]);
  const fresh = entries.find(entry => entry.stem === change.stem && entry.mediaRevision === change.revision);
  if (!fresh) throw new Error('This video changed again. Open the latest recording.');
  const visible = [...document.querySelectorAll('.video-note')].find(section =>
    section.dataset.videoStem === change.stem && section.getClientRects().length);
  if (!visible) throw new Error('Open the video to replay the change.');
  await visible.replay(fresh, change.at);
}

function player(entry, item, title, { series = false, partCount = 0, signal } = {}, note = {}) {
  const section = node('section', 'video-note');
  if (title && !series) {
    const heading = node('h2', '', title);
    heading.id = `video-${item.key}`;
    section.setAttribute('aria-labelledby', heading.id);
    section.append(append(node('div', 'section-heading'), heading, node('span', 'small video-length', clock(entry.duration))));
  }
  if (entry.sourceStale || (entry.madeForRevision !== item.revision && entry.compatibleRevision !== item.revision)) {
    section.append(node('p', 'notice', 'This video was made for an earlier version; the text is current.'));
  }
  const ideas = keyIdeas(entry, series);
  const video = node('video');
  Object.assign(video, { preload: 'none', playsInline: true, poster: entry.poster });
  video.setAttribute('aria-label', `${title || 'Video solution'}: ${entry.title}`);
  const source = node('source'); source.src = entry.track; source.type = 'video/mp4';
  const track = node('track');
  Object.assign(track, { kind: 'captions', src: entry.captions, srclang: entry.language, label: 'Captions' });
  video.append(source, track);
  const transcript = node('a', 'video-transcript', 'Transcript'); transcript.href = entry.transcript;
  const partLabel = series && entry.part && partCount > 1 ? `Part ${entry.part} of ${partCount}` : '';
  const { root, error, syncPreferences, touch } = controlled(video, source, track, entry, signal, partLabel);
  const previewNote = !entry.narrated ? node('p', 'small video-preview-note', 'Synthetic preview without narration') : null;
  const utility = node('div', 'video-utility');
  if (ideas) {
    utility.classList.add('has-ideas');
    utility.append(ideas, append(node('div', 'video-actions'), transcript));
  } else {
    utility.append(append(node('div', 'video-utility-bar'), ...(previewNote ? [previewNote] : []), transcript));
  }
  section.append(root, error, utility, ...(ideas && previewNote ? [previewNote] : []));
  Object.assign(note, { section, video, syncPreferences, touch });
  section.dataset.videoStem = entry.stem || '';
  section.replay = async (fresh, at) => {
    const next = player(fresh, item, title, { series, partCount, signal }, note);
    next.video.volume = video.volume;
    next.video.muted = video.muted;
    next.video.currentTime = at;
    video.pause();
    section.replaceWith(next.section);
    next.touch();
    await next.video.play();
  };
  return note;
}

// Pre-training: the names and meanings of the concepts the video relies on, rendered as a
// borderless editorial glossary below the player, each linked to where Lessons teaches it.
function keyIdeas(entry, series) {
  if (!entry.concepts?.length) return null;
  const count = entry.concepts.length;
  const details = node('details', 'video-ideas');
  details.open = !series;
  const summary = append(
    node('summary', 'video-ideas-toggle'),
    node('span', 'video-ideas-label', 'Key ideas'),
    node('span', 'small video-ideas-count', `· ${count} ${count === 1 ? 'concept' : 'concepts'}`),
  );
  const list = node('dl', 'video-ideas-list');
  for (const idea of entry.concepts) {
    const row = node('div', 'video-idea-row');
    const term = studyText('dt', 'video-idea-term', idea.term);
    if (idea.kind === 'recall' || idea.kind === 'new') {
      term.append(node('span', 'video-idea-kind', idea.kind === 'recall' ? 'Recall' : 'Introduced'));
    }
    const meaning = studyText('dd', 'video-idea-meaning', idea.meaning);
    row.append(term, meaning);
    if (idea.unit) {
      const link = node('a', 'video-idea-link');
      setRoute(link, `#lessons/${idea.unit}/content${idea.block ? `/${idea.block}` : ''}`);
      link.append(node('span', '', 'Lesson'), iconGlyph('external'));
      link.setAttribute('aria-label', `${idea.kind === 'recall' ? 'Recall in Lessons' : 'Read in Lessons'}: ${idea.term}`);
      row.append(link);
    }
    list.append(row);
  }
  return append(details, summary, list);
}

const rates = [1, 1.25, 1.5, 1.75, 2, 0.75], prefsKey = 'study-space:player';
function prefs() { try { return JSON.parse(localStorage.getItem(prefsKey)) || {}; } catch { return {}; } }
function remember(change) { try { localStorage.setItem(prefsKey, JSON.stringify({ ...prefs(), ...change })); } catch { /* lasts for this page */ } }
function control(label, icon, handler, className) {
  const element = button('', handler, `player-button ${className}`);
  element.setAttribute('aria-label', label); element.append(iconGlyph(icon));
  return element;
}
function setControl(element, label, icon) { element.setAttribute('aria-label', label); element.replaceChildren(iconGlyph(icon)); }

// A minimal player: the picture, a seek bar split at the chapters and one row of controls that fades
// while the video plays. Captions are drawn by the app so they rise above the controls.
function controlled(video, source, track, entry, signal, partLabel = '') {
  const root = node('div', 'player'); root.tabIndex = -1;
  const length = () => (video.duration > 0 && Number.isFinite(video.duration) ? video.duration : entry.duration);
  // A video without chapters plays as one whole segment.
  const chapters = (entry.chapters.length ? entry.chapters : [{ title: '', start: 0 }]).map((chapter, index, all) => ({ title: chapter.title, start: index ? chapter.start : 0, end: all[index + 1]?.start ?? entry.duration }));
  const titled = chapters.length > 1;
  const at = time => { let index = 0; while (index + 1 < chapters.length && time >= chapters[index + 1].start) index++; return index; };

  const seek = node('div', 'player-seek');
  Object.entries({ role: 'slider', 'aria-label': 'Seek', 'aria-valuemin': 0, 'aria-valuemax': Math.round(entry.duration) }).forEach(([name, value]) => seek.setAttribute(name, value));
  seek.tabIndex = 0;
  const segments = chapters.map(chapter => {
    const segment = node('span', 'player-segment');
    segment.style.setProperty('--a', chapter.start / entry.duration); segment.style.setProperty('--b', chapter.end / entry.duration);
    segment.style.flexGrow = chapter.end - chapter.start;
    return segment;
  });
  const thumb = node('span', 'player-thumb'), tipTitle = node('span', 'player-tip-title'), tipTime = node('span', 'player-tip-time');
  const tip = append(node('span', 'player-tip'), tipTitle, tipTime);
  seek.append(append(node('span', 'player-track'), ...segments), thumb, tip);

  const error = node('p', 'notice video-error', 'This video couldn’t load. Try Play again or open its transcript.');
  error.hidden = true;
  error.setAttribute('role', 'status');
  const events = { signal };
  function showError() {
    video.pause();
    delete root.dataset.waiting;
    delete root.dataset.playing;
    setControl(play, 'Play', 'play');
    error.hidden = false;
  }
  function toggle() {
    if (!error.hidden) { error.hidden = true; video.load(); }
    else if (!video.paused) { video.pause(); return; }
    video.play().catch(reason => {
      if (!signal?.aborted && (video.error || reason.name === 'NotSupportedError')) showError();
    });
  }
  const play = control('Play', 'play', toggle, 'player-play'), big = control('Play', 'play', toggle, 'player-big');
  const mute = control('Mute', 'volume', () => { video.muted = !video.muted; }, 'player-mute');
  const time = node('span', 'player-time'), current = node('span', 'player-chapter');
  const speed = button('', () => setRate(rates[(rates.indexOf(video.playbackRate) + 1) % rates.length], true), 'player-button player-speed');
  const captionsButton = control('Captions', 'captions', () => setCaptions(!captions, true), 'player-captions');
  const full = control('Full screen', 'expand', fullscreen, 'player-full');
  const caption = node('div', 'player-caption'), spinner = node('div', 'player-spinner');
  caption.setAttribute('aria-hidden', 'true');
  root.append(video, caption, spinner, big, append(node('div', 'player-controls'), seek,
    append(node('div', 'player-bar'), play, mute, time, current, node('span', 'player-gap'), speed, captionsButton, full)));

  // Segment geometry, for the thumb and for mapping a pointer to a time across the gaps.
  let geometry = [];
  const observer = new ResizeObserver(() => {
    geometry = segments.map(segment => [segment.offsetLeft, segment.offsetWidth]);
    paint();
  });
  observer.observe(seek);
  function timeAt(clientX) {
    const x = clientX - seek.getBoundingClientRect().left;
    for (const [index, [left, width]] of geometry.entries()) {
      const next = geometry[index + 1];
      if (!next || x < left + width + (next[0] - left - width) / 2) {
        if (width <= 0) return 0;
        const { start, end } = chapters[index];
        return start + Math.min(1, Math.max(0, (x - left) / width)) * (end - start);
      }
    }
    return 0;
  }
  function xAt(time) {
    const index = at(time), [left, width] = geometry[index] || [0, 0], { start, end } = chapters[index];
    return left + width * Math.min(1, Math.max(0, (time - start) / (end - start)));
  }

  let scrubbing = false, scrubTime = 0, shown = '', chapter = -1, frame = 0, pendingSeek = 0, idle = 0, captions = false, hovered = -1;
  let interactedAt = 0, lastNotifiedSecond = -1;
  const notifyAsk = (interacted = false) => {
    if (signal?.aborted || !entry.stem || !askableVideo) return;
    if (interacted) interactedAt = performance.now();
    loadAsk().then(({ notifyMedia }) => { if (!signal?.aborted) notifyMedia(interacted); }).catch(() => {});
  };
  if (askableVideo && entry.stem) {
    const snapshot = () => {
      if (!root.isConnected || root.closest('[hidden]') || root.closest('details:not([open])')) return null;
      const rect = root.getBoundingClientRect();
      const visible = rect.height > 0 && rect.bottom > 0 && rect.top < innerHeight;
      const now = scrubbing ? scrubTime : (Number.isFinite(video.currentTime) ? video.currentTime : 0);
      const playing = !video.paused && !video.ended;
      const ch = titled ? chapters[at(now)] : null;
      return {
        kind: 'video',
        stem: entry.stem, revision: entry.mediaRevision,
        title: entry.title,
        partLabel,
        chapter: ch?.title || '',
        time: now,
        duration: length(),
        paused: !playing,
        playing,
        dedicated: false,
        visible,
        interactedAt,
      };
    };
    loadAsk().then(({ trackMedia }) => { if (!signal?.aborted) trackMedia(snapshot, signal, video); }).catch(() => {});
  }
  function paint() {
    const now = scrubbing ? scrubTime : video.currentTime, total = length();
    seek.style.setProperty('--played', now / entry.duration);
    thumb.style.transform = `translateX(${xAt(now)}px)`;
    const text = `${clock(now)} / ${clock(total)}`;
    if (text !== shown) {
      shown = text; time.textContent = text;
      seek.setAttribute('aria-valuenow', Math.floor(now));
      seek.setAttribute('aria-valuetext', `${clock(now)} of ${clock(total)}${titled ? `, ${chapters[at(now)].title}` : ''}`);
      const whole = Math.floor(now);
      if (!video.paused && whole !== lastNotifiedSecond) {
        lastNotifiedSecond = whole;
        notifyAsk(false);
      }
    }
    if (at(now) !== chapter) {
      chapter = at(now);
      if (titled) current.textContent = chapters[chapter].title;
    }
  }
  function loop() {
    frame = 0;
    if (video.paused || 'idle' in root.dataset) return;
    paint();
    frame = requestAnimationFrame(loop);
  }
  function seekTo(seconds) { video.currentTime = Math.max(0, Math.min(length(), seconds)); paint(); notifyAsk(true); }
  function setIdle() {
    if (video.paused || scrubbing) return;
    root.dataset.idle = '';
    cancelAnimationFrame(frame); frame = 0;
  }
  function wake() {
    delete root.dataset.idle; clearTimeout(idle);
    if (!video.paused && !frame) { paint(); frame = requestAnimationFrame(loop); }
    idle = setTimeout(setIdle, 2500);
  }
  function setRate(rate, save) {
    video.defaultPlaybackRate = video.playbackRate = rate;
    speed.textContent = `${rate}×`; speed.setAttribute('aria-label', `Speed ${rate}×`);
    if (save) remember({ rate });
  }
  function showCues() { caption.replaceChildren(...[...(track.track.activeCues || [])].map(cue => append(node('span'), cue.getCueAsHTML()))); }
  function setCaptions(on, save) {
    captions = on; track.track.mode = on ? 'hidden' : 'disabled';
    captionsButton.setAttribute('aria-pressed', String(on));
    if (on) showCues(); else caption.replaceChildren();
    if (save) remember({ captions: on });
  }
  function fullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (root.requestFullscreen) root.requestFullscreen().catch(() => {});
    else video.webkitEnterFullscreen?.();
  }

  video.addEventListener('play', () => {
    root.dataset.started = ''; root.dataset.playing = ''; setControl(play, 'Pause', 'pause');
    wake();
    notifyAsk(true);
    if (!frame) frame = requestAnimationFrame(loop);
  }, events);
  video.addEventListener('pause', () => {
    delete root.dataset.playing; delete root.dataset.waiting; setControl(play, 'Play', 'play'); wake(); paint();
    if (!signal?.aborted && !video.ended && !root.closest('[hidden], details:not([open])') && ('started' in root.dataset || video.currentTime > 0)) notifyAsk(true);
  }, events);
  for (const name of ['timeupdate', 'seeked', 'durationchange']) video.addEventListener(name, () => {
    if (video.paused || 'idle' in root.dataset) paint();
    if (name === 'seeked' && !signal?.aborted && (video.currentTime > 0 || 'started' in root.dataset)) notifyAsk(true);
  }, events);
  video.addEventListener('waiting', () => { root.dataset.waiting = ''; }, events);
  for (const name of ['playing', 'canplay', 'seeked']) video.addEventListener(name, () => { delete root.dataset.waiting; }, events);
  source.addEventListener('error', showError, events);
  video.addEventListener('error', showError, events);
  video.addEventListener('progress', () => {
    const ranges = video.buffered;
    for (let index = 0; index < ranges.length; index++) {
      if (ranges.start(index) <= video.currentTime + 0.5 && video.currentTime <= ranges.end(index)) seek.style.setProperty('--buffered', ranges.end(index) / entry.duration);
    }
  }, events);
  video.addEventListener('volumechange', () => setControl(mute, video.muted ? 'Unmute' : 'Mute', video.muted ? 'muted' : 'volume'), events);
  track.track.addEventListener('cuechange', () => { if (captions) showCues(); }, events);
  root.addEventListener('fullscreenchange', () => {
    const on = document.fullscreenElement === root;
    setControl(full, on ? 'Exit full screen' : 'Full screen', on ? 'shrink' : 'expand');
    if (on) root.focus({ preventScroll: true });
  });

  // Space should play after a pointer click, not press the last control again.
  // Keep native button activation when the viewer navigates with Tab.
  root.addEventListener('click', event => {
    if (event.detail && (event.target === video || event.target.closest('button'))) root.focus({ preventScroll: true });
  }, true);

  // A mouse click plays or pauses; a tap first shows the controls, as on a phone's own player.
  let pointer = 'mouse';
  root.addEventListener('pointerdown', event => { pointer = event.pointerType; }, true);
  root.addEventListener('pointermove', event => { if (event.pointerType === 'mouse') wake(); });
  root.addEventListener('pointerleave', setIdle);
  video.addEventListener('click', () => {
    if (pointer === 'mouse' || video.paused) toggle();
    else if ('idle' in root.dataset) wake();
    else setIdle();
  });
  video.addEventListener('dblclick', () => { if (pointer === 'mouse') fullscreen(); });

  function hover(seconds) {
    tipTitle.textContent = titled ? chapters[at(seconds)].title : ''; tipTime.textContent = clock(seconds);
    const half = tip.offsetWidth / 2, width = seek.clientWidth;
    tip.style.transform = `translateX(${Math.min(width - half, Math.max(half, xAt(seconds))) - half}px)`;
    seek.dataset.hover = '';
    if (at(seconds) !== hovered) { hovered = at(seconds); segments.forEach((segment, index) => segment.classList.toggle('hovered', index === hovered)); }
  }
  function unhover() { delete seek.dataset.hover; hovered = -1; segments.forEach(segment => segment.classList.remove('hovered')); }
  function scrubTo(seconds) {
    scrubTime = seconds; paint();
    if (!pendingSeek) pendingSeek = requestAnimationFrame(() => { pendingSeek = 0; if (scrubbing) video.currentTime = scrubTime; });
  }
  seek.addEventListener('pointerdown', event => {
    if (event.button) return;
    event.preventDefault(); seek.setPointerCapture(event.pointerId);
    scrubbing = true; root.dataset.scrubbing = ''; wake(); hover(timeAt(event.clientX)); scrubTo(timeAt(event.clientX));
  });
  seek.addEventListener('pointermove', event => {
    if (scrubbing) { hover(timeAt(event.clientX)); scrubTo(timeAt(event.clientX)); } else if (event.pointerType === 'mouse') hover(timeAt(event.clientX));
  });
  const release = event => {
    if (!scrubbing) return;
    scrubbing = false; delete root.dataset.scrubbing; seekTo(scrubTime); wake();
    if (event.pointerType !== 'mouse') unhover();
  };
  seek.addEventListener('pointerup', release, events); seek.addEventListener('pointercancel', release, events);
  seek.addEventListener('pointerleave', () => { if (!scrubbing) unhover(); });
  seek.addEventListener('keydown', event => {
    const now = video.currentTime, index = at(now), back = now - chapters[index].start < 2 ? Math.max(0, index - 1) : index;
    const target = { ArrowLeft: now - 5, ArrowDown: now - 5, ArrowRight: now + 5, ArrowUp: now + 5, Home: 0, End: length(),
      PageDown: chapters[back].start, PageUp: chapters[Math.min(chapters.length - 1, index + 1)].start }[event.key];
    if (target === undefined) return;
    event.preventDefault(); event.stopPropagation(); seekTo(target); wake();
  });
  // YouTube's keys, while the player has focus: k or Space, j and l, the arrows, f, m and c.
  root.addEventListener('keydown', event => {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === 'Escape' && document.fullscreenElement === root) {
      event.preventDefault(); document.exitFullscreen(); return;
    }
    if (event.target.closest('button') && (event.key === ' ' || event.key === 'Enter')) return;
    const action = { ' ': toggle, k: toggle, j: () => seekTo(video.currentTime - 10), l: () => seekTo(video.currentTime + 10),
      ArrowLeft: () => seekTo(video.currentTime - 5), ArrowRight: () => seekTo(video.currentTime + 5),
      f: fullscreen, m: () => { video.muted = !video.muted; }, c: () => setCaptions(!captions, true) }[event.key.length === 1 ? event.key.toLowerCase() : event.key];
    if (!action) return;
    event.preventDefault();
    if (event.repeat && (action === toggle || action === fullscreen)) return;
    action(); wake();
  });

  signal?.addEventListener('abort', () => {
    observer.disconnect();
    cancelAnimationFrame(frame);
    cancelAnimationFrame(pendingSeek);
    clearTimeout(idle);
    video.pause();
    video.removeAttribute('poster');
    video.replaceChildren();
    video.load();
  }, { once: true });

  function syncPreferences() {
    const saved = prefs();
    setRate(rates.includes(saved.rate) ? saved.rate : 1, false);
    setCaptions(saved.captions === true, false);
  }
  syncPreferences();
  paint();
  return { root, error, syncPreferences, touch: () => notifyAsk(true) };
}
