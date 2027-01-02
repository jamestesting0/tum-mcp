import data from '../../data.mjs';
import { inlineExpression } from '../reading/mathml.mjs';

export const askAvailable = !data.hosted;

// Renderers announce completed navigation, including touch gestures that suppress click.
export function askTarget(element, action = 'choose') {
  if (askAvailable) dispatchEvent(new CustomEvent('ask-target', { detail: { element, action } }));
}

// Only local previews issue a receipt. Keep all range requests and side files together.
export function pinMedia(item) {
  if (!data.hosted && item.mediaRevision) {
    for (const key of ['track', 'captions', 'poster', 'transcript', 'script']) {
      if (item[key]) item[key] = item[key].replace(/^(audio|videos)\//, prefix => prefix + item.mediaRevision + '/');
    }
  }
  return item;
}

export function node(tag, className = '', text = '') {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}
// Same-document navigation has no native href to advertise a loopback URL on hover.
// Real documents, downloads and external sites stay native links.
export function setRoute(link, hash) {
  if (!hash.startsWith('#')) throw new TypeError('Expected a course fragment');
  link.dataset.route = hash;
  link.setAttribute('role', 'link');
  link.tabIndex = 0;
}

export function installRoutes() {
  function navigate(event) {
    const hash = event.target.closest?.('a[data-route]')?.dataset.route;
    if (!hash?.startsWith('#') || event.defaultPrevented || event.altKey || event.button > 1) return;
    event.preventDefault();
    if (event.button === 1 || event.metaKey || event.ctrlKey || event.shiftKey) {
      window.open(hash, '_blank', 'noopener');
    } else location.hash = hash;
  }
  document.addEventListener('click', navigate);
  document.addEventListener('auxclick', navigate);
  document.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.defaultPrevented || event.isComposing || event.altKey) return;
    const link = event.target.closest?.('a[data-route]');
    if (!link) return;
    event.preventDefault();
    // Let page-specific actions (contents, Up next) handle Enter like a click.
    const { metaKey, ctrlKey, shiftKey } = event;
    link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, metaKey, ctrlKey, shiftKey }));
  });
}

