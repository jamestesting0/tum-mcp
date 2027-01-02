// Ask attaches authored objects. Comment selectors describe literal passages and need
// neither a synthetic Range nor a text node for a diagram to be askable.
import data from '../../data.mjs';
import { plainText } from '../shell/dom.mjs';

const owners = '[data-ask-overview], [data-comment-target], [data-ask-concept], [data-lecture-section], [data-ask-paper], [data-ask-example], .exam-parts > li, .reading-material [data-block-index]';
const ignored = '.ask-panel, .ask-launch, .source-note, [data-comment-ui], .citation-panel, .audio-dock, .audio-player, .player, .visually-hidden, [hidden], [inert], .card-face[aria-hidden="true"]';
const find = (items, key) => items?.find(item => item.key === key);
const short = text => Array.from(text || '').slice(0, 200).join('');
export const route = () => short(location.hash.slice(1));
export const reference = () => document.querySelector('dialog.question-review[open], dialog.reference-panel[open]:not(.ask-panel)');
const pane = () => reference() || document.querySelector('.exam-map.expanded') || document.querySelector('main');
const visible = el => el.isConnected && !el.closest(ignored) && el.getClientRects().length > 0;

function owner(element) {
  const part = element.closest('.step-body, .practice-question, .flashcard-activity, .exam-guided-step, .exam-drill-item, .exam-question, .exercise-workspace');
  const material = element.closest('[data-comment-target]');
  if (material && (!part || part.contains(material))) return material;
  if (part?.matches('.flashcard-activity')) return part.querySelector('.card-face:not([aria-hidden="true"]) [data-comment-target]');
  return part?.querySelector('[data-comment-target]') || material;
}

// The editor contributes only its position. Never attach a student's buffer or free response.
function filePosition(element, view) {
  const file = element.closest('[data-ask-file]')?.dataset.askFile;
  if (!file) return;
  view.file = file;
  if (element.matches('textarea')) {
    const line = offset => element.value.slice(0, offset).split('\n').length;
    view.first = line(element.selectionStart);
    view.last = line(element.selectionEnd);
  } else if (element.closest('[data-line]')) {
    view.first = view.last = Number(element.closest('[data-line]').dataset.line);
  }
}

