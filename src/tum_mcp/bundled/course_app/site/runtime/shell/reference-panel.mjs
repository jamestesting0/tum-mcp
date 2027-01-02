import { exerciseTargets, patternTarget } from '../exam/exam-entry.mjs';
import { lectureTarget, linkedLectures } from '../lecture/lectures.mjs';
import data from '../../data.mjs';
import { askAvailable, askTarget, setRoute, node, studyText, append, sourcesNote, button } from './dom.mjs';
import { renderReading } from '../reading/reading.mjs';
import { iconButton, iconGlyph } from './navigation.mjs';

// A passage opened beside the task instead of in its place, so the step, drafts and scroll
// position stay where the student left them.
const wide = matchMedia('(min-width: 1200px)');
const REFERENCE = { min: 320, start: 440, reading: 480 };
let preferredWidth = REFERENCE.start;

// A single destination opens directly. A group opens a list in the same panel.
export function destinations(label, items, plural = label, neutral = false) {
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
  if (!multiple && !neutral) control.append(studyText('span', 'visually-hidden', ` · ${items[0].title}`));
  return control;
}

// Keep the actual controls alive while following a reference inside a reference.
function panelView({ eyebrow, title, sources, body, more, guide, dispose, target }, panel, back) {
  const view = document.createDocumentFragment(), heading = studyText('h2', '', title);
  heading.id = 'reference-panel-title'; panel.setAttribute('aria-labelledby', heading.id);
  const inline = panel.classList.contains('reference-inline');
  const close = inline ? button('', back || (() => panel.close()), 'quiet reference-return')
    : iconButton('Close', 'close', () => panel.close());
  if (inline) {
    close.append(iconGlyph('left'), node('span', '', back ? 'Back' : 'Back to ' + panel.dataset.origin));
    view.append(close);
  }
  const label = append(node('div', 'page-eyebrow'), node('p', 'small', eyebrow));
  if (sources) label.append(sources);
  const header = append(node('div', 'reference-panel-header'), append(node('div', ''), label, heading));
  if (!inline) {
    if (askAvailable) header.append(iconButton('Ask agent', 'sparkle', () => askTarget(null, 'open')));
    header.append(close);
  }
  if (!eyebrow && !sources && !back) {
    label.remove();
    header.classList.add('reference-index');
  }
  if (back && !inline) {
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
        positionPanel(panel, next.target);
        askTarget(next.target || body, 'replace');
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
  return { view, close, dispose, get href() { return link.dataset.route; }, top: 0, target };
}

function alignTarget(panel, target) {
  const header = panel.querySelector('.reference-return, .reference-panel-header');
  const top = header && getComputedStyle(header).position === 'sticky' ? header.offsetHeight : 0;
  panel.scrollTop += target.getBoundingClientRect().top - panel.getBoundingClientRect().top - top - 12;
}

function positionPanel(panel, target) {
  if (!target) { panel.scrollTop = 0; return; }
  alignTarget(panel, target);
  target.tabIndex = -1;
  target.focus({ preventScroll: true });
}

let active;
export function openPanel(content, trigger) {
  if (!trigger.isConnected) return;
  if (active?.panel.open && active.panel.contains(trigger)) {
    active.push(content, trigger);
    return;
  }
  document.querySelector('dialog.reference-panel[open]')?.close();
  const slot = trigger.closest('[data-reference-host]');
  const panel = node('dialog', 'reference-panel');
  if (slot) {
    panel.classList.add('reference-inline');
    panel.dataset.origin = slot.getAttribute('aria-label');
  }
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
    askTarget(panel, 'back');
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
    askTarget(current.target || panel, 'push');
    current.close.focus({ preventScroll: true });
    positionPanel(panel, current.target);
  }
  active = { panel, push };
  panel.addEventListener('click', event => {
    if (event.target.closest('a[data-route]') && !event.defaultPrevented && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
      trigger.dispatchEvent(new Event('reference-leave', { bubbles: true }));
      panel.close();
    }
  });
  function dispose() {
    if (active?.panel === panel) { active = null; askTarget(panel, 'close'); }
    for (const item of [current, ...stack]) item.dispose?.();
    panel.remove();
  }
  panel.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    event.preventDefault(); event.stopPropagation();
    if (slot && stack.length) back(); else panel.close();
  });
  // An existing reading pane owns its size, scrolling and lifetime. Keep the
  // entry mounted so its disclosures and keyboard position survive the visit.
  if (slot) {
    const top = slot.scrollTop;
    // Rotation and typesetting can change the height of all the material above
    // a question. Keep it aligned until the student starts reading or working.
    const reflow = new ResizeObserver(() => {
      if (panel.open && content.target?.isConnected) alignTarget(panel, content.target);
    });
    if (content.target) {
      reflow.observe(panel);
      reflow.observe(content.body);
      for (const event of ['pointerdown', 'wheel', 'touchmove', 'keydown']) {
        panel.addEventListener(event, () => reflow.disconnect(), { once: true });
      }
    }
    panel.addEventListener('close', () => {
      reflow.disconnect();
      dispose();
      if (!trigger.isConnected || !slot.hasAttribute('data-reference-host') || slot.querySelector('dialog[open]')) return;
      slot.scrollTop = top;
      trigger.focus({ preventScroll: true });
    }, { once: true });
    slot.append(panel);
    panel.show();
    askTarget(current.target || panel, 'reference');
    current.close.focus({ preventScroll: true });
    positionPanel(panel, current.target);
    return;
  }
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
    dispose();
    lifecycle.abort();
    outline.disconnect();
    removed?.disconnect();
    if (document.querySelector('dialog.reference-panel[open]')) return;
    if (trigger.isConnected && !trigger.closest('[hidden]')) {
      trigger.focus({ preventScroll: true });
      if (!moved) scroller.scrollTo({ top, behavior: 'instant' });
    }
  }, { signal: lifecycle.signal });
  addEventListener('hashchange', () => panel.close(), { signal: lifecycle.signal });
  addEventListener('resize', refreshWidth, { signal: lifecycle.signal });
  wide.addEventListener('change', () => { if (panel.open) show(); }, { signal: lifecycle.signal });
  host.append(panel);
  if (host !== document.body) {
    host.addEventListener('close', () => panel.close(), { signal: lifecycle.signal });
    document.addEventListener('fullscreenchange', () => panel.close(), { signal: lifecycle.signal });
  }
  show();
  askTarget(current.target || panel, 'reference');
  positionPanel(panel, current.target);
  if (wide.matches && owner && host === document.body) {
    scroller.scrollBy({ top: trigger.getBoundingClientRect().top - anchor, behavior: 'instant' });
  }
  outline.observe(root, { attributeFilter: ['data-outline'] });
}