export function svgNode(tag, attributes = {}) {
  const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, String(value));
  return element;
}
// The small check or cross that marks a right or wrong line, read aloud as its word.
export function answerMark(right) {
  const badge = node('span', 'option-mark'), icon = svgNode('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true', focusable: 'false' });
  icon.append(svgNode('path', { d: right ? 'M3.5 8.5 6.5 11.5 12.5 4.5' : 'M4.5 4.5l7 7M11.5 4.5l-7 7' }));
  badge.append(icon, node('span', 'visually-hidden', right ? 'Correct: ' : 'Incorrect: '));
  return badge;
}
const inlineMarkup = /`([^`\n]+)`|\\\((.*?)\\\)|\{\{([^{}\n]{1,80})\}\}/gs;
export function studyText(tag, className = '', text = '', renderMath = inlineExpression) {
  const element = node(tag, className);
  let start = 0;
  // Inline math \( ... \), inline code `...` and defined {{terms}}; text inside backticks stays literal.
  for (const match of text.matchAll(inlineMarkup)) {
    element.append(text.slice(start, match.index));
    if (match[1] !== undefined) element.append(node('code', 'inline-code', match[1]));
    else if (match[3] !== undefined) element.append(termTip(match[3]));
    else {
      // Only expressions the build validated are typeset; anything else stays literal text.
      const markup = Object.hasOwn(data.inlineMath || {}, match[2]) && data.inlineMath[match[2]];
      const math = markup && renderMath(match[2], markup);
      element.append(math || match[0]);
    }
    start = match.index + match[0].length;
  }
  element.append(text.slice(start)); return element;
}
const PLAIN_CACHE_LIMIT = 2000;
const plainCache = new Map();
addEventListener('course-data', () => plainCache.clear());
// The text of authored passage text as a reader sees it, for labels and measurements:
// KaTeX's hidden MathML copy would otherwise repeat every expression.
export function plainText(text) {
  if (!text) return '';
  if (!/[`\\{]/.test(text)) return text;
  if (plainCache.has(text)) return plainCache.get(text);
  const element = studyText('span', '', text);
  for (const hidden of element.querySelectorAll('.katex-mathml')) hidden.remove();
  const result = element.textContent;
  if (plainCache.size >= PLAIN_CACHE_LIMIT) plainCache.delete(plainCache.keys().next().value);
  plainCache.set(text, result);
  return result;
}
const WIDTH_CACHE_LIMIT = 4000;
let measureContext = null, cachedUiFont = null, lastCanvasFont = '', widthFontsHooked = false;
const widthCache = new Map();
document.fonts?.addEventListener?.('loadingdone', () => { cachedUiFont = null; widthCache.clear(); });
export function measureTextWidth(text, size, weight = '') {
  if (!text) return 0;
  if (!widthFontsHooked && document.fonts?.status === 'loading') {
    widthFontsHooked = true;
    document.fonts.ready.then(() => { widthFontsHooked = false; cachedUiFont = null; widthCache.clear(); });
  }
  cachedUiFont ||= getComputedStyle(document.documentElement).getPropertyValue('--font-ui').trim() || 'sans-serif';
  const font = weight ? `${weight} ${size}px ${cachedUiFont}` : `${size}px ${cachedUiFont}`;
  const key = `${font}\0${text}`;
  if (widthCache.has(key)) return widthCache.get(key);
  measureContext ||= document.createElement('canvas').getContext('2d');
  if (lastCanvasFont !== font) { measureContext.font = font; lastCanvasFont = font; }
  const width = measureContext.measureText(text).width;
  if (widthCache.size >= WIDTH_CACHE_LIMIT) widthCache.delete(widthCache.keys().next().value);
  widthCache.set(key, width);
  return width;
}
export function answerRadio(name, option) {
  const radio = node('input'); radio.type = 'radio'; radio.name = name; radio.value = option.key;
  // Chromium omits MathML from the label. Keep the source so fractions and powers stay distinct.
  if (option.text.includes('\\(')) {
    radio.setAttribute('aria-label', option.text.replace(inlineMarkup,
      (_, code, math, term) => code ?? math ?? term));
  }
  return radio;
}
// A small bubble beside its trigger (a toggletip): one click or Enter shows it, Escape, a
// second click or moving on hides it. Terms, Recall chips and insights share it. The bubble
// is built on demand, so the text a trigger contributes elsewhere (labels, outlines) is its own.
let openTip = null;
const languageNames = new Intl.DisplayNames(['en'], { type: 'language' });
const followTip = () => openTip?.position?.();
document.addEventListener('scroll', followTip, { capture: true, passive: true });
window.addEventListener('resize', followTip);
document.addEventListener('pointerdown', event => { if (openTip && !openTip.wrap.contains(event.target)) openTip.close(); });
export function toggletip(trigger, fill, className = '') {
  const wrap = node('span', `term-tip${className ? ` ${className}` : ''}`);
  trigger.type = 'button'; trigger.setAttribute('aria-expanded', 'false');
  const tip = { wrap, close() {
    wrap.querySelector('.term-bubble')?.remove(); trigger.setAttribute('aria-expanded', 'false');
    if (openTip === tip) openTip = null;
  } };
  trigger.addEventListener('click', event => {
    event.preventDefault(); event.stopPropagation();
    if (openTip === tip) { tip.close(); return; }
    openTip?.close();
    const bubble = node('span', 'term-bubble'); bubble.setAttribute('role', 'status');
    fill(bubble); wrap.append(bubble);
    trigger.setAttribute('aria-expanded', 'true'); openTip = tip;
    if (className === 'annotation-tip') {
      tip.position = () => {
        const box = trigger.getBoundingClientRect();
        if (!trigger.isConnected || box.bottom < 0 || box.top > innerHeight) { tip.close(); return; }
        const left = Math.max(8, Math.min(box.left, innerWidth - bubble.offsetWidth - 8));
        const bottom = box.bottom + 6;
        const top = bottom + bubble.offsetHeight > innerHeight - 8
          ? Math.max(8, box.top - bubble.offsetHeight - 6) : bottom;
        bubble.style.left = `${left}px`; bubble.style.top = `${top}px`;
      };
      tip.position();
    }
  });
  wrap.addEventListener('keydown', event => {
    if (event.key === 'Escape' && openTip === tip) { event.preventDefault(); event.stopPropagation(); tip.close(); trigger.focus(); }
  });
  wrap.addEventListener('focusout', event => { if (openTip === tip && !wrap.contains(event.relatedTarget)) tip.close(); });
  wrap.append(trigger); return wrap;
}
// A listed term shows its form in each other language, then its gloss; a defined term adds
// that line above its definition. The trigger already shows the term, so no title repeats it.
function otherForms(bubble, listed) {
  for (const [language, form] of Object.entries(listed?.pair || {})) {
    const line = append(node('span', 'term-source'), node('span', 'term-source-language', languageNames.of(language)));
    const value = node('span', '', form); value.lang = language; line.append(value);
    bubble.append(line);
  }
}
function termTip(text) {
  const key = text.trim().toLowerCase();
  const listed = data.terms?.[key];
  const entry = data.definitions?.[key];
  if (entry) return toggletip(node('button', 'term', text), bubble => {
    otherForms(bubble, listed);
    bubble.append(studyText('span', 'term-statement', entry.statement));
    for (const condition of entry.conditions) bubble.append(studyText('span', 'term-condition', condition));
    const more = node('a', 'term-more', 'Open in Lessons'); setRoute(more, `#${entry.unit}/content${entry.block ? `/${entry.block}` : ''}`);
    bubble.append(more);
  });
  if (!listed) return document.createTextNode(text);
  return toggletip(node('button', 'term', text), bubble => {
    otherForms(bubble, listed);
    if (listed.meaning) bubble.append(node('span', '', listed.meaning));
  }, 'annotation-tip');
}
// One row of a workspace home's list: the item, its detail lines and, where progress is kept,
// its status. Study, Exercises and Lecture list their items the same way.
export function topicRow(href, title, details = [], status = '') {
  const link = node('a'); setRoute(link, href);
  link.append(append(node('span', 'topic-copy'), studyText('span', 'topic-title', title),
    ...details.map(detail => typeof detail === 'string' ? studyText('span', 'small', detail) : detail)));
  if (status) link.append(node('span', 'small topic-status', status));
  return append(node('li', 'topic-row'), link);
}
export function button(label, handler, className = '') {
  const element = node('button', className, label);
  element.type = 'button';
  element.addEventListener('click', handler);
  return element;
}
export function append(parent, ...children) { parent.append(...children); return parent; }
// Options side by side with one chosen: toggle buttons (`aria-pressed`) in a labelled group.
// With `collapsible`, choosing the open option again closes it, leaving none chosen. Arrow
// keys stay with the page, so they keep paging the guide or walkthrough the group belongs to.
export function segmented(label, options, onChange, { selected = null, collapsible = false } = {}) {
  const group = node('div', 'segmented'); group.setAttribute('role', 'group'); group.setAttribute('aria-label', label);
  let current = selected;
  const buttons = options.map(option => {
    const item = studyText('button', 'segment', option.label); item.type = 'button';
    item.dataset.value = option.value;
    item.addEventListener('click', () => choose(collapsible && current === option.value ? null : option.value));
    return item;
  });
  function show() { for (const item of buttons) item.setAttribute('aria-pressed', String(item.dataset.value === current)); }
  function choose(value) { if (value === current) return; current = value; show(); onChange(value); }
  group.append(...buttons); show();
  return { element: group, get value() { return current; }, set(value) { current = value; show(); } };
}
// Guide and Solution share one pill and one panel: a segment swaps the panel's content in
// place, and choosing the open segment again closes it. A place with only a Solution shows
// the one segment as a toggle.
export function pillPanel(label, segments, { selected = null, onChange = () => {} } = {}) {
  const box = node('div', 'pill-panel'), panel = node('div', 'disclosure-panel pill-content');
  panel.id = `pill-${++pills}`;
  let control;
  if (segments.length === 1) {
    const [only] = segments, toggle = studyText('button', 'segment', only.label);
    toggle.type = 'button'; toggle.setAttribute('aria-controls', panel.id);
    toggle.addEventListener('click', () => { const value = box.dataset.open ? null : only.value; show(value); onChange(value); });
    control = { element: append(node('div', 'segmented'), toggle), set() {} };
    control.mark = value => toggle.setAttribute('aria-expanded', String(value === only.value));
  } else {
    control = segmented(label, segments, value => { show(value); onChange(value); }, { selected, collapsible: true });
    control.mark = () => {};
  }
  const resolved = new Map();
  function contentOf(item, create) {
    if (!item) return null;
    if (typeof item.content !== 'function') return item.content;
    if (!resolved.has(item)) {
      if (!create) return null;
      resolved.set(item, item.content());
    }
    return resolved.get(item);
  }
  // Each content gets `open` and a `toggle` event as a disclosure's would, so what mounts on
  // opening (a video player) works in either.
  function show(value) {
    const segment = segments.find(item => item.value === value);
    const activeContent = contentOf(segment, true);
    for (const item of segments) {
      const open = item === segment;
      const content = open ? activeContent : contentOf(item, false);
      if (content && Boolean(content.open) !== open) { content.open = open; queueMicrotask(() => content.dispatchEvent(new Event('toggle'))); }
    }
    // Re-showing the open content leaves it attached, so focus inside it stays where it was.
    if (panel.firstChild !== activeContent) panel.replaceChildren(...(activeContent ? [activeContent] : []));
    panel.hidden = !segment; box.dataset.open = segment ? value : '';
    control.mark(value);
  }
  box.append(control.element, panel); show(selected);
  return { element: box, open(value) { control.set(value); show(value); } };
}
let pills = 0;
export function preparationDisclosure({ title, entries, noun }) {
  const more = node('details', 'disclosure pending-sheets');
  const count = `${entries.length} ${noun}${entries.length === 1 ? '' : 's'}`;
  more.append(append(node('summary'), node('span', 'topic-title', title), node('span', 'small pending-count', count)));
  more.append(append(node('ul', 'pending-sheet-list'), ...entries.map(entry => append(node('li'),
      node('span', 'pending-source', entry.title), ...entry.labels.map(label => node('span', 'small', label))))));
  return more;
}
// Options in a stable order per item, so the authored position never gives away the answer.
export function shuffled(items, seed) {
  const hash = text => { let value = 2166136261; for (const char of text) value = Math.imul(value ^ char.codePointAt(0), 16777619); return value >>> 0; };
  return [...items].sort((a, b) => hash(`${seed}:${a.key}`) - hash(`${seed}:${b.key}`) || (a.key < b.key ? -1 : 1));
}
// Destructive choices use one app dialog; Cancel has focus so Enter never confirms by accident.
export function confirmAction({ title, message, action, onConfirm, trigger }) {
  const dialog = node('dialog', 'confirm-dialog'), heading = node('h2', '', title);
  heading.id = `confirm-${crypto.randomUUID()}`; dialog.setAttribute('aria-labelledby', heading.id);
  const cancel = button('Cancel', () => dialog.close(), 'quiet');
  const confirm = button(action, () => { dialog.close(); onConfirm(); }, 'danger');
  dialog.append(heading, node('p', '', message), append(node('div', 'cluster dialog-actions'), cancel, confirm));
  dialog.addEventListener('close', () => { dialog.remove(); if (trigger?.isConnected) trigger.focus(); });
  document.body.append(dialog); dialog.showModal(); cancel.focus();
}
// The heading of a reading section, whatever its level.
export const SECTION_HEADING = '.section-heading > :is(h2, h3, h4, h5, h6)';
export function focusHeading(heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
export function scrollReadingTo(target) {
  // A stuck sticky bar reports where it is pinned, not where it sits; its parent starts there.
  const element = getComputedStyle(target).position === 'sticky' ? target.parentElement : target;
  // In the editor workspace the task panel scrolls on its own; phones scroll the page.
  const panel = element.closest('.ide-task');
  const scroller = panel || (matchMedia('(max-width: 799px)').matches ? null : element.closest('main'));
  const offset = () => element.getBoundingClientRect().top - (scroller ? scroller.getBoundingClientRect().top : 0)
    - (parseFloat(getComputedStyle(element).scrollMarginTop) || 0);
  if (scroller) scroller.scrollTo({ top: scroller.scrollTop + offset(), behavior: 'instant' });
  else element.scrollIntoView({ block: 'start' });
  holdInPlace(scroller || document.scrollingElement, offset);
}
const USER_SCROLL = ['wheel', 'touchstart', 'keydown', 'pointerdown'];
// WebKit has no scroll anchoring: a diagram above the target that finishes its layout after the
// jump would move the target, so keep it where it landed until the reader acts or a moment passes.
let stopHold = null;
function holdInPlace(scroller, offset) {
  stopHold?.();
  const wanted = offset();
  const observer = new ResizeObserver(() => {
    const drift = offset() - wanted;
    if (Math.abs(drift) >= 1) scroller.scrollTop += drift;
  });
  for (const child of (scroller === document.scrollingElement ? document.body : scroller).children) observer.observe(child);
  let timer = 0;
  const stop = () => {
    clearTimeout(timer);
    observer.disconnect();
    for (const type of USER_SCROLL) removeEventListener(type, stop, true);
    if (stopHold === stop) stopHold = null;
  };
  stopHold = stop;
  for (const type of USER_SCROLL) addEventListener(type, stop, { capture: true, passive: true });
  timer = setTimeout(stop, 2000);
}
let announcer;
// Announces a change whose visible element is replaced, such as advancing to the next card.
export function announce(message) {
  if (!announcer?.isConnected) {
    announcer = node('p', 'visually-hidden'); announcer.setAttribute('aria-live', 'polite'); document.body.append(announcer);
  }
  announcer.textContent = '';
  requestAnimationFrame(() => { announcer.textContent = message; });
}
// `locators` maps a source id to nodes, such as measured recording times, that replace its general locator.
// `pages` (such as "11" or "16-27") narrows the first source to the slides this passage uses.
// In the local preview, a stored copy of the source opens at that page; published sites never
// carry the local file.
export function sourcesNote(ids, sources, synthetic, title = '', locators = {}, pages = '', recordings = []) {
  const note = node('details', 'source-note citation');
  const trigger = node('summary'); trigger.setAttribute('aria-label', title ? `Sources for ${plainText(title)}` : 'Sources');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(svg.namespaceURI, 'path');
  path.setAttribute('d', 'M12 5C8 3 5 3 3 4v15c3-1 6-1 9 1m0-15c4-2 7-2 9-1v15c-3-1-6-1-9 1V5'); svg.append(path); trigger.append(svg);
  const panel = node('div', 'citation-panel');
  panel.append(node('div', 'citation-eyebrow', synthetic ? 'Template sources' : 'Sources'));
  const list = node('ul');
  for (const id of ids) {
    const source = sources[id]; if (!source) continue;
    const item = node('li'), label = source.title, page = id === ids[0] && pages ? pages : '';
    if (!synthetic && source.file && location.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(location.hostname)) {
      const link = node('a', '', label); link.href = `/${source.file}${page ? `#page=${page.split('-')[0]}` : ''}`;
      link.target = '_blank'; link.rel = 'noopener noreferrer'; item.append(link);
    } else if (synthetic || !source.url) item.append(node('span', '', label));
    else {
      const url = new URL(source.url); if (!['http:', 'https:'].includes(url.protocol)) continue;
      const link = node('a', '', label); link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer'; item.append(link);
    }
    if (locators[id]?.length) item.append(append(node('span', 'citation-locator citation-times'), ...locators[id]));
    else if (page) item.append(node('span', 'citation-locator', `${page.includes('-') ? 'pp.' : 'p.'} ${page.replace('-', '\u2013')}`));
    else if (source.locator) item.append(node('span', 'citation-locator', source.locator));
    list.append(item);
  }
  list.append(...recordings);
  panel.append(list); note.append(trigger, panel); note.hidden = !list.children.length;
  // Notes with time locators are specific to their place and never merge into a page citation.
  note.dataset.sources = recordings.length || Object.keys(locators).length || pages ? '' : ids.filter(id => sources[id]).sort().join(' ');
  note.addEventListener('keydown', event => {
    if (event.key === 'Escape' && note.open) { event.preventDefault(); event.stopPropagation(); note.open = false; trigger.focus(); }
  });
  note.addEventListener('focusout', event => { if (!note.contains(event.relatedTarget)) note.open = false; });
  return note;
}
// When every citation on a page names the same sources, the page cites them once, beside its
// eyebrow, and the repeated section citations are hidden. Later renders (another exercise step)
// call this again to hide their repeats too.
export function shareCitations(root, eyebrow) {
  const notes = () => [...root.querySelectorAll('.source-note:not(.page-citation)')].filter(note => !note.hidden);
  if (root.dataset.citations === undefined) {
    const found = notes(), keys = new Set(found.map(note => note.dataset.sources));
    root.dataset.citations = found.length > 1 && keys.size === 1 && !keys.has('') ? [...keys][0] : '';
    if (root.dataset.citations) pageCitation(found[0], eyebrow);
  }
  if (!root.dataset.citations) return;
  for (const note of notes()) if (note.dataset.sources === root.dataset.citations) note.hidden = true;
}
export function pageCitation(note, eyebrow, label = 'Sources for this page') {
  if (note.hidden) return;
  let row = eyebrow.parentElement;
  if (!row?.classList.contains('page-eyebrow')) { row = node('div', 'page-eyebrow'); eyebrow.replaceWith(row); row.append(eyebrow); }
  row.querySelector('.page-citation')?.remove();
  note.classList.add('page-citation'); note.hidden = false;
  note.querySelector('summary').setAttribute('aria-label', label);
  row.append(note);
}
document.addEventListener('pointerdown', event => {
  for (const note of document.querySelectorAll('.citation[open]')) if (!note.contains(event.target)) note.open = false;
});
