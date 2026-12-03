// Quote selectors use literal text and context, never HTML or guessed fuzzy matches.
import data from '../../data.mjs';
import { studyText, SECTION_HEADING, plainText } from '../shell/dom.mjs';
// KaTeX's visible layer is aria-hidden (its MathML copy is spoken), yet it is what readers select.
const excluded = 'button:not(.flashcard),input,textarea,select,svg:not(.katex *),.source-note,.definition-heading,.lecture-thumb,.lecture-when,.lecture-coverage,[data-comment-ui],[hidden],[aria-hidden="true"]:not(.katex-html)';
export function annotate(element, unit, item, view, field) {
  const owner = item.origin || unit;
  Object.assign(element.dataset, { commentTarget: view, unitKey: owner.key, unitRevision: owner.revision, itemKey: item.key, field });
  return element;
}
export function annotateExercise(element, group, exercise, field, step = '') {
  Object.assign(element.dataset, { commentTarget: 'exercises', setKey: group.key,
    exerciseKey: exercise.key, exerciseRevision: exercise.revision, stepKey: step, field });
  return element;
}
export function annotateExam(element, item, revision, field) {
  Object.assign(element.dataset, { commentTarget: 'exam', examItem: item, examRevision: revision, field });
  return element;
}
function before(text, at) {
  let start = Math.max(0, at - 80);
  if (text.charCodeAt(start) >= 0xDC00 && text.charCodeAt(start) <= 0xDFFF) start++;
  return text.slice(start, at);
}
function after(text, at) {
  let end = Math.min(text.length, at + 80);
  if (text.charCodeAt(end - 1) >= 0xD800 && text.charCodeAt(end - 1) <= 0xDBFF) end--;
  return text.slice(at, end);
}
function textIndex(material) {
  const walker = document.createTreeWalker(material, NodeFilter.SHOW_TEXT);
  const segments = []; let raw = '', current;
  while ((current = walker.nextNode())) {
    // KaTeX's MathML copy is for screen readers; a quote holds the mathematics as seen.
    if (current.parentElement.closest(excluded) || current.parentElement.closest('.katex-mathml')) continue;
    segments.push({ node: current, start: raw.length, end: raw.length + current.length }); raw += current.data;
  }
  let text = ''; const starts = [], ends = [];
  for (let i = 0; i < raw.length;) {
    const start = i, space = /\s/u.test(raw[i]); i++;
    if (space) while (i < raw.length && /\s/u.test(raw[i])) i++;
    text += space ? ' ' : raw[start]; starts.push(start); ends.push(i);
  }
  return { text, starts, ends, segments };
}
// The passage under the page selection, or under `given` (a Range) when one is passed.
export function selectedPassage(root, unit, given = null) {
  const selection = getSelection();
  if (!given && (!selection || selection.isCollapsed || selection.rangeCount !== 1)) return null;
  const range = given || selection.getRangeAt(0);
  const element = range.startContainer.nodeType === Node.ELEMENT_NODE ? range.startContainer : range.startContainer.parentElement;
  const material = element.closest('[data-comment-target]');
  if (!material || !root.contains(material) || !material.contains(range.endContainer)) return null;
  // A selection may cross a definition's heading, which is left out of its text: a
  // triple-click on the passage above one ends at the start of that heading.
  if ([...material.querySelectorAll(excluded)].some(item => !item.closest('.definition-heading') && range.intersectsNode(item))) return null;
  const index = textIndex(material); let from = null, to = null;
  for (const segment of index.segments) {
    const start = range.startContainer === segment.node ? range.startOffset : range.comparePoint(segment.node, 0) >= 0 ? 0 : segment.node.length;
    const end = range.endContainer === segment.node ? range.endOffset : range.comparePoint(segment.node, segment.node.length) <= 0 ? segment.node.length : 0;
    if (start >= end) continue;
    if (from === null) from = segment.start + start;
    to = segment.start + end;
  }
  if (from === null) return null;
  let first = index.ends.findIndex(end => end > from), last = index.starts.findLastIndex(start => start < to) + 1;
  while (index.text[first] === ' ') first++;
  while (index.text[last - 1] === ' ') last--;
  const quote = index.text.slice(first, last);
  if (!quote || quote.length > 2000) return null;
  const section = material.closest('[data-block-index]'), view = material.dataset.commentTarget;
  if (view === 'explore') return { anchor: { view, unit_key: material.dataset.unitKey,
    item_key: material.dataset.itemKey, block_key: material.dataset.blockKey,
    semantic_revision: material.dataset.exploreRevision, quote,
    prefix: before(index.text, first), suffix: after(index.text, last) }, rect: range.getBoundingClientRect() };
  if (view === 'exercises') return { anchor: { workspace: 'exercises', view,
    set_key: material.dataset.setKey, exercise_key: material.dataset.exerciseKey,
    exercise_revision: material.dataset.exerciseRevision, step_key: material.dataset.stepKey || null,
    field: material.dataset.field, block_title: unit.title, quote,
    prefix: before(index.text, first), suffix: after(index.text, last) }, rect: range.getBoundingClientRect() };
  if (view === 'exam') return { anchor: { workspace: 'exam', view, item_key: material.dataset.examItem,
    item_revision: material.dataset.examRevision, field: material.dataset.field, block_title: unit.title, quote,
    prefix: before(index.text, first), suffix: after(index.text, last) }, rect: range.getBoundingClientRect() };
  if (view === 'lectures') return { anchor: { view, lecture_key: unit.key, section_key: material.dataset.lectureSection, semantic_revision: unit.revision, quote, prefix: before(index.text, first), suffix: after(index.text, last) }, rect: range.getBoundingClientRect() };
  const anchor = { view, unit_key: material.dataset.unitKey || unit.key,
    unit_revision: material.dataset.unitRevision || unit.revision, block_index: 0,
    block_title: view === 'content' ? unit.blocks[Number(section.dataset.blockIndex)].title || unit.title : view === 'flashcards' ? 'Flashcards' : 'Practice',
    quote, prefix: before(index.text, first), suffix: after(index.text, last) };
  if (view === 'content') anchor.block_index = Number(section.dataset.blockIndex);
  else { anchor.item_key = material.dataset.itemKey; anchor.field = material.dataset.field; }
  return {
    anchor,
    rect: range.getBoundingClientRect(),
  };
}
function offsets(text, anchor) {
  const matches = [];
  for (let at = text.indexOf(anchor.quote); at !== -1; at = text.indexOf(anchor.quote, at + 1)) {
    const end = at + anchor.quote.length;
    if (text.slice(Math.max(0, at - anchor.prefix.length), at) === anchor.prefix && text.slice(end, end + anchor.suffix.length) === anchor.suffix) matches.push(at);
  }
  return matches;
}
function sourceText(anchor) {
  const unit = data.units.find(item => item.key === anchor.unit_key);
  if (!unit) return null;
  const item = (anchor.view === 'flashcards' ? unit.flashcards : unit.questions).find(value => value.key === anchor.item_key);
  if (!item) return null;
  if (anchor.view === 'flashcards') return item[anchor.field];
  if (['prompt', 'explanation'].includes(anchor.field)) return item[anchor.field];
  if (anchor.field === 'correct') return item.options.find(option => option.key === item.correct)?.text;
  const [kind, key] = anchor.field.split(':'); const option = item.options.find(value => value.key === key);
  return option?.[kind === 'option' ? 'text' : 'feedback'];
}
export function locatePassage(root, unit, anchor, indexes = new Map()) {
  const view = anchor.view || 'content'; let section, material;
  if (view === 'explore') {
    if (unit.key !== anchor.unit_key) return null;
    const item = root.querySelector(`[data-explore-key="${CSS.escape(anchor.item_key)}"]`);
    section = item && [...item.querySelectorAll('[data-block]')].find(block =>
      block.dataset.block === anchor.block_key && block.querySelector('[data-comment-target="explore"]'));
    if (!section) return null;
    material = section.querySelector('[data-comment-target="explore"]');
  } else if (view === 'lectures') {
    if (unit.key !== anchor.lecture_key) return null;
    section = [...root.querySelectorAll('[data-lecture-section]')].find(item => item.dataset.lectureSection === anchor.section_key);
    if (!section) return null;
    material = section;
  } else if (view === 'exam') {
    material = [...root.querySelectorAll('[data-comment-target="exam"]')].find(item =>
      item.dataset.examItem === anchor.item_key && item.dataset.field === anchor.field &&
      !item.closest('[hidden],[aria-hidden="true"]'));
    if (!material) return null;
    section = material;
  } else if (view === 'exercises') {
    material = [...root.querySelectorAll('[data-comment-target="exercises"]')].find(item =>
      item.dataset.exerciseKey === anchor.exercise_key && item.dataset.setKey === anchor.set_key &&
      (item.dataset.stepKey || null) === anchor.step_key && item.dataset.field === anchor.field &&
      !item.closest('[hidden],[aria-hidden="true"]'));
    if (!material) return null;
    section = material;
  } else if (view === 'content') {
    const sections = [...root.querySelectorAll('[data-block-index]')]; section = sections[anchor.block_index];
    if (!section || (unit.blocks[Number(section.dataset.blockIndex)].title || unit.title) !== anchor.block_title) {
      const matching = sections.filter(item => (unit.blocks[Number(item.dataset.blockIndex)].title || unit.title) === anchor.block_title);
      if (matching.length !== 1) return null;
      [section] = matching;
    }
    material = section.querySelector('.reading-material');
    // A development build saved notes on a definition entry, which holds no passage of its own.
    if (!material) return null;
  } else {
    material = [...root.querySelectorAll('[data-comment-target]')].find(item => item.dataset.unitKey === anchor.unit_key && item.dataset.itemKey === anchor.item_key && item.dataset.field === anchor.field && !item.closest('[hidden],[aria-hidden="true"]'));
    const source = sourceText(anchor);
    if (!source || offsets(plainText(source).replace(/\s+/g, ' '), anchor).length !== 1) return null;
    if (!material) return { pending: true };
    section = material;
  }
  if (!indexes.has(material)) indexes.set(material, textIndex(material));
  const index = indexes.get(material), matches = offsets(index.text, anchor);
  // The field is shown but its text no longer holds the quote: the passage is gone.
  const words = text => text.replace(/\s+/g, ' ').trim();
  if (!matches.length && !words(index.text).includes(words(anchor.quote))) return { gone: true };
  if (matches.length !== 1) return null;
  const start = index.starts[matches[0]], end = index.ends[matches[0] + anchor.quote.length - 1];
  const a = index.segments.find(item => item.start <= start && start < item.end);
  const b = index.segments.find(item => item.start < end && end <= item.end);
  if (!a || !b) return null;
  const range = document.createRange(); range.setStart(a.node, start - a.start); range.setEnd(b.node, end - b.start);
  const focus = view === 'lectures' ? section.querySelector('h2,h3') || section : view === 'exercises' || view === 'exam' ? root.querySelector('h1') : view === 'content' || view === 'explore' ? section.querySelector(SECTION_HEADING) || section : material.closest('.flashcard') || root.querySelector('.practice-question legend');
  return { range, section, focus };
}
// A passage marked across a definition's heading leaves the heading unmarked: the heading is
// no passage text, and 0.29.1 drew no heading there.
export function passageRanges(range) {
  const common = range.commonAncestorContainer;
  const container = common.nodeType === Node.ELEMENT_NODE ? common : common.parentElement;
  const parts = []; let rest = range.cloneRange();
  for (const heading of container.querySelectorAll('.definition-heading')) {
    if (!range.intersectsNode(heading)) continue;
    const part = rest.cloneRange(); part.setEndBefore(heading);
    if (!part.collapsed) parts.push(part);
    rest = rest.cloneRange(); rest.setStartAfter(heading);
  }
  if (!rest.collapsed) parts.push(rest);
  return parts;
}
// The client rects of a passage, without a definition heading drawn inside it.
export function passageRects(range) {
  return passageRanges(range).flatMap(part => [...part.getClientRects()]);
}
// The box around a passage's own text, for placing what points at it.
export function passageBox(range) {
  const boxes = passageRanges(range).map(part => part.getBoundingClientRect());
  if (boxes.length < 2) return boxes[0] || range.getBoundingClientRect();
  const left = Math.min(...boxes.map(box => box.left)), top = Math.min(...boxes.map(box => box.top));
  const right = Math.max(...boxes.map(box => box.right)), bottom = Math.max(...boxes.map(box => box.bottom));
  return new DOMRect(left, top, right - left, bottom - top);
}
export function highlightPassages(ranges, focused = []) {
  if (!globalThis.CSS?.highlights || !globalThis.Highlight) return;
  CSS.highlights.set('study-comments', new Highlight(...ranges.flatMap(passageRanges)));
  CSS.highlights.set('study-comment-focus', new Highlight(...focused.flatMap(passageRanges)));
}