// Where else this topic is worked on, derived from links authors already made: the lecture's
// notes, exercises that build on the topic and exam patterns whose cheatsheet entries cite it.
export function relatedWork(unit) {
  const row = node('div', 'recall-row related-work');
  const notes = linkedLectures(unit);
  if (notes.length) row.append(destinations('Lecture', notes.map(lectureTarget), 'Lectures'));
  const work = exerciseTargets((data.exercises?.sets || []).flatMap(group => group.exercises
    .filter(exercise => exercise.prerequisites.some(item => item.unit === unit.key))
    .map(exercise => ({ set: group.key, exercise: exercise.key }))));
  if (work.length) row.append(destinations('Exercise', work, 'Exercises'));
  const tested = new Set((data.exam?.concepts || []).filter(concept => concept.units?.includes(unit.key) || concept.passages?.some(item => item.unit === unit.key)).map(concept => concept.key));
  const patterns = (data.exam?.patterns || []).filter(pattern => pattern.concepts.some(key => tested.has(key)));
  if (patterns.length) row.append(destinations('Exam pattern', patterns.map(pattern => patternTarget(pattern)), 'Exam patterns'));
  return row.childNodes.length ? row : null;
}

// Keep the full lesson available around the cited block. Practice in a reference
// has its own view state, so it cannot change the attempt underneath the panel.
function passage({ unit, block, label, cue }, position = '') {
  const title = label || block?.title || block?.term || unit.title;
  const body = node('div', 'reference-lesson');
  if (unit.summary) body.append(studyText('p', 'unit-summary', unit.summary));
  if (unit.objectives?.length) body.append(append(node('ul', 'objectives'), ...unit.objectives.map(item => studyText('li', '', item.text))));
  const reading = renderReading(unit, { withVideo: false, depth: 2 });
  const related = relatedWork(unit);
  if (related) body.append(related);
  body.append(reading);
  const target = block?.key && [...reading.querySelectorAll('[data-block]')].find(item => item.dataset.block === block.key);
  let start = target;
  const sources = target?.closest('.read-section')?.querySelector('.section-heading .source-note');
  sources?.remove();
  if (target?.matches('.read-section') && title === block.title) {
    target.querySelector('.section-heading :is(h2,h3,h4,h5,h6)')?.classList.add('visually-hidden');
  }
  if (cue) {
    const hint = studyText('p', 'passage-cue', cue);
    if (start) start.before(hint); else body.prepend(hint);
    start = hint;
  }
  const ui = { card: 0, question: 0, revealed: false, answers: new Map(), embedded: true };
  const progress = { cards: {}, questions: {} };
  const record = (kind, key, answer) => { progress[kind][key] = answer; };
  function activity(name, render) {
    const details = append(node('details', 'disclosure'), node('summary', '', name));
    details.addEventListener('toggle', async () => {
      if (details.open && details.childElementCount === 1) {
        const view = await render();
        if (details.childElementCount === 1) details.append(view(unit, ui, progress, record));
      }
    });
    body.append(details);
  }
  if (unit.flashcards?.length) activity('Flashcards', async () => (await import('../study/flashcards.mjs')).renderFlashcards);
  if (unit.questions?.length) activity('Practice', async () => (await import('../study/learning.mjs')).renderPractice);
  return {
    eyebrow: position + (title === unit.title ? 'Lesson' : unit.title), title, body, sources, target: start,
    more: { label: 'Open in Lessons', href: `#${unit.key}/content${block?.key ? `/${block.key}` : ''}` },
  };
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
