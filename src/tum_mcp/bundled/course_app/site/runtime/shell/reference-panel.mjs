import data from '../../data.mjs';
import { setRoute, node, studyText, append, sourcesNote, button } from './dom.mjs';
import { renderReading, renderBlockBody } from '../reading/reading.mjs';
import { iconButton, iconGlyph } from './navigation.mjs';

// A passage opened beside the task instead of in its place, so the step, drafts and scroll
// position stay where the student left them.
const wide = matchMedia('(min-width: 1200px)');
const REFERENCE = { min: 320, start: 440, reading: 480 };
let preferredWidth = REFERENCE.start;

// A single destination opens directly. A group opens a list in the same panel.
export function destinations(label, items, plural = label) {
  const multiple = items.length > 1;
  const control = button(multiple ? `${plural} (${items.length})` : label, () => {
    if (!multiple) return items[0].open(control);
    const body = node('div', 'passage-options reference-choices');
    for (const item of items) {
      const choice = button('', () => item.open(choice), 'recall-chip');
      if (item.label) choice.append(studyText('span', 'small', item.label));
      choice.append(studyText('span', '', item.title));
      body.append(choice);
    }
    openPanel({ title: plural, body }, control);
  }, 'recall-chip');
  control.setAttribute('aria-haspopup', 'dialog');
  if (!multiple) control.append(studyText('span', 'visually-hidden', ` · ${items[0].title}`));
  return control;
}

// Keep the actual controls alive while following a reference inside a reference.
function panelView({ eyebrow, title, sources, body, more, guide, dispose }, panel, back) {
  const view = document.createDocumentFragment(), heading = studyText('h2', '', title);
  heading.id = 'reference-panel-title'; panel.setAttribute('aria-labelledby', heading.id);
  const close = iconButton('Close', 'close', () => panel.close());
  const label = append(node('div', 'page-eyebrow'), node('p', 'small', eyebrow));
  if (sources) label.append(sources);
  const header = append(node('div', 'reference-panel-header'), append(node('div', ''), label, heading), close);
  if (!eyebrow && !sources && !back) {
    label.remove();
    header.classList.add('reference-index');
  }
  if (back) {
    const previous = button('Back', back, 'quiet reference-back');
    previous.prepend(iconGlyph('left'));
    label.prepend(previous);
  }
  const link = node('a', '', more?.label || '');
  if (more) setRoute(link, more.href);
  view.append(header);
  if (guide) {
    const group = node('div', 'recall-row passage-options');
    group.setAttribute('role', 'group'); group.setAttribute('aria-label', guide.name);
    const menu = guide.compact ? node('details', 'passage-menu') : null;
    if (menu && guide.browse) menu.open = true;
    const items = guide.labels.map((text, index) => {
      const item = button('', () => {
        const next = guide.read(index);
        for (const other of items) other.setAttribute('aria-pressed', String(other === item));
        label.querySelector('p').textContent = next.eyebrow; label.querySelector('.source-note')?.remove();
        if (next.sources) label.append(next.sources);
        heading.replaceChildren(...studyText('span', '', next.title).childNodes);
        body.replaceWith(next.body); body = next.body;
        setRoute(link, next.more.href);
        if (menu) { menu.open = false; menu.firstChild.focus({ preventScroll: true }); }
        panel.scrollTop = 0;
      }, 'recall-chip');
      item.append(studyText('span', '', text));
      item.setAttribute('aria-pressed', String(index === 0 && !guide.browse));
      return item;
    });
    group.append(...items);
    heading.setAttribute('aria-live', 'polite');
    if (menu) view.append(append(menu, node('summary', 'small', guide.name), group));
    else {
      header.classList.add('passage-header');
      header.append(group);
    }
  }
  view.append(body);
  if (more) view.append(append(node('p', 'small reference-panel-more'), link));
  return { view, close, dispose, href: more?.href, top: 0 };
}