export function targetAt(element) {
  if (!element || !visible(element)) return null;
  const material = owner(element);
  const d = material?.dataset || {};
  const view = { route: route() };
  const checked = element.closest('.practice-question[data-checked]');
  if (checked) view.correct = checked.dataset.correct === 'true';
  const group = element.closest('fieldset, .step-body, .exam-guided-step, .practice-question, .exam-drill-item, .exam-parts > li, .exam-question');
  const answers = group?.querySelectorAll('input:is([type=radio],[type=checkbox]):checked');
  if (answers?.length) view.chosen = short([...answers].map(input => input.closest('label')?.querySelector('.option-body')?.textContent.trim() || '').join(', '));
  filePosition(element, view);
  const step = element.closest('.step-body')?.dataset.askStep;
  if (step) view.step = step;
  function item(anchor, title, unit) {
    if (view.file) {
      unit = title;
      title = view.file + (view.first ? ' · ' + view.first + (view.last !== view.first ? '–' + view.last : '') : '');
    }
    return { kind: 'section', anchor, view, title: short(plainText(title)), unit: short(plainText(unit || '')) };
  }
  const overview = element.closest('[data-ask-overview]');
  if (overview) {
    const unit = find(data.units, overview.dataset.askOverview);
    if (!unit) return null;
    return item({ view: 'overview', unit_key: unit.key, unit_revision: unit.revision }, unit.title, 'Lessons');
  }
  const concept = element.closest('[data-ask-concept]')?.dataset.askConcept;
  const pattern = element.closest('[data-ask-pattern]')?.dataset.askPattern;
  const paper = element.closest('[data-ask-paper]');
  if (concept || pattern || paper) {
    const anchor = { workspace: 'exam', view: 'exam', item_key: d.examItem, item_revision: d.examRevision, field: d.field };
    if (concept) {
      const entry = find(data.exam.concepts, concept);
      if (!entry) return null;
      const detail = element.closest('[data-ask-detail]');
      if (entry.content_revision) view.content_revision = entry.content_revision;
      Object.assign(anchor, { item_key: 'concept:' + concept, item_revision: entry.revision,
        field: detail ? 'detail:' + detail.dataset.askDetail : d.field || 'line', block_title: 'Cheatsheet' });
      return item(anchor, entry.title, anchor.block_title);
    }
    if (pattern) {
      const entry = find(data.exam.patterns, pattern);
      const example = element.closest('[data-ask-example]');
      if (!entry) return null;
      anchor.item_key = 'pattern:' + pattern;
      anchor.item_revision = entry.revision;
      anchor.block_title = entry.title;
      anchor.field ||= example ? 'example:' + example.dataset.askExample : 'summary';
      const drill = element.closest('.exam-drill-item');
      const index = drill ? [...drill.parentNode.querySelectorAll('.exam-drill-item')].indexOf(drill) : -1;
      const title = drill ? 'Practice question ' + (index + 1) : example ? 'Worked example ' + (Number(example.dataset.askExample) + 1) : '';
      return item(anchor, title || entry.title, title ? entry.title : 'Exam patterns');
    }
    if (!d.examItem) return null;
    if (element.closest('.solution-answers')) anchor.field = 'solution';
    view.paper = paper.dataset.askPaper;
    view.question = paper.dataset.question;
    const part = element.closest('.exam-parts > li');
    if (part) view.part = [...part.parentNode.children].indexOf(part);
    anchor.block_title = paper.dataset.askTitle;
    const suffix = part ? '(' + String.fromCharCode(97 + view.part) + ')' : '';
    return item(anchor, 'Question ' + paper.dataset.askNumber + suffix, anchor.block_title);
  }
  const lecture = find(data.lectures?.lectures, element.closest('[data-ask-lecture]')?.dataset.askLecture);
  if (lecture) {
    const key = element.closest('[data-lecture-section]')?.dataset.lectureSection;
    const entry = find(lecture.notes, key) || find(lecture.highlights, key) || find(lecture.chapters, key);
    if (!entry) return null;
    const seconds = Math.floor(entry.at_s ?? entry.interval?.start_s ?? 0);
    return item({ view: 'lectures', lecture_key: lecture.key, semantic_revision: lecture.revision, section_key: key },
      entry.title || Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0'), lecture.title);
  }
  if (d.commentTarget === 'exercises') {
    const exercise = find(find(data.exercises?.sets, d.setKey)?.exercises, d.exerciseKey);
    if (!exercise) return null;
    return item({ workspace: 'exercises', view: 'exercises', set_key: d.setKey, exercise_key: d.exerciseKey,
      exercise_revision: d.exerciseRevision, step_key: d.stepKey || null, field: d.field, block_title: exercise.title },
      step ? 'Step ' + step : exercise.title, step ? exercise.title : 'Exercises');
  }
  const unit = find(data.units, d.unitKey || element.closest('[data-ask-unit]')?.dataset.askUnit);
  if (!unit) return null;
  const area = d.commentTarget, key = d.itemKey;
  const anchor = { view: area, unit_key: unit.key, unit_revision: unit.revision };
  if (area === 'explore') {
    const extra = find(unit.explore, key);
    const blockKey = element.closest('[data-block]')?.dataset.block || d.blockKey;
    const block = find(extra?.blocks, blockKey);
    if (!block) return null;
    return item({ view: area, unit_key: unit.key, item_key: key, block_key: blockKey, semantic_revision: extra.revision },
      block.title || block.term || extra.title, unit.title);
  }
  if (area === 'content') {
    const index = Number(element.closest('[data-block-index]')?.dataset.blockIndex);
    const block = unit.blocks[index];
    if (!block) return null;
    const title = block.title || block.term || unit.blocks[Number(material.closest('[data-block-index]').dataset.blockIndex)]?.title || unit.title;
    return item({ ...anchor, block_index: index, block_title: title }, title, unit.title);
  }
  if (area === 'practice' || area === 'flashcards') {
    const cards = area === 'flashcards';
    const index = (cards ? unit.flashcards : unit.questions).findIndex(value => value.key === key);
    if (index < 0) return null;
    if (cards) view.face = d.field;
    const title = cards ? 'Card ' + (index + 1) + (view.face === 'back' ? ' · Answer' : '') : 'Question ' + (index + 1);
    return item({ ...anchor, block_title: title, item_key: key, field: d.field }, title, unit.title);
  }
  return null;
}

export function passage() {
  const selection = getSelection();
  if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return null;
  const range = selection.getRangeAt(0), start = range.startContainer;
  const element = start.nodeType === 1 ? start : start.parentElement;
  if (!pane()?.contains(range.commonAncestorContainer) || element.closest('input,textarea,button:not(.flashcard),[contenteditable]')) return null;
  const target = targetAt(element);
  const quote = Array.from(selection.toString().replace(/\s+/g, ' ').trim()).slice(0, 2000).join('');
  return target && quote ? { ...target, kind: 'selection', quote } : null;
}

// Observe mounted content only while Ask is open. The scroll path visits intersecting
// owners, never the full sheet. A reference or fullscreen map covers the underlying page.
export function followReading(update, signal) {
  const seen = new Set();
  let initial = true;
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting) seen.add(entry.target); else seen.delete(entry.target);
    }
    update(initial);
    initial = false;
  });
  const register = (root, add) => {
    if (root.nodeType !== 1 || root.closest('.ask-panel')) return;
    const visit = el => {
      if (add) observer.observe(el);
      else { observer.unobserve(el); seen.delete(el); }
    };
    if (root.matches(owners)) visit(root);
    root.querySelectorAll(owners).forEach(visit);
  };
  register(document.body, true);
  const changes = new MutationObserver(records => {
    for (const record of records) {
      if (record.target.closest('.ask-panel')) continue;
      for (const node of record.removedNodes) register(node, false);
      for (const node of record.addedNodes) register(node, true);
    }
  });
  changes.observe(document.body, { childList: true, subtree: true });
  signal.addEventListener('abort', () => { observer.disconnect(); changes.disconnect(); }, { once: true });
  let prior;
  return () => {
    const root = pane();
    if (!root) return null;
    const bounds = root.getBoundingClientRect();
    const top = Math.max(0, bounds.top, root.querySelector('.reference-return, .reference-panel-header')?.getBoundingClientRect().bottom || 0,
      document.querySelector('.outline-context')?.getBoundingClientRect().bottom || 0);
    const dock = document.querySelector('.audio-dock:not([hidden])')?.getBoundingClientRect();
    const bottom = Math.min(innerHeight, bounds.bottom, dock && !reference() && dock.right > bounds.left ? dock.top : innerHeight);
    const line = top + (bottom - top) * .3;
    let best = Infinity, chosen = null;
    for (const el of seen) {
      if (!root.contains(el) || !visible(el)) continue;
      const box = el.getBoundingClientRect();
      if (box.bottom <= top || box.top >= bottom || !box.height) continue;
      const distance = Math.max(0, box.top - line, line - box.bottom) - (el === prior ? 8 : 0);
      if (distance > best || (distance === best && !chosen?.contains(el))) continue;
      best = distance; chosen = el;
    }
    prior = chosen;
    return targetAt(chosen);
  };
}

