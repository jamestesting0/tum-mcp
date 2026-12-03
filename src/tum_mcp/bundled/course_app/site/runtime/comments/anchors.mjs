// Quote selectors use literal text and context, never HTML or guessed fuzzy matches.
import data from '../../data.mjs';
import { studyText, SECTION_HEADING, plainText } from '../shell/dom.mjs';
// KaTeX's visible layer is aria-hidden (its MathML copy is spoken), yet it is what readers select.
const excluded = 'button:not(.flashcard),input,textarea,select,svg:not(.katex *),.source-note,.lecture-thumb,.lecture-when,.lecture-coverage,[data-comment-ui],[hidden],[aria-hidden="true"]:not(.katex-html)';
export function annotate(element, unit, item, view, field) {
  const owner = item.origin || unit;
  Object.assign(element.dataset, { commentTarget: view, unitKey: owner.key, unitRevision: owner.revision, itemKey: item.key, field });
  return element;
}
export function annotateExercise(element, group, exercise, field, step = '') {
  Object.assign(element.dataset, { commentTarget: 'exercises', setKey: group.key,
    exerciseKey: exercise.key, exerciseRevision: exercise.revision, stepKey: step, field: sectionField(element, field) });
  return element;
}
export function annotateExam(element, item, revision, field) {
  Object.assign(element.dataset, { commentTarget: 'exam', examItem: item, examRevision: revision, field: sectionField(element, field) });
  return element;
}
// Statement, step and solution-note passages are numbered by reading section, and a saved
// comment names its passage by that number. 0.29.1 opened no section at a definition after the
// first block, so a section a definition opens is numbered after the one it split from
// (`statement:1+1`), and every other section keeps the number 0.29.1 gave it.
function sectionField(element, field) {
  const kind = /^(.*(?:^|:)(?:statement|block|solution-note):)\d+$/.exec(field)?.[1];
  const root = kind && element.parentElement?.matches('.read-section') && element.parentElement.parentElement;
  if (!root) return field;
  let number = -1, split = 0;
  for (const material of root.querySelectorAll('.reading-material')) {
    if (number >= 0 && definitionOpened(material)) split++; else { number++; split = 0; }
    if (material === element) return `${kind}${number}${split ? `+${split}` : ''}`;
  }
  return field;
}
const SPLIT_FIELD = /^(.*(?:^|:)(?:statement|block|solution-note):\d+)(?:\+(\d+))?$/;
// A question label an exercise hangs before a section's text, alone in a paragraph of its own.
const labelOnly = child => child.matches('p') && child.childNodes.length === 1 && child.firstElementChild?.matches('.question-label');
// Whether a definition opens the section of `material`. 0.29.1 gave it a section only as a
// reading's first block, and then no heading; after that, it continued the section above.
function definitionOpened(material) {
  const opener = [...material.children].find(child => !child.matches('.section-heading') && !labelOnly(child));
  return Boolean(material.parentElement?.matches('.read-section') && opener?.matches('dl.definitions'));
}
// What this build shows in a section a definition opens that 0.29.1 never showed: the heading
// with the definition's own title, and the question label an exercise hangs from that title.
const addedText = material => definitionOpened(material) ? [...material.querySelectorAll(':scope > .section-heading, .question-label')] : [];
// The sections split off right after `material`, from `list` (one reading's passages in page order).
function splitOffs(list, material) {
  const after = list.slice(list.indexOf(material) + 1), end = after.findIndex(item => !definitionOpened(item));
  return end < 0 ? after : after.slice(0, end);
}
// The passages 0.29.1 showed as one section with `material`: the section it continued there
// (`first`, the nearest earlier one in `list` not split off) and the ones split off after that.
function originalSection(list, material) {
  let at = list.indexOf(material);
  while (at > 0 && definitionOpened(list[at])) at--;
  const first = list[at] || material;
  return { first, continued: splitOffs(list, first) };
}
// One reading's passages in page order, as `material`'s comment target lists them.
function readingOf(root, material) {
  const view = material.dataset.commentTarget;
  if (view === 'content') return [...root.querySelectorAll('[data-block-index]')].map(item => item.querySelector(':scope > .reading-material')).filter(Boolean);
  if (view === 'explore') return [...(material.closest('[data-explore-key]') || root).querySelectorAll('[data-comment-target="explore"]')];
  return null;
}
// For an exercise or exam field, the numbered field 0.29.1 had (`statement:1` for
// `statement:1+1`) and the passages split off from it, from `passages` (one step's, in page order).
function fieldSection(passages, material) {
  const [, base, split] = SPLIT_FIELD.exec(material.dataset.field) || [];
  if (!base) return { first: material, continued: [] };
  const first = split ? passages.find(item => item.dataset.field === base) || material : material;
  return { first, continued: passages.filter(item => item.dataset.field.startsWith(`${base}+`)) };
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
// The text of `material`, read on through `continued` (the sections split off after it) as
// 0.29.1 read them inside it: without what this build added to a section a definition opens.
// `headings` also leaves out every section heading.
function textIndex(material, continued = [], headings = false) {
  const segments = []; let raw = '', current;
  for (const element of [material, ...continued]) {
    const added = headings ? [...addedText(element), ...element.querySelectorAll(':scope > .section-heading')] : addedText(element);
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while ((current = walker.nextNode())) {
      // KaTeX's MathML copy is for screen readers; a quote holds the mathematics as seen.
      if (added.some(item => item.contains(current)) || current.parentElement.closest(excluded) || current.parentElement.closest('.katex-mathml')) continue;
      segments.push({ node: current, start: raw.length, end: raw.length + current.length }); raw += current.data;
    }
  }
  let text = ''; const starts = [], ends = [];
  for (let i = 0; i < raw.length;) {
    const start = i, space = /\s/u.test(raw[i]); i++;
    if (space) while (i < raw.length && /\s/u.test(raw[i])) i++;
    text += space ? ' ' : raw[start]; starts.push(start); ends.push(i);
  }
  return { text, starts, ends, segments };
}
// The passage under the page selection, or under `given` (a Range) when one is passed. It is
// saved as 0.29.1 saves it on its own page: in the section a split-off one continued there,
// with the context read across both, so either build places it the same way.
export function selectedPassage(root, unit, given = null) {
  const selection = getSelection();
  if (!given && (!selection || selection.isCollapsed || selection.rangeCount !== 1)) return null;
  const range = given || selection.getRangeAt(0);
  const element = range.startContainer.nodeType === Node.ELEMENT_NODE ? range.startContainer : range.startContainer.parentElement;
  const material = element.closest('[data-comment-target]');
  if (!material || !root.contains(material) || !material.contains(range.endContainer)) return null;
  if ([...material.querySelectorAll(excluded)].some(item => range.intersectsNode(item))) return null;
  const view = material.dataset.commentTarget, reading = readingOf(root, material);
  let group = { first: material, continued: [] };
  if (reading) group = originalSection(reading, material);
  else if (view === 'exercises' || view === 'exam') {
    const owns = view === 'exam' ? item => item.dataset.examItem === material.dataset.examItem
      : item => item.dataset.exerciseKey === material.dataset.exerciseKey && item.dataset.setKey === material.dataset.setKey && item.dataset.stepKey === material.dataset.stepKey;
    group = fieldSection([...root.querySelectorAll(`[data-comment-target="${view}"]`)].filter(owns), material);
  }
  const own = group.first;
  const index = textIndex(own, group.continued); let from = null, to = null;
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
  const section = own.closest('[data-block-index]');
  if (view === 'explore') return { anchor: { view, unit_key: material.dataset.unitKey,
    item_key: material.dataset.itemKey, block_key: own.dataset.blockKey,
    semantic_revision: material.dataset.exploreRevision, quote,
    prefix: before(index.text, first), suffix: after(index.text, last) }, rect: range.getBoundingClientRect() };
  if (view === 'exercises') return { anchor: { workspace: 'exercises', view,
    set_key: material.dataset.setKey, exercise_key: material.dataset.exerciseKey,
    exercise_revision: material.dataset.exerciseRevision, step_key: material.dataset.stepKey || null,
    field: own.dataset.field, block_title: unit.title, quote,
    prefix: before(index.text, first), suffix: after(index.text, last) }, rect: range.getBoundingClientRect() };
  if (view === 'exam') return { anchor: { workspace: 'exam', view, item_key: material.dataset.examItem,
    item_revision: material.dataset.examRevision, field: own.dataset.field, block_title: unit.title, quote,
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
const words = text => text.replace(/\s+/g, ' ').trim();
const bare = text => text.replace(/\s+/g, '');
// Whether `passages` (an item's shown passages, in page order) still show `quote`: read
// as shown, or from one passage on through the later ones without their section headings, as a
// quote reads that once ran across a place where a section now begins.
function held(passages, quote, indexOf) {
  const texts = passages.map(item => bare(indexOf(item).text)), wanted = bare(quote);
  const bodies = passages.map(item => bare(textIndex(item, [], true).text));
  return texts.join('').includes(wanted) || texts.some((text, k) => (text + bodies.slice(k + 1).join('')).includes(wanted));
}
// The authored data of an exercise or exam item. Its page shows one guide step and only the
// hints asked for, so the shown passages alone cannot tell that a quote left the whole item.
function itemData(anchor) {
  if (anchor.view === 'exercises') return data.exercises?.sets.find(set => set.key === anchor.set_key)?.exercises.filter(item => item.key === anchor.exercise_key) || [];
  const exam = data.exam, [kind, key] = anchor.item_key.split(/:(.*)/);
  const items = { question: exam?.sittings.flatMap(sitting => sitting.variants.flatMap(variant => variant.questions)),
    mock: exam?.mocks, pattern: exam?.patterns, concept: exam?.concepts }[kind];
  return items?.filter(item => item.key === key) || [];
}
// Whether the item's authored text, read as shown, holds the quote; `cache` keeps it for one paint.
function authored(anchor, cache) {
  const id = `${anchor.view} ${anchor.view === 'exercises' ? `${anchor.set_key} ${anchor.exercise_key}` : anchor.item_key}`;
  if (!cache.has(id)) {
    const strings = value => typeof value === 'string' ? [value] : value && typeof value === 'object' ? Object.values(value).flatMap(strings) : [];
    cache.set(id, strings(itemData(anchor)).map(text => bare(plainText(text))).join(''));
  }
  return cache.get(id).includes(bare(anchor.quote));
}
// A comment is placed as 0.29.1 places it on its own sections: the saved section is read on
// through the sections a definition titled apart from its term split off from it, and the
// quote with its saved context must match there exactly once. A saved section that 0.29.1
// showed inside another one (a definition that opened a reading, before a block was inserted
// above it) has no passage there, and its comment is left unplaced.
export function locatePassage(root, unit, anchor, indexes = new Map()) {
  const view = anchor.view || 'content'; let section, material, passages = null, continued = [], named = null;
  const indexOf = element => { if (!indexes.has(element)) indexes.set(element, textIndex(element)); return indexes.get(element); };
  if (view === 'explore') {
    if (unit.key !== anchor.unit_key) return null;
    const item = root.querySelector(`[data-explore-key="${CSS.escape(anchor.item_key)}"]`);
    section = item && [...item.querySelectorAll('[data-block]')].find(block =>
      block.dataset.block === anchor.block_key && block.querySelector('[data-comment-target="explore"]'));
    if (!section) return null;
    material = section.querySelector('[data-comment-target="explore"]');
    passages = [...item.querySelectorAll('[data-comment-target="explore"]')].filter(entry => !entry.closest('[hidden],[aria-hidden="true"]'));
    if (originalSection(passages, material).first !== material) return null;
    continued = splitOffs(passages, material);
  } else if (view === 'lectures') {
    if (unit.key !== anchor.lecture_key) return null;
    section = [...root.querySelectorAll('[data-lecture-section]')].find(item => item.dataset.lectureSection === anchor.section_key);
    if (!section) return null;
    material = section;
  } else if (view === 'exam' || view === 'exercises') {
    // Every shown passage of the anchor's exam item or exercise; the comment's own is the one
    // with its field (and, in an exercise, its step).
    const owns = view === 'exam' ? item => item.dataset.examItem === anchor.item_key
      : item => item.dataset.exerciseKey === anchor.exercise_key && item.dataset.setKey === anchor.set_key;
    passages = [...root.querySelectorAll(`[data-comment-target="${view}"]`)].filter(item =>
      owns(item) && !item.closest('[hidden],[aria-hidden="true"]'));
    const step = item => view === 'exam' || (item.dataset.stepKey || null) === anchor.step_key;
    material = passages.find(item => item.dataset.field === anchor.field && step(item));
    if (!material) return null;
    // 0.29.1 numbered no split-off field (`statement:1+1`) and read one as part of
    // `statement:1`; only a development build saved comments on one. Such a comment is read
    // as 0.29.1 reads `statement:1`, and placed only on a match from its own field on.
    const original = fieldSection(passages.filter(step), material);
    if (original.first !== material) named = material;
    material = section = original.first; continued = original.continued;
  } else if (view === 'content') {
    const sections = [...root.querySelectorAll('[data-block-index]')]; section = sections[anchor.block_index];
    if (!section || (unit.blocks[Number(section.dataset.blockIndex)].title || unit.title) !== anchor.block_title) {
      const matching = sections.filter(item => (unit.blocks[Number(item.dataset.blockIndex)].title || unit.title) === anchor.block_title);
      if (matching.length !== 1) return null;
      [section] = matching;
    }
    material = section.querySelector('.reading-material');
    // The saved block now continues another section (a definition that rejoined the one above).
    if (!material) return null;
    passages = sections.map(item => item.querySelector('.reading-material')).filter(Boolean);
    if (originalSection(passages, material).first !== material) return null;
    continued = splitOffs(passages, material);
  } else {
    material = [...root.querySelectorAll('[data-comment-target]')].find(item => item.dataset.unitKey === anchor.unit_key && item.dataset.itemKey === anchor.item_key && item.dataset.field === anchor.field && !item.closest('[hidden],[aria-hidden="true"]'));
    const source = sourceText(anchor);
    if (!source || offsets(plainText(source).replace(/\s+/g, ' '), anchor).length !== 1) return null;
    if (!material) return { pending: true };
    section = material;
  }
  const index = continued.length ? textIndex(material, continued) : indexOf(material), matches = offsets(index.text, anchor);
  // The field is shown but its text no longer holds the quote. Deleting is irreversible, so the
  // passage is gone only when no passage of its item holds the quote either; while one does,
  // the comment is kept unplaced, never moved there.
  if (!matches.length && !words(index.text).includes(words(anchor.quote))) {
    const kept = passages && (held(passages, anchor.quote, indexOf) || ((view === 'exercises' || view === 'exam') && authored(anchor, indexes)));
    return kept ? null : { gone: true };
  }
  if (matches.length !== 1) return null;
  const start = index.starts[matches[0]], end = index.ends[matches[0] + anchor.quote.length - 1];
  const from = named && index.segments.find(item => named.contains(item.node));
  if (named && (!from || start < from.start)) return null;
  const a = index.segments.find(item => item.start <= start && start < item.end);
  const b = index.segments.find(item => item.start < end && end <= item.end);
  if (!a || !b) return null;
  const range = document.createRange(); range.setStart(a.node, start - a.start); range.setEnd(b.node, end - b.start);
  // A passage now in a split-off section is shown there, under that section's heading.
  if (continued.length) section = a.node.parentElement.closest(view === 'exam' || view === 'exercises' ? '[data-comment-target]' : '.read-section');
  const focus = view === 'lectures' ? section.querySelector('h2,h3') || section : view === 'exercises' || view === 'exam' ? root.querySelector('h1') : view === 'content' || view === 'explore' ? section.querySelector(SECTION_HEADING) || section : material.closest('.flashcard') || root.querySelector('.practice-question legend');
  return { range, section, focus };
}
export function highlightPassages(ranges, focused = []) {
  if (!globalThis.CSS?.highlights || !globalThis.Highlight) return;
  CSS.highlights.set('study-comments', new Highlight(...ranges));
  CSS.highlights.set('study-comment-focus', new Highlight(...focused));
}
