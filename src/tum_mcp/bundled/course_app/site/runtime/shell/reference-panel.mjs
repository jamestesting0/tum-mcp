import data from '../../data.mjs';
import { setRoute, node, studyText, append, sourcesNote, button } from './dom.mjs';
import { renderReading, renderBlockBody } from '../reading/reading.mjs';
import { iconButton } from './navigation.mjs';

// A passage opened beside the task instead of in its place, so the step, drafts and scroll
// position stay where the student left them.
const wide = matchMedia('(min-width: 1200px)');
const REFERENCE = { min: 320, start: 440, reading: 480 };
let preferredWidth = REFERENCE.start;

export function openPanel({ eyebrow, title, sources, body, more, guide }, trigger) {
  document.querySelector('dialog.reference-panel[open]')?.close();
  const panel = node('dialog', 'reference-panel'), heading = studyText('h2', '', title);
  heading.id = 'reference-panel-title'; panel.setAttribute('aria-labelledby', heading.id);
  const close = iconButton('Close', 'close', () => panel.close());
  const label = append(node('div', 'page-eyebrow'), node('p', 'small', eyebrow));
  if (sources) label.append(sources);
  const header = append(node('div', 'reference-panel-header'), append(node('div', ''), label, heading), close);
  const link = node('a', '', more.label); setRoute(link, more.href);
  const divider = node('div', 'reference-divider');
  divider.setAttribute('role', 'separator'); divider.setAttribute('aria-orientation', 'vertical');
  divider.setAttribute('aria-label', 'Resize reference'); divider.tabIndex = 0;
  divider.setAttribute('aria-valuemin', String(REFERENCE.min));
  divider.setAttribute('aria-description', 'Drag to resize. Double-click to reset.');
  panel.append(divider, header);
  if (guide) {
    const group = node('div', 'recall-row passage-options');
    group.setAttribute('role', 'group'); group.setAttribute('aria-label', guide.name);
    const menu = guide.compact ? node('details', 'passage-menu') : null;
    if (menu && guide.browse) menu.open = true;
    const items = guide.labels.map((text, index) => {
      const item = button('', () => {
        const next = guide.read(index);
        for (const other of items) other.setAttribute('aria-pressed', String(other === item));
        label.replaceChildren(node('p', 'small', next.eyebrow));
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
    if (menu) panel.append(append(menu, node('summary', 'small', guide.name), group));
    else {
      header.classList.add('passage-header');
      header.append(group);
    }
  }
  panel.append(body, append(node('p', 'small reference-panel-more'), link));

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
  const owner = trigger.closest('.practice-question, .feedback-actions');
  const removed = owner && new MutationObserver(() => {
    if (!trigger.isConnected || trigger.closest('[hidden]')) panel.close();
  });
  removed?.observe(main, { childList: true, subtree: true });
  // Returning focus can scroll the page; the student comes back to exactly where they were.
  const scroller = main.scrollHeight > main.clientHeight ? main : document.scrollingElement;
  const top = scroller.scrollTop;
  const lifecycle = new AbortController();
  const show = () => {
    const focused = document.activeElement;
    if (panel.open) panel.close();
    if (wide.matches) {
      setWidth(preferredWidth);
      panel.show();
    } else panel.showModal();
    const target = panel.contains(focused) && (wide.matches || focused !== divider) ? focused : close;
    target.focus({ preventScroll: true });
  };
  panel.addEventListener('close', () => {
    if (panel.open) return;
    lifecycle.abort();
    outline.disconnect();
    removed?.disconnect();
    panel.remove();
    if (document.querySelector('dialog.reference-panel[open]')) return;
    if (trigger.isConnected && !trigger.closest('[hidden]')) {
      trigger.focus({ preventScroll: true });
      scroller.scrollTo({ top, behavior: 'instant' });
    }
  }, { signal: lifecycle.signal });
  panel.addEventListener('keydown', event => { if (event.key === 'Escape') { event.preventDefault(); panel.close(); } });
  addEventListener('hashchange', () => panel.close(), { signal: lifecycle.signal });
  addEventListener('resize', refreshWidth, { signal: lifecycle.signal });
  wide.addEventListener('change', () => { if (panel.open) show(); }, { signal: lifecycle.signal });
  document.body.append(panel);
  show();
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