let active;
export function openPanel(content, trigger) {
  if (!trigger.isConnected) return;
  if (active?.panel.open && active.panel.contains(trigger)) {
    active.push(content, trigger);
    return;
  }
  document.querySelector('dialog.reference-panel[open]')?.close();
  const panel = node('dialog', 'reference-panel');
  panel.setAttribute('aria-labelledby', 'reference-panel-title');
  const divider = node('div', 'reference-divider');
  divider.setAttribute('role', 'separator'); divider.setAttribute('aria-orientation', 'vertical');
  divider.setAttribute('aria-label', 'Resize reference'); divider.tabIndex = 0;
  divider.setAttribute('aria-valuemin', String(REFERENCE.min));
  divider.setAttribute('aria-description', 'Drag to resize. Double-click to reset.');
  const stack = [];
  let current = panelView(content, panel);
  panel.append(divider, current.view);
  function back() {
    current.dispose?.();
    current = stack.pop();
    panel.replaceChildren(divider, current.view);
    current.focus.focus({ preventScroll: true });
    panel.scrollTop = current.top;
  }
  function push(next, focus) {
    if (next.more && [current, ...stack].some(item => item.href === next.more.href)) {
      next.dispose?.();
      while (current.href !== next.more.href) back();
      return;
    }
    const fresh = panelView(next, panel, back);
    current.top = panel.scrollTop;
    current.focus = focus;
    while (divider.nextSibling) current.view.append(divider.nextSibling);
    stack.push(current);
    current = fresh;
    panel.append(current.view);
    current.close.focus({ preventScroll: true });
    panel.scrollTop = 0;
  }
  active = { panel, push };
  panel.addEventListener('click', event => {
    if (event.target.closest('a[data-route]') && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey)
      trigger.dispatchEvent(new Event('reference-leave', { bubbles: true }));
  });
  const root = document.documentElement, main = document.querySelector('.main');
  let width, dragOffset;
  function setWidth(wanted, remember = false) {
    const available = root.clientWidth - main.getBoundingClientRect().left;
    const max = Math.max(REFERENCE.min, Math.floor(available - REFERENCE.reading));
    width = Math.min(max, Math.max(REFERENCE.min, wanted));
    root.style.setProperty('--reference-width', `${width}px`);
    divider.setAttribute('aria-valuemax', String(max));
    divider.setAttribute('aria-valuenow', String(width));
    if (remember) preferredWidth = width;
  }
  divider.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !event.isPrimary) return;
    event.preventDefault();
    divider.focus({ preventScroll: true });
    divider.setPointerCapture(event.pointerId);
    dragOffset = event.clientX - panel.getBoundingClientRect().left;
  });
  divider.addEventListener('pointermove', event => {
    if (wide.matches && divider.hasPointerCapture(event.pointerId)) {
      setWidth(Math.round(root.clientWidth - event.clientX + dragOffset), true);
    }
  });
  divider.addEventListener('keydown', event => {
    const step = { ArrowLeft: 16, ArrowRight: -16 }[event.key];
    if (step) { event.preventDefault(); setWidth(width + step, true); }
  });
  divider.addEventListener('dblclick', () => setWidth(REFERENCE.start, true));

  const refreshWidth = () => {
    if (panel.open && wide.matches) setWidth(preferredWidth);
  };
  const outline = new MutationObserver(refreshWidth);
  // A desktop student can page to a new question while Recall is still open.
  // Never leave the previous question's guide beside it.
  const owner = trigger.closest('.main');
  const removed = owner && new MutationObserver(() => {
    if (!trigger.isConnected || trigger.closest('[hidden]')) panel.close();
  });
  removed?.observe(main, { childList: true, subtree: true });
  // Returning focus can scroll the page; the student comes back to exactly where they were.
  const scroller = main.scrollHeight > main.clientHeight ? main : document.scrollingElement;
  const top = scroller.scrollTop;
  const anchor = trigger.getBoundingClientRect().top;
  let moved = false;
  const host = trigger.closest(':fullscreen, dialog:modal') || document.body;
  const lifecycle = new AbortController();
  for (const event of ['wheel', 'touchmove', 'keydown']) {
    main.addEventListener(event, () => { moved = true; }, { signal: lifecycle.signal });
  }
  const show = () => {
    const focused = document.activeElement;
    if (panel.open) panel.close();
    if (wide.matches) {
      setWidth(preferredWidth);
      panel.show();
    } else panel.showModal();
    const target = panel.contains(focused) && (wide.matches || focused !== divider) ? focused : current.close;
    target.focus({ preventScroll: true });
  };
  panel.addEventListener('close', () => {
    if (panel.open) return;
    if (active?.panel === panel) active = null;
    for (const item of [current, ...stack]) item.dispose?.();
    lifecycle.abort();
    outline.disconnect();
    removed?.disconnect();
    panel.remove();
    if (document.querySelector('dialog.reference-panel[open]')) return;
    if (trigger.isConnected && !trigger.closest('[hidden]')) {
      trigger.focus({ preventScroll: true });
      if (!moved) scroller.scrollTo({ top, behavior: 'instant' });
    }
  }, { signal: lifecycle.signal });
  panel.addEventListener('keydown', event => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); panel.close(); } });
  addEventListener('hashchange', () => panel.close(), { signal: lifecycle.signal });
  addEventListener('resize', refreshWidth, { signal: lifecycle.signal });
  wide.addEventListener('change', () => { if (panel.open) show(); }, { signal: lifecycle.signal });
  host.append(panel);
  if (host !== document.body) {
    host.addEventListener('close', () => panel.close(), { signal: lifecycle.signal });
    document.addEventListener('fullscreenchange', () => panel.close(), { signal: lifecycle.signal });
  }
  show();
  if (wide.matches && owner && host === document.body) {
    scroller.scrollBy({ top: trigger.getBoundingClientRect().top - anchor, behavior: 'instant' });
  }
  outline.observe(root, { attributeFilter: ['data-outline'] });
}

