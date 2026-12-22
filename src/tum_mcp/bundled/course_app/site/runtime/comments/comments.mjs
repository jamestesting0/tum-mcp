import { node, button, focusHeading, confirmAction, SECTION_HEADING } from '../shell/dom.mjs';
import data from '../../data.mjs';
import { iconGlyph } from '../shell/navigation.mjs';
import { selectedPassage, locatePassage, highlightPassages } from './anchors.mjs';
import { commentStore } from './comment-store.mjs';
import { commentComposer, createCommentsList } from './comment-ui.mjs';
import { commentPopover } from './comment-popover.mjs';

const touch = matchMedia('(pointer: coarse)');
let sharedStore = null, askModule = null;
const loadAsk = () => (askModule ||= import('../ask/ask.mjs'));
if (!data.hosted && !touch.matches) loadAsk().catch(() => {});

let active;
export function stopComments() { active?.abort(); highlightPassages([]); }

export function renderCommentedView(unit, view, activity, activate) {
  if (data.hosted) return { root: activity };
  active = new AbortController(); const { signal } = active;
  const root = node('div', 'commented-reading'), reading = node('div'), store = (sharedStore ||= commentStore()); reading.append(activity);
  const isExam = view === 'exam', isExercise = view === 'exercises' || isExam, isLecture = view === 'lectures', isReading = view === 'content' || view === 'explore';
  const owners = new Set(isReading || isExercise || isLecture ? [unit.key] : unit[view === 'flashcards' ? 'flashcards' : 'questions'].map(item => item.origin?.key || unit.key));
  const relevant = item => (isLecture ? item.anchor.lecture_key === unit.key : isExam ? unit.items.includes(item.anchor.item_key) : isExercise ? item.anchor.exercise_key === unit.key && item.anchor.set_key === unit.setKey : owners.has(item.anchor.unit_key)) && (item.anchor.view || 'content') === view;
  const message = node('p', 'comment-message small'); message.setAttribute('role', 'status');
  const failure = node('p', 'comment-error small'); failure.setAttribute('role', 'status');
  let showResolved = false, locations = new Map(), groups = new Map(), activeHost, selectedId, savedId;
  const removing = new Set();
  let signature, selectionTimer, syncTimer;
  const resolved = button('Resolved', () => { showResolved = !showResolved; paintList(); }, 'quiet'); resolved.hidden = true;
  const list = createCommentsList({
    revision: item => view === 'explore' ? unit.explore.find(entry => entry.key === item.anchor.item_key)?.revision : isExam ? item.anchor.item_revision : isLecture || isExercise ? unit.revision : data.units.find(owner => owner.key === item.anchor.unit_key)?.revision, locate, show,
    label: item => unit.revision ? '' : data.units.find(owner => owner.key === item.anchor.unit_key)?.title,
    edit: (item, trigger) => openComposer(item, trigger),
    status: item => mutate({ op: 'status', id: item.id, status: item.status === 'open' ? 'resolved' : 'open' }, item),
    remove: (item, trigger) => confirmAction({
      title: 'Delete comment?', message: 'The note and its resolution are removed from this course.', action: 'Delete', trigger,
      onConfirm: () => mutate({ op: 'delete', id: item.id }, item),
    }),
  });
  const content = node('div'); content.append(message, list.element);
  const popup = commentPopover(root, content, resolved, signal, opened => { if (!opened) highlightPassages(openRanges()); schedule(); });
  const bubble = button('Comment', () => {
    const chosen = selectedPassage(reading, unit);
    if (chosen) openComposer({ anchor: chosen.anchor, id: crypto.randomUUID() }, passageFocus(chosen.anchor)); hide();
  }, 'selection-comment');
  const toolbar = node('div', 'selection-toolbar'); toolbar.append(bubble);
  toolbar.hidden = true; toolbar.dataset.commentUi = '';
  toolbar.addEventListener('pointerdown', event => event.preventDefault());
  // Ask agent context: the selected passage, or the section in view when nothing is selected.
  const askContext = (found, material) => ({ anchor: found.anchor, title: found.anchor.block_title || unit.title || '', unit: unit.title || '', focus: () => passageFocus(found.anchor), material });
  // Ask accepts any selection on the page, even across sections, where Comment needs one passage.
  // The agent gets the selected text; the anchor is the first passage the selection touches, or
  // the section in view when it touches none.
  function askSelection() {
    const selection = getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount !== 1 || root.closest('[hidden]')) return null;
    const range = selection.getRangeAt(0), page = root.closest('main') || reading;
    if (!page.contains(range.commonAncestorContainer)) return null;
    const exact = selectedPassage(reading, unit);
    if (exact) return askContext(exact, selection.anchorNode?.parentElement);
    const quote = selection.toString().replace(/\s+/g, ' ').trim().slice(0, 2000);
    if (!quote) return null;
    for (const material of reading.querySelectorAll('[data-comment-target]')) {
      if (!range.intersectsNode(material)) continue;
      const part = document.createRange(); part.selectNodeContents(material);
      if (range.compareBoundaryPoints(Range.START_TO_START, part) > 0) part.setStart(range.startContainer, range.startOffset);
      if (range.compareBoundaryPoints(Range.END_TO_END, part) < 0) part.setEnd(range.endContainer, range.endOffset);
      const found = selectedPassage(reading, unit, part);
      if (found) return { ...askContext(found, material), quote };
    }
    const section = sectionInView();
    return section && { ...section, title: unit.title || section.title, quote };
  }
  let lastSectionEl = null, lastSectionContext = null;
  function sectionInView() {
    if (!root.isConnected || root.closest('[hidden]')) return null;
    let chosen = null, first = null, lastAbove = null;
    for (const material of reading.querySelectorAll('[data-comment-target]')) {
      const box = material.getBoundingClientRect();
      if (!box.height) continue;
      if (!first) first = material;
      if (box.bottom < 0) { lastAbove = material; continue; }
      if (box.top > innerHeight) continue;
      if (chosen && box.top > innerHeight * 0.3) break;
      chosen = material;
    }
    chosen ||= lastAbove || first;
    if (!chosen) { lastSectionEl = null; lastSectionContext = null; return null; }
    if (chosen === lastSectionEl && chosen.isConnected) return lastSectionContext;
    const walker = document.createTreeWalker(chosen, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(), tries = 0; text && tries < 8; text = walker.nextNode()) {
      if (!text.data.trim()) continue;
      tries++;
      const range = document.createRange(); range.selectNodeContents(text);
      const found = selectedPassage(reading, unit, range);
      if (found) {
        lastSectionEl = chosen;
        lastSectionContext = askContext(found, chosen);
        return lastSectionContext;
      }
    }
    lastSectionEl = chosen; lastSectionContext = null;
    return null;
  }
  if (!touch.matches) loadAsk().then(({ trackAsk }) => { if (!signal.aborted) trackAsk({ selection: askSelection, section: sectionInView }, signal); }).catch(() => {});
  const composer = commentComposer(root, async (draft, text) => {
    await store.change(draft.text !== undefined ? { op: 'edit', id: draft.id, text } : { op: 'create', id: draft.id, anchor: draft.anchor, text }, draft.baseline);
    getSelection()?.removeAllRanges(); savedId = draft.id; paint(); message.textContent = '';
  }, () => store.value, () => {
    const item = store.value?.comments.find(item => item.id === (savedId || selectedId)); savedId = null;
    if (item && !signal.aborted) show(item);
  });
  root.prepend(failure, reading, toolbar);
  function passageFocus(anchor) {
    return locatePassage(reading, unit, anchor)?.focus || reading.querySelector('h2, h3, .flashcard, legend');
  }
  function openComposer(value, trigger) { if (value.text === undefined) selectedId = null; popup.hide(); composer.show(value, trigger); schedule(1000); }
  function hide() { toolbar.hidden = true; }
  function selection() {
    if (!root.isConnected || root.closest('[hidden]') || composer.open) return;
    const passage = selectedPassage(reading, unit);
    if (!passage) { hide(); return; }
    const rect = passage.rect || getSelection().getRangeAt(0).getBoundingClientRect();
    // Touch screens show their own copy menu above a selection, so the toolbar goes below it.
    const above = rect.top > 60 && !touch.matches;
    toolbar.style.left = `${Math.max(12, Math.min(rect.left, innerWidth - 248))}px`;
    toolbar.style.top = `${Math.max(8, Math.min(above ? rect.top - 52 : rect.bottom + 8, innerHeight - 52))}px`;
    toolbar.hidden = false;
  }
  document.addEventListener('selectionchange', () => { clearTimeout(selectionTimer); selectionTimer = setTimeout(selection, 100); }, { signal });
  document.addEventListener('scroll', hide, { signal, capture: true, passive: true });
  reading.addEventListener('pointerup', selection, { signal });
  reading.addEventListener('study-activity-change', () => { lastSectionEl = null; lastSectionContext = null; hide(); popup.hide(); paint(); }, { signal });
  reading.addEventListener('click', event => {
    if (event.target.closest('[data-comment-ui],a,button:not(.flashcard),input,textarea,select,summary') || !getSelection()?.isCollapsed) return;
    const item = (store.value?.comments || []).find(item => relevant(item) && item.status === 'open' && [...(locate(item)?.range?.getClientRects() || [])].some(rect => event.clientX >= rect.left && event.clientX <= rect.right && event.clientY >= rect.top && event.clientY <= rect.bottom));
    if (item) { event.preventDefault(); event.stopPropagation(); show(item); }
  }, { signal, capture: true });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !composer.open && popup.open) {
      event.preventDefault();
      const menu = popup.element.querySelector('.comment-more[open]');
      if (menu) { menu.open = false; menu.querySelector('summary').focus(); } else popup.hide(true);
    }
    if (!['m', 'k'].includes(event.key.toLowerCase()) || !event.altKey || !(event.ctrlKey || event.metaKey) || composer.open) return;
    if (event.key.toLowerCase() === 'k') return;
    const chosen = selectedPassage(reading, unit);
    if (!chosen || root.closest('[hidden]')) return;
    event.preventDefault(); openComposer({ anchor: chosen.anchor, id: crypto.randomUUID() }, passageFocus(chosen.anchor)); hide();
  }, { signal });
  document.addEventListener('pointerdown', event => {
    for (const menu of popup.element.querySelectorAll('.comment-more[open]')) if (!menu.contains(event.target)) menu.open = false;
  }, { signal });
  signal.addEventListener('abort', () => { clearTimeout(selectionTimer); clearTimeout(syncTimer); }, { once: true });
  window.addEventListener('focus', () => load(), { signal });
  document.addEventListener('visibilitychange', () => { clearTimeout(syncTimer); if (!document.hidden) load(); }, { signal });
  function schedule(delay = popup.open || composer.open ? 1000 : 4000) {
    clearTimeout(syncTimer); if (!signal.aborted && !document.hidden) syncTimer = setTimeout(load, delay);
  }
  function locate(item) { return locations.get(item.id); }
  function show(item) {
    if (locate(item)?.pending && activate && view !== 'content') { const replacement = activate(item.anchor); if (replacement) reading.replaceChildren(replacement); paint(); }
    const state = [...groups.values()].find(group => group.items.some(value => value.id === item.id)); if (!state) return;
    activeHost = state.host; selectedId = item.id; showResolved = item.status === 'resolved' || !state.items.some(value => value.status === 'open');
    const found = locate(item);
    // A passage inside a closed Solution, Guide or formula panel opens with it.
    for (let panel = found?.range?.startContainer.parentElement?.closest('details:not([open])'); panel; panel = panel.parentElement?.closest('details:not([open])')) panel.open = true;
    message.textContent = found?.pending && view === 'practice' ? 'Check an answer first.' : '';
    // A passage not shown yet anchors the popup to the marker, which must then be on screen.
    const anchor = found?.range ? found.range.startContainer.parentElement : state.marker;
    const rect = (found?.range || anchor).getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > innerHeight) anchor.scrollIntoView({ block: 'center', behavior: 'instant' });
    paintList();
    popup.show(state.marker, () => locations.get(selectedId)?.range?.getBoundingClientRect() || state.marker.getBoundingClientRect());
    highlightPassages(openRanges(), found?.range ? [found.range] : []);
  }
  function openRanges() {
    return (store.value?.comments || []).filter(item => relevant(item) && item.status === 'open').map(locate).filter(item => item?.range).map(item => item.range);
  }
  async function mutate(operation, baseline) {
    try { await store.change(operation, baseline); message.textContent = ''; paint(); }
    catch (error) { if (!signal.aborted) { paint(); message.textContent = error.message || 'Save failed. Retry.'; } }
  }
  function paintList() {
    const items = groups.get(activeHost)?.items || [];
    if (!items.length) { popup.hide(); return; }
    if (!items.some(item => item.status === 'open')) showResolved = true;
    resolved.hidden = !items.some(item => item.status === 'resolved'); resolved.setAttribute('aria-pressed', String(showResolved));
    if (list.update(items.filter(item => showResolved || item.status === 'open')) && popup.open) popup.element.focus({ preventScroll: true });
    popup.position();
  }
  function hostFor(item) {
    if (view === 'explore') {
      const entry = reading.querySelector(`[data-explore-key="${CSS.escape(item.anchor.item_key)}"]`);
      return locate(item)?.section?.querySelector(SECTION_HEADING) || entry?.querySelector('h2') || reading.querySelector('.explore-reading');
    }
    if (isLecture) {
      const section = [...reading.querySelectorAll('[data-lecture-section]')].find(section => section.dataset.lectureSection === item.anchor.section_key);
      return section?.querySelector('h2,h3,.lecture-note-text');
    }
    if (isExercise) {
      const owner = locate(item)?.section?.closest('.read-section, .exercise-step, .exam-entry, .exam-section');
      return owner?.querySelector(SECTION_HEADING) || reading.querySelector('h1');
    }
    if (view !== 'content') {
      const current = reading.querySelector('[data-comment-target]');
      return current?.dataset.unitKey === item.anchor.unit_key && current.dataset.itemKey === item.anchor.item_key ? reading.querySelector('.recall-meta > div') : null;
    }
    const sections = [...reading.querySelectorAll('[data-block-index]')];
    const matching = sections.filter(section => (unit.blocks[Number(section.dataset.blockIndex)].title || unit.title) === item.anchor.block_title);
    const section = locate(item)?.section || (matching.length === 1 ? matching[0] : null);
    return section?.querySelector(SECTION_HEADING) || section;
  }
  function paint() {
    if (signal.aborted) return;
    const items = (store.value?.comments || []).filter(relevant); signature = JSON.stringify(items);
    const indexes = new Map(); locations = new Map(items.map(item => [item.id, locatePassage(reading, unit, item.anchor, indexes)]));
    // A comment whose passage text is gone from its field is stale: it is deleted, not left as
    // "Passage unavailable".
    const gone = items.filter(item => locations.get(item.id)?.gone && !removing.has(item.id));
    for (const item of gone) { locations.set(item.id, null); removing.add(item.id); }
    if (gone.length) queueMicrotask(async () => { for (const item of gone) await mutate({ op: 'delete', id: item.id }, item); });
    const next = new Map();
    for (const item of items) {
      const host = hostFor(item); if (!host) continue;
      if (!next.has(host)) next.set(host, { host, items: [] }); next.get(host).items.push(item);
    }
    for (const [host, state] of next) {
      const previous = groups.get(host); state.marker = previous?.marker;
      if (!state.marker) {
        state.marker = button('', () => {
          const current = groups.get(host), item = current?.items.find(item => item.status === 'open' && locate(item)?.range) || current?.items.find(item => item.status === 'open') || current?.items[0];
          if (item) show(item);
        }, 'comment-marker');
        state.marker.dataset.commentUi = ''; state.marker.setAttribute('aria-haspopup', 'dialog');
        state.marker.setAttribute('aria-controls', popup.element.id); state.marker.setAttribute('aria-expanded', 'false');
        const face = node('span', 'comment-marker-face'); face.append(iconGlyph('comment'), node('span', 'comment-count')); state.marker.append(face);
        // Markers sit beside the heading, never inside it, so headings keep their own text.
        if (host.localName === 'h1') host.append(state.marker);
        else if (isReading || isExercise || isLecture) host.after(state.marker);
        else { host.classList.add('comment-position'); host.firstElementChild.after(state.marker); }
      }
      // The marker counts every comment; its colour says whether any is still open.
      const count = state.items.filter(item => item.status === 'open').length, total = state.items.length;
      state.marker.dataset.openCount = String(count); state.marker.dataset.count = String(total);
      const label = `${total} ${total === 1 ? 'comment' : 'comments'}${count && count < total ? ` (${count} open)` : count ? '' : ' (resolved)'} on ${isLecture ? 'this section' : isExam || view === 'explore' ? 'this passage' : isExercise ? 'this exercise' : view === 'content' ? state.items[0].anchor.block_title : view === 'flashcards' ? 'this card' : 'this question'}`;
      state.marker.setAttribute('aria-label', label); state.marker.title = label;
      const number = state.marker.querySelector('.comment-count'); if (number.textContent !== state.marker.dataset.count) number.textContent = state.marker.dataset.count;
    }
    for (const [host, state] of groups) if (!next.has(host)) { if (state.marker.contains(document.activeElement)) focusHeading(host); state.marker.remove(); }
    groups = next; paintList();
    const selected = locations.get(selectedId)?.range;
    highlightPassages(openRanges(), popup.open && selected ? [selected] : []);
  }
  let lastSeenDoc = null;
  async function load() {
    if (signal.aborted || document.hidden) return;
    try {
      const value = await store.load(); if (signal.aborted) return;
      if (value !== lastSeenDoc) {
        lastSeenDoc = value;
        composer.sync(value);
        if (signature !== JSON.stringify(value.comments.filter(relevant))) paint();
      }
      failure.textContent = '';
    } catch (error) { if (!signal.aborted) failure.textContent = error.message || 'Comments unavailable.'; }
    finally { schedule(); }
  }
  load(); return { root };
}