export function listenForChoices(choose) {
  // Native clicks cover taps, keyboard and assistive activation. Some touch
  // browsers still synthesize one after a long press or a cancelled gesture.
  let touch = null, suppressTap = false;
  document.addEventListener('pointerdown', event => {
    touch = event.pointerType === 'touch' && event.isPrimary ? event : null;
    suppressTap = event.pointerType === 'touch' && !event.isPrimary;
  }, true);
  const finish = event => {
    if (!touch || event.pointerId !== touch.pointerId) return;
    suppressTap = event.type === 'pointercancel' || event.timeStamp - touch.timeStamp > 600 ||
      Math.hypot(event.clientX - touch.clientX, event.clientY - touch.clientY) > 12;
    touch = null;
  };
  document.addEventListener('pointerup', finish, true);
  document.addEventListener('pointercancel', finish, true);
  document.addEventListener('click', event => {
    if (event.detail && suppressTap) return;
    const el = event.target;
    if (!(el instanceof Element) || !el.isConnected || event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
        el.closest(ignored + ',button:not(.exam-entry-collapse,.segment), a, select, [role=button], .exam-map-tools, .recall-row') ||
        !getSelection()?.isCollapsed || !pane()?.contains(el)) return;
    const pill = el.closest('button.segment')?.closest('.pill-panel');
    if (el.closest('button.segment') && !pill) return;
    const target = pill?.querySelector('.pill-content [data-step-prompt], .pill-content .exam-guided-prompt, .pill-content .solution-answers, .pill-content [data-comment-target]');
    const item = targetAt(target || el.closest('.exam-entry-collapse')?.closest('[data-ask-concept]') || el);
    if (item) choose(item);
  });
  document.addEventListener('study-activity-change', event => {
    const root = event.target;
    const el = root.querySelector('.card-face:not([aria-hidden="true"]) [data-comment-target], .practice-question legend');
    if (el && visible(el)) choose(targetAt(el));
  });
  document.addEventListener('change', event => {
    if (event.target.matches('input[type=radio], input[type=checkbox]')) {
      const item = targetAt(event.target);
      if (item) choose(item);
    }
  });
  document.addEventListener('input', event => {
    if (event.target.matches('.project textarea')) {
      const item = targetAt(event.target);
      if (item) choose(item);
    }
  });
}