// The section a block opens, as Study shows it: the block, its untitled continuations
// (formula, figure, derivation) and deeper subsections, up to the next heading at its level.
function sectionBlocks(unit, block) {
  const start = unit.blocks.findIndex(item => item === block || (block.key && item.key === block.key));
  if (start < 0 || !block.title) return [block];
  const level = block.level || 1, blocks = [block];
  for (const next of unit.blocks.slice(start + 1)) {
    if (next.title && next.kind !== 'definition' && (next.level || 1) <= level) break;
    blocks.push(next);
  }
  return blocks;
}

// The panel's title already cites the section's opening, so its own citation goes.
function withoutOpeningCitation(body) {
  body.querySelector('.read-section .section-heading .source-note')?.remove();
  return body;
}

// One Study section under the panel's own title; a whole unit keeps its section titles.
function passage({ unit, block, label, cue }, position = '') {
  const title = label || block?.title || block?.term || unit.title;
  const section = block && sectionBlocks(unit, block);
  // The title cites the section's opening (the block and its untitled continuations) once;
  // its subsections keep their own citations.
  const cut = section ? section.findIndex((item, i) => i > 0 && item.title) : -1;
  const head = section ? section.slice(0, cut < 0 ? section.length : cut) : [];
  const cited = [...new Set(head.flatMap(item => item.sources || []))];
  const address = block?.key || section?.find(item => item.key)?.key;
  const content = {
    eyebrow: position + (title === unit.title ? 'Lesson' : unit.title), title,
    sources: block && sourcesNote(cited, data.sources, data.course.synthetic, title, {}, block.pages),
    body: !block ? renderReading({ blocks: unit.blocks }, { withVideo: false })
      : section.length > 1 ? withoutOpeningCitation(renderReading({ blocks: [{ ...block, title: undefined }, ...section.slice(1)] }, { withVideo: false }))
      : append(node('div', 'reading-material'), renderBlockBody(block, { term: false })),
    more: { label: 'Open in Lessons', href: `#${unit.key}/content${address ? `/${address}` : ''}` },
  };
  if (cue) content.body = append(node('div'), studyText('p', 'passage-cue', cue), content.body);
  return content;
}

export function openReference(unit, block, trigger, passages = []) {
  if (!passages.length) return openPanel(passage({ unit, block }), trigger);
  const related = passages[0].suggested !== false;
  const compact = !related || passages.length > 3 || passages.some(item => item.label.length > 42);
  const read = index => {
    const current = passages[index];
    const position = `${index + 1} of ${passages.length}`;
    const content = passage(current, related && passages.length > 1 ? position + ' · ' : '');
    if (!compact && passages.length > 1) {
      content.eyebrow = `Recall · ${position}`;
      content.title = current.unit.title;
    }
    return content;
  };
  const guide = passages.length > 1 && {
    name: related ? 'Related passages' : 'Lesson sections',
    compact, browse: !related,
    labels: passages.map(item => item.label), read,
  };
  // With no reliable match, present the lesson index as an index, not as a
  // sequence of required readings. Do not select an arbitrary first section.
  const initial = guide?.browse ? passage({ unit }) : read(0);
  openPanel({ ...initial, guide }, trigger);
}
