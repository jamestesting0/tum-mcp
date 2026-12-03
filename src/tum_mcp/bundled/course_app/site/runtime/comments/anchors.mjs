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
  if ([...material.querySelectorAll(excluded)].some(item => range.intersectsNode(item))) return null;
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
const words = text => text.replace(/\s+/g, ' ').trim();
const bare = text => text.replace(/\s+/g, '');
// The saved context cut off where the passage now begins or ends, as a context per match: the
// part still there must be the saved text, so only the blocks moved out of the passage differ.
function clipped(text, anchor) {
  const matches = [];
  for (let at = text.indexOf(anchor.quote); at !== -1; at = text.indexOf(anchor.quote, at + 1)) {
    const end = at + anchor.quote.length;
    const prefix = text.slice(Math.max(0, at - anchor.prefix.length), at), suffix = text.slice(end, end + anchor.suffix.length);
    if (anchor.prefix.endsWith(prefix) && anchor.suffix.startsWith(suffix)) matches.push({ ...anchor, prefix, suffix });
  }
  return matches;
}
// Where a passage's own text starts: after its section heading, which a split puts in front.
function bodyStart(item, text) {
  const heading = item.querySelector(':scope > .section-heading');
  const head = heading ? textIndex(heading).text.trim() : '';
  let at = text.length - text.trimStart().length;
  if (head && text.startsWith(head, at)) at += head.length;
  while (text[at] === ' ') at++;
  return at;
}
// The quote's matches in another passage whose context agrees with the saved one as far as
// that passage reaches, with the context cut where its heading or its end now stands. The same
// words recur across problems, so the agreeing context must hold a word of its own: the quote
// alone never shows that this passage is the one the comment was written on. The cut-off part
// must still be on the page where a split put it, the prefix's head in the text read just before
// this passage (`precedes`) and the suffix's tail just after it (`follows`): parallel problems
// share wording under different headings, and a saved heading that still stands over another
// passage says the comment was written there, not here.
function corroborated(item, text, anchor, precedes, follows) {
  const start = bodyStart(item, text), matches = [];
  for (let at = text.indexOf(anchor.quote); at !== -1; at = text.indexOf(anchor.quote, at + 1)) {
    const end = at + anchor.quote.length, from = at < start ? 0 : start;
    const prefix = text.slice(Math.max(from, at - anchor.prefix.length), at), suffix = text.slice(end, end + anchor.suffix.length);
    if (anchor.prefix.endsWith(prefix) && anchor.suffix.startsWith(suffix) && /[\p{L}\p{N}]/u.test(prefix + suffix) &&
      precedes(anchor.prefix.slice(0, anchor.prefix.length - prefix.length)) && follows(anchor.suffix.slice(suffix.length))) {
      matches.push({ ...anchor, prefix, suffix });
    }
  }
  return matches;
}
// Rendering can move a passage out of the section, or the numbered field, its anchor names: a
// definition titled apart from its term opens a section of its own and takes the blocks after
// it. The passage is then looked for in the item's other passages of that kind (`kin`, in page
// order) by its corroborating context, and a single match carries the comment over. A passage
// that stayed keeps its place when its context now ends at the split.
// Deleting is irreversible, so a comment is gone only when its own field is shown and no kin
// passage holds the quote, even read from one passage on through the later ones without the
// headings such a split put inside it; anything else leaves the comment unplaced, as saved.
function relocate(material, kin, anchor, indexOf) {
  const holds = item => words(indexOf(item).text).includes(words(anchor.quote));
  if (material && holds(material)) {
    if (offsets(indexOf(material).text, anchor).length) return { material, context: anchor };
    const fits = clipped(indexOf(material).text, anchor);
    return { material, context: fits.length === 1 ? fits[0] : anchor };
  }
  const quote = bare(anchor.quote), texts = kin.map(item => bare(indexOf(item).text));
  // A section heading is the first thing in its passage, so its text is where the body starts.
  // A quote may begin in any passage, its heading included, and run on through later bodies.
  const bodies = kin.map((item, at) => {
    const heading = item.querySelector(':scope > .section-heading');
    return heading ? texts[at].slice(bare(textIndex(heading).text).length) : texts[at];
  });
  // The text a split left around passage `at`, read the same way: before it, one passage whole
  // and the bodies after it; after it, the later bodies.
  const precedes = at => cut => !bare(cut) ||
    texts.slice(0, at).some((text, from) => (text + bodies.slice(from + 1, at).join('')).endsWith(bare(cut)));
  const follows = at => cut => bodies.slice(at + 1).join('').startsWith(bare(cut));
  const hits = kin.flatMap((item, at) => item === material || !holds(item) ? [] :
    corroborated(item, indexOf(item).text, anchor, precedes(at), follows(at)).map(context => ({ material: item, context })));
  if (hits.length === 1) return hits[0];
  if (!material || hits.length) return null;
  const kept = texts.some((text, at) => (text + bodies.slice(at + 1).join('')).includes(quote));
  return kept || texts.join('').includes(quote) ? null : { gone: true };
}
export function locatePassage(root, unit, anchor, indexes = new Map()) {
  const view = anchor.view || 'content'; let section, material, context = anchor;
  const indexOf = element => { if (!indexes.has(element)) indexes.set(element, textIndex(element)); return indexes.get(element); };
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
  } else if (view === 'exam' || view === 'exercises') {
    // The shown passages of the anchor's exam item, or of its exercise step. Fields numbered by
    // reading section (statement:1, block:0, solution-note:2, also step-prefixed) can trade
    // places when sections split; hints, answers and pitfalls keep their list position, so
    // each of those is a kind of its own and an edit that drops the quote leaves it gone.
    const owns = view === 'exam' ? item => item.dataset.examItem === anchor.item_key
      : item => item.dataset.exerciseKey === anchor.exercise_key && item.dataset.setKey === anchor.set_key &&
        (item.dataset.stepKey || null) === anchor.step_key;
    const kind = field => /(?:^|:)(?:statement|block|solution-note):\d+$/.test(field) ? field.replace(/\d+$/, '') : field;
    const kin = [...root.querySelectorAll(`[data-comment-target="${view}"]`)].filter(item =>
      owns(item) && kind(item.dataset.field) === kind(anchor.field) && !item.closest('[hidden],[aria-hidden="true"]'));
    const placed = relocate(kin.find(item => item.dataset.field === anchor.field), kin, anchor, indexOf);
    if (!placed?.material) return placed;
    ({ material, context } = placed); section = material;
  } else if (view === 'content') {
    const sections = [...root.querySelectorAll('[data-block-index]')]; section = sections[anchor.block_index];
    if (!section || (unit.blocks[Number(section.dataset.blockIndex)].title || unit.title) !== anchor.block_title) {
      const matching = sections.filter(item => (unit.blocks[Number(item.dataset.blockIndex)].title || unit.title) === anchor.block_title);
      if (matching.length !== 1) return null;
      [section] = matching;
    }
    const passages = sections.map(item => item.querySelector('.reading-material')).filter(Boolean);
    const placed = relocate(section.querySelector('.reading-material'), passages, anchor, indexOf);
    if (!placed?.material) return placed;
    ({ material, context } = placed); section = material.closest('[data-block-index]');
  } else {
    material = [...root.querySelectorAll('[data-comment-target]')].find(item => item.dataset.unitKey === anchor.unit_key && item.dataset.itemKey === anchor.item_key && item.dataset.field === anchor.field && !item.closest('[hidden],[aria-hidden="true"]'));
    const source = sourceText(anchor);
    if (!source || offsets(plainText(source).replace(/\s+/g, ' '), anchor).length !== 1) return null;
    if (!material) return { pending: true };
    section = material;
  }
  const index = indexOf(material), matches = offsets(index.text, context);
  // The field is shown but its text no longer holds the quote: the passage is gone.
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
export function highlightPassages(ranges, focused = []) {
  if (!globalThis.CSS?.highlights || !globalThis.Highlight) return;
  CSS.highlights.set('study-comments', new Highlight(...ranges));
  CSS.highlights.set('study-comment-focus', new Highlight(...focused));
}
