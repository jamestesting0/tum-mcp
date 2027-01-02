import data from '../../data.mjs';
import { askTarget, node, svgNode, button, append, studyText } from './dom.mjs';
import { renderCode, codeEditor, codeFile, languageName, lineSet } from '../reading/code.mjs';
import { iconButton } from './navigation.mjs';

// A light code project for a programming exercise: a file tree, tabs for open files,
// read-only files with line numbers and editable files whose drafts stay in this browser.
const span = value => {
  if (!value) return null;
  const [first, last = first] = String(value).split('-').map(Number);
  return { first, last };
};
const icon = d => { const svg = svgNode('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true', focusable: 'false' }); svg.append(svgNode('path', { d })); return svg; };
const ICON = {
  file: 'M4 1.5h5l3.5 3.5v9.5h-8.5zM9 1.5V5h3.5',
  folder: 'M1.5 3.5h4.5l1.5 1.5h7v8.5h-13z',
  close: 'M4.5 4.5l7 7M11.5 4.5l-7 7',
  tree: 'M2 3h12v10H2zM6 3v10',
  task: 'M2 4.5l1.5 1.5L6 3.5M8.5 5h5.5M2 10.5l1.5 1.5L6 9.5M8.5 11h5.5',
  edit: 'M10.5 2.5l3 3-7.5 7.5H3v-3z',
};
export const fileIcon = kind => icon(ICON[kind]);
const unsaved = new Map();
function readDrafts(key) {
  if (unsaved.has(key)) return unsaved.get(key);
  try { const value = JSON.parse(localStorage.getItem(key)); return value && typeof value === 'object' && !Array.isArray(value) ? value : null; }
  catch { return null; }
}

// Ask the project on this page that holds `path` to open it, optionally at `lines` and in its
// solved version. A project in the editor workspace moves its own panel, never the page.
export function openInWorkspace(path, lines, { solution = false } = {}) {
  const scope = document.activeElement?.closest('.reference-panel') || document;
  const target = [...scope.querySelectorAll('.project')].find(item => item.workspace?.has(path));
  if (!target) return false;
  target.workspace.open(path, lines, { solution });
  const workspace = target.closest('.ide');
  if (workspace?.ide) workspace.ide.reveal('code');
  else target.scrollIntoView({ block: 'start', behavior: 'smooth' });
  return true;
}
const spanSet = spans => new Set((spans || []).flatMap(([first, last]) => Array.from({ length: last - first + 1 }, (_, index) => first + index)));
const TREE = { min: 160, max: 320, start: 220 };

// Notes on a solved file, as in a guide: choosing a section, by its gutter dot or its lines, tints
// the lines and opens its note under them with the step that writes it and a way through the
// file's other notes. Each stop is { first, last, note, step }; `step` is { key, label, prompt }.
function explain(listing, stops, onStep) {
  const rows = [...listing.querySelector('.code-editor-gutter').children];
  const view = listing.querySelector('.code-editor-view'), codeLines = [...view.querySelectorAll('.code-line')];
  const lines = stop => stop.first === stop.last ? `line ${stop.first}` : `lines ${stop.first}–${stop.last}`;
  const dots = stops.map((stop, index) => {
    const dot = button('', () => choose(open === index ? -1 : index), 'quiet code-note-dot');
    dot.setAttribute('aria-label', `Explain ${lines(stop)}`); dot.setAttribute('aria-expanded', 'false');
    rows[stop.first - 1].prepend(dot);
    for (let number = stop.first; number <= stop.last; number++) codeLines[number - 1].classList.add('explained');
    return dot;
  });
  // One card moves between sections; moving it drops focus, so `choose` puts focus back.
  const text = node('span', 'code-note-text'), step = button('', () => onStep(stops[open].step.key), 'quiet code-note-step');
  const count = node('span', 'code-note-count');
  const prev = iconButton('Previous note', 'left', () => choose(open - 1));
  const next = iconButton('Next note', 'right', () => choose(open + 1));
  const card = append(node('span', 'code-note-card'), text, append(node('span', 'code-note-foot'), step, append(node('span', 'code-note-nav'), prev, count, next)));
  card.setAttribute('role', 'note'); card.tabIndex = -1;
  // The gutter keeps a gap as tall as the card, so its numbers stay level with their lines.
  const gap = node('span', 'code-gutter-gap');
  const fit = () => {
    if (!card.isConnected) return;
    const style = getComputedStyle(card);
    gap.style.height = `${card.offsetHeight + parseFloat(style.marginTop) + parseFloat(style.marginBottom)}px`;
  };
  const fitObserver = new ResizeObserver(() => {
    if (!listing.isConnected) { fitObserver.disconnect(); return; }
    fit();
  });
  fitObserver.observe(card);
  let open = -1;
  function choose(index) {
    const before = stops[open];
    if (before) for (let number = before.first; number <= before.last; number++) { codeLines[number - 1].classList.remove('marked'); rows[number - 1].classList.remove('marked'); }
    dots.forEach((dot, at) => dot.setAttribute('aria-expanded', String(at === index)));
    const focused = card.contains(document.activeElement) ? document.activeElement : null;
    open = index;
    const stop = stops[index];
    if (!stop) { card.remove(); gap.remove(); return; }
    for (let number = stop.first; number <= stop.last; number++) { codeLines[number - 1].classList.add('marked'); rows[number - 1].classList.add('marked'); }
    text.replaceChildren(studyText('span', '', stop.note));
    step.hidden = !stop.step || !onStep;
    if (stop.step) step.replaceChildren(node('span', 'code-note-step-label', `Step ${stop.step.label} · `), studyText('span', '', stop.step.prompt));
    count.textContent = `${index + 1} / ${stops.length}`;
    prev.disabled = index === 0; next.disabled = index === stops.length - 1;
    // After the line break that ends the section's last line; before it, the break would open an empty line.
    const last = codeLines[stop.last - 1];
    (last.nextSibling?.nodeType === Node.TEXT_NODE ? last.nextSibling : last).after(card);
    rows[stop.last - 1].after(gap); fit();
    // An arrow disabled at the end of the notes hands focus to the other one.
    if (focused) (focused.disabled ? (focused === next ? prev : next) : focused).focus({ preventScroll: true });
    // Scrolled by hand: scrollIntoView would also scroll the code sideways to a long line's start.
    const port = listing.parentElement, box = port.getBoundingClientRect();
    const top = codeLines[stop.first - 1].getBoundingClientRect().top, bottom = card.getBoundingClientRect().bottom + parseFloat(getComputedStyle(card).marginBottom);
    if (top < box.top) port.scrollTop -= box.top - top;
    else if (bottom > box.bottom) port.scrollTop += Math.min(bottom - box.bottom, top - box.top);
  }
  view.addEventListener('click', event => {
    // Selecting code to copy it is not a choice.
    if (card.contains(event.target) || String(getSelection())) return;
    const number = Number(event.target.closest('.code-line')?.dataset.line);
    const index = stops.findIndex(stop => number >= stop.first && number <= stop.last);
    if (index < 0) return;
    choose(index === open ? -1 : index);
    // The card takes focus, so Up, Down and Esc work after a click on the code too.
    if (open >= 0) card.focus({ preventScroll: true });
  });
  // Hovering an explained section tints all of it, showing what a click will open.
  let hovered = [];
  const hover = stop => {
    hovered.forEach(line => line.classList.remove('hovered'));
    hovered = stop ? codeLines.slice(stop.first - 1, stop.last) : [];
    hovered.forEach(line => line.classList.add('hovered'));
  };
  view.addEventListener('pointerover', event => {
    const number = Number(event.target.closest?.('.code-line')?.dataset.line);
    hover(card.contains(event.target) ? null : stops.find(stop => number >= stop.first && number <= stop.last));
  });
  view.addEventListener('pointerleave', () => hover(null));
  listing.addEventListener('keydown', event => {
    if (!card.contains(event.target) && !dots.includes(event.target)) return;
    if (event.key === 'Escape' && open >= 0) { const dot = dots[open]; choose(-1); dot.focus(); event.preventDefault(); return; }
    const move = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!move || open < 0) return;
    event.preventDefault(); event.stopPropagation();
    choose(Math.min(stops.length - 1, Math.max(0, open + move)));
  });
  return choose;
}

// `ide` places the project in the editor workspace: the workspace owns the tree's visibility,
// the tree resizes by its divider, and opening a file from the tree reports it. `ide.notes` maps a
// solved file's path to its explained sections, and `ide.onStep` opens the step that writes one.
export function renderFiles(block, ide = null) {
  const files = new Map(block.files.map(file => [file.path, file]));
  const prefix = `course-app:${data.course.identity}:files:`;
  const legacy = `${prefix}v1:${block.key}`;
  const key = ide ? `${prefix}v2:${ide.exerciseKey}:${block.key}` : legacy;
  const stored = readDrafts(key);
  const older = ide ? readDrafts(legacy) : null;
  const shared = older && data.exercises?.sets.flatMap(group => group.exercises)
    .some(exercise => exercise.key !== ide.exerciseKey && exercise.statement.some(item => item.kind === 'files' && item.key === block.key));
  const drafts = stored || (shared ? {} : older) || {};
  const content = path => typeof drafts[path] === 'string' ? drafts[path] : files.get(path).code;
  const warning = node('p', 'notice', 'Draft not saved. Copy your code before closing or reloading this page.');
  warning.setAttribute('role', 'status'); warning.hidden = !unsaved.has(key);
  function save() {
    try { localStorage.setItem(key, JSON.stringify(drafts)); unsaved.delete(key); }
    catch { unsaved.set(key, drafts); }
    warning.hidden = !unsaved.has(key);
  }
  const root = node('div', 'project'); root.dataset.workspace = block.key;
  root.setAttribute('role', 'region'); root.setAttribute('aria-label', `Code workspace: ${block.description}`);
  const defaultStart = block.open || block.files.find(file => file.editable)?.path || block.files[0].path;
  const start = ide?.initialFile && files.has(ide.initialFile) ? ide.initialFile : defaultStart;
  let open = start === defaultStart ? [defaultStart] : [defaultStart, start], active = start, marked = new Set(), chooseNote = null;
  const solved = new Set();

  // Folders first, then files, alphabetically; a single top folder chain stays open.
  const tree = { folders: new Map(), files: [] };
  for (const file of block.files) {
    const parts = file.path.split('/'); let level = tree;
    for (const part of parts.slice(0, -1)) { if (!level.folders.has(part)) level.folders.set(part, { folders: new Map(), files: [] }); level = level.folders.get(part); }
    level.files.push(file);
  }
  const fileButtons = new Map();
  function branch(level, depth) {
    const list = node('ul', 'project-tree-list');
    for (let [name, child] of [...level.folders].sort(([a], [b]) => a.localeCompare(b))) {
      // A chain of single folders reads as one row, as in src/de/tum/in/ase.
      while (child.folders.size === 1 && !child.files.length) { const [[next, inner]] = child.folders; name = `${name}/${next}`; child = inner; }
      const folder = node('details', 'project-folder'); folder.open = true;
      const summary = append(node('summary'), icon(ICON.folder), node('span', 'project-file-name', name)); summary.style.setProperty('--depth', depth);
      folder.append(summary, branch(child, depth + 1));
      list.append(append(node('li'), folder));
    }
    for (const file of [...level.files].sort((a, b) => a.path.localeCompare(b.path))) {
      const name = file.path.split('/').pop();
      const control = button('', () => { show(file.path); if (ide) ide.onOpen?.(file.path); else if (narrow.matches) setTree(false); }, 'project-file');
      control.style.setProperty('--depth', depth);
      control.append(icon(ICON.file), node('span', 'project-file-name', name));
      if (file.editable) { const mark = icon(ICON.edit); mark.classList.add('project-editable'); control.append(mark); }
      control.setAttribute('aria-description', file.editable ? `${file.path} (editable)` : file.path);
      fileButtons.set(file.path, control);
      list.append(append(node('li'), control));
    }
    return list;
  }
  const narrow = matchMedia('(max-width: 719px)');
  const treePanel = append(node('nav', 'project-tree'), branch(tree, 0)); treePanel.setAttribute('aria-label', 'Files');
  const treeToggle = button('', () => setTree(treePanel.hidden), 'quiet project-tree-toggle');
  treeToggle.append(icon(ICON.tree));
  const tabs = node('div', 'project-tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Open files');
  const bar = append(node('div', 'project-bar'), treeToggle, tabs);
  const pathBar = ide ? null : node('div', 'project-path');
  const controls = node('div', 'project-controls');
  (pathBar || bar).append(controls);
  const pane = node('div', 'project-pane'); pane.setAttribute('role', 'tabpanel');
  const editor = append(node('div', 'project-editor'), bar, pathBar || '', warning, pane);
  const body = append(node('div', 'project-body'), treePanel, editor);
  root.append(body);
  if (ide) {
    root.classList.add('in-workspace');
    const divider = node('div', 'project-tree-divider');
    divider.setAttribute('role', 'separator'); divider.setAttribute('aria-orientation', 'vertical');
    divider.setAttribute('aria-label', 'Resize files'); divider.tabIndex = 0;
    divider.setAttribute('aria-valuemin', String(TREE.min)); divider.setAttribute('aria-valuemax', String(TREE.max));
    const width = value => {
      const clamped = Math.round(Math.min(TREE.max, Math.max(TREE.min, value)));
      body.style.setProperty('--tree-width', `${clamped}px`); divider.setAttribute('aria-valuenow', String(clamped));
      return clamped;
    };
    width(ide.treeWidth || TREE.start);
    divider.addEventListener('pointerdown', event => {
      divider.setPointerCapture(event.pointerId);
      const left = body.getBoundingClientRect().left;
      const move = moved => width(moved.clientX - left);
      const end = () => { divider.removeEventListener('pointermove', move); ide.onTreeWidth?.(width(treePanel.getBoundingClientRect().width)); };
      divider.addEventListener('pointermove', move);
      divider.addEventListener('pointerup', end, { once: true });
    });
    divider.addEventListener('keydown', event => {
      const step = { ArrowLeft: -16, ArrowRight: 16 }[event.key];
      if (!step) return;
      event.preventDefault(); ide.onTreeWidth?.(width(treePanel.getBoundingClientRect().width + step));
    });
    divider.addEventListener('dblclick', () => ide.onTreeWidth?.(width(TREE.start)));
    body.insertBefore(divider, editor);
  }
  // The file tree folds away on any width; phones start with it folded.
  function setTree(open) {
    treePanel.hidden = !open; body.classList.toggle('tree-hidden', !open);
    treeToggle.setAttribute('aria-expanded', String(open));
    treeToggle.setAttribute('aria-label', open ? 'Hide files' : 'Show files');
  }
  const syncNarrow = () => setTree(!narrow.matches);
  if (!ide) {
    const onNarrow = () => {
      if (!root.isConnected) { narrow.removeEventListener('change', onNarrow); return; }
      syncNarrow();
    };
    narrow.addEventListener('change', onNarrow);
  }

  function paintTabs() {
    tabs.replaceChildren();
    for (const path of open) {
      const name = path.split('/').pop(), selected = path === active;
      const tab = button(name, () => show(path), `project-tab${selected ? ' active' : ''}`);
      tab.setAttribute('role', 'tab'); tab.setAttribute('aria-selected', String(selected)); tab.setAttribute('aria-description', path);
      if (typeof drafts[path] === 'string' && drafts[path] !== files.get(path).code) tab.classList.add('changed');
      const item = append(node('span', `project-tab-item${selected ? ' active' : ''}`), tab);
      if (open.length > 1) {
        const close = button('', () => { open = open.filter(other => other !== path); if (active === path) active = open.at(-1); paint(); }, 'quiet project-tab-close');
        close.append(icon(ICON.close)); close.setAttribute('aria-label', `Close ${name}`);
        item.append(close);
      }
      tabs.append(item);
    }
    for (const [path, control] of fileButtons) control.setAttribute('aria-current', String(path === active));
    if (ide) queueMicrotask(() => {
      const selected = tabs.querySelector('.project-tab-item.active').getBoundingClientRect();
      const rail = tabs.getBoundingClientRect();
      tabs.scrollLeft += Math.max(0, selected.right - rail.right) + Math.min(0, selected.left - rail.left);
    });
  }
  function paintHeader(file) {
    if (pathBar) {
      // The folder path shortens from the left, so the file name always stays visible.
      const folders = file.path.split('/').slice(0, -1).join('/');
      const crumbs = append(node('span', 'project-crumbs'), append(node('span', 'project-crumbs-inner'), folders ? node('span', 'project-folders', `${folders}/`) : '', node('span', 'project-current', file.path.split('/').pop())));
      const side = node('span', 'project-meta', [languageName(file.language, file.path), file.editable && !solved.has(file.path) ? 'editable' : 'read only'].filter(Boolean).join(' · '));
      pathBar.replaceChildren(crumbs, side, controls);
    }
    controls.replaceChildren();
    if (shared && file.editable && !solved.has(file.path) && typeof older[file.path] === 'string' && !Object.hasOwn(drafts, file.path)) {
      const recover = button('Load old draft', () => {
        drafts[file.path] = older[file.path]; save(); paint();
      }, 'quiet project-view');
      recover.setAttribute('aria-description', 'This older draft may belong to another exercise with the same file name.');
      controls.append(recover);
    }
    if (typeof file.solution === 'string') {
      const showingSolution = solved.has(file.path);
      const toggle = button('Solution', () => {
        const hadFocus = toggle === document.activeElement;
        if (showingSolution) solved.delete(file.path); else solved.add(file.path);
        marked = new Set(); paint();
        if (hadFocus) controls.querySelector('button.project-view').focus({ preventScroll: true });
      }, 'quiet project-view');
      toggle.setAttribute('aria-pressed', String(showingSolution));
      controls.append(toggle);
    }
    if (file.editable && !solved.has(file.path) && typeof drafts[file.path] === 'string' && drafts[file.path] !== file.code) {
      const reset = iconButton('Reset file', 'reset', () => { delete drafts[file.path]; save(); paint(); });
      reset.classList.add('project-reset'); controls.prepend(reset);
    }
  }
  function paintPane(file) {
    root.dataset.askFile = file.path;
    pane.replaceChildren(); chooseNote = null;
    if (solved.has(file.path)) {
      const listing = codeFile(file.solution, file.language || file.path.split('.').pop(), { marked, changed: spanSet(file.changed) });
      pane.append(listing);
      const stops = ide?.notes?.get(file.path);
      if (stops?.length) chooseNote = explain(listing, stops, ide.onStep);
      return;
    }
    if (file.editable) {
      const input = node('textarea'); input.value = content(file.path); input.maxLength = 50000;
      input.setAttribute('aria-label', `Edit ${file.path}`);
      input.addEventListener('input', () => {
        drafts[file.path] = input.value; save();
        const wasChanged = controls.querySelector('.project-reset') !== null, changed = input.value !== file.code;
        if (wasChanged !== changed) { paintHeader(file); paintTabs(); }
      });
      pane.append(codeEditor(input, file.language || file.path.split('.').pop(), marked));
      return;
    }
    pane.append(codeFile(file.code, file.language || file.path.split('.').pop(), { marked }));
  }
  function paint() {
    const file = files.get(active);
    paintHeader(file); paintTabs(); paintPane(file);
  }
  function show(path, lines, { solution = false } = {}) {
    if (!open.includes(path)) open = [...open, path].slice(-6);
    if (solution && typeof files.get(path).solution === 'string') solved.add(path);
    // A step's lines count in the starter file, so they mark nothing in the solved one.
    active = path; marked = solution || !solved.has(path) ? lineSet(lines) : new Set();
    // Opening solved lines opens the first note inside them, whose tint replaces the plain mark.
    const notes = solution && solved.has(path) ? ide?.notes?.get(path) || [] : [];
    const noted = notes.findIndex(stop => marked.has(stop.first) && marked.has(stop.last));
    if (noted >= 0) marked = new Set();
    paint();
    if (noted >= 0) chooseNote(noted);
    const first = pane.querySelector('.code-line.marked');
    if (root.isConnected) askTarget(first || root);
    pane.scrollTop = first ? Math.max(0, first.getBoundingClientRect().top - pane.getBoundingClientRect().top - pane.clientHeight / 3) : 0;
  }
  root.workspace = {
    has: path => files.has(path), open: (path, lines, options) => show(path, lines, options),
    setTree, get treeOpen() { return !treePanel.hidden; },
  };
  if (ide) setTree(ide.treeOpen !== false); else syncNarrow();
  paint();
  return root;
}

// What a step points at: the file, the lines, and a jump into the project above.
// In the editor workspace the code is already beside the step, so a reference is a link.
export function codeReferences(refs, files, { compact = false } = {}) {
  const box = node('div', `code-refs${compact ? ' compact' : ''}`);
  for (const ref of refs) {
    const file = files.get(ref.path);
    if (!file) continue;
    const found = span(ref.lines), all = file.code.split('\n');
    const first = found ? found.first : 1, last = found ? found.last : Math.min(all.length, 30);
    const excerpt = all.slice(first - 1, last).join('\n');
    const card = node('figure', 'code-ref');
    const caption = append(node('figcaption', 'code-ref-head'), icon(ICON.file), append(node('span', 'code-ref-path'), node('bdi', '', ref.path)), node('span', 'code-ref-lines', found ? (first === last ? `line ${first}` : `lines ${first}–${last}`) : ''));
    const jump = button('Open in files', () => openInWorkspace(ref.path, ref.lines), 'quiet code-ref-open');
    caption.append(jump);
    card.append(caption);
    if (!compact) card.append(renderCode(excerpt, file.language || ref.path.split('.').pop(), { numbers: true, start: first }));
    box.append(card);
  }
  return box;
}

// Every project file shown in a list of blocks, by path.
export function filesIn(blocks = []) {
  const map = new Map();
  for (const block of blocks) if (block.kind === 'files') for (const file of block.files) map.set(file.path, file);
  return map;
}

// The solved lines a step writes or a Solution answer shows, read from the solved files, each
// with the walkthrough notes that explain them and a way to open the whole solved file.
// Notes on solved lines: choosing one highlights its lines in the listing above, as a
// walkthrough stop does; choosing it again clears them. Up and Down move between notes.
function codeNotes(stops, listing, first) {
  const lines = [...listing.querySelectorAll('.code-line')];
  const list = node('ul', 'code-notes');
  const choices = stops.map(stop => {
    const at = span(stop.lines);
    const choice = button('', () => select(choice.getAttribute('aria-pressed') === 'true' ? null : choice), 'code-note');
    choice.setAttribute('aria-pressed', 'false'); choice.span = at;
    choice.append(node('span', 'code-note-lines', at.first === at.last ? `Line ${at.first}` : `Lines ${at.first}–${at.last}`), studyText('span', '', stop.note));
    list.append(append(node('li'), choice));
    return choice;
  });
  function select(active) {
    for (const choice of choices) choice.setAttribute('aria-pressed', String(choice === active));
    lines.forEach((line, index) => {
      const number = first + index;
      line.classList.toggle('marked', Boolean(active?.span) && number >= active.span.first && number <= active.span.last);
    });
  }
  list.addEventListener('keydown', event => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key], at = choices.indexOf(document.activeElement);
    if (!step || at < 0) return;
    event.preventDefault(); event.stopPropagation();
    const next = choices[Math.min(choices.length - 1, Math.max(0, at + step))];
    next.focus(); select(next);
  });
  return list;
}
export function solvedCode(refs, files) {
  const box = node('div', 'code-refs solved-code');
  for (const ref of refs) {
    const file = files.get(ref.path);
    if (typeof file?.solution !== 'string') continue;
    const found = span(ref.lines), all = file.solution.split('\n');
    const first = found ? found.first : 1, last = found ? found.last : all.length;
    const card = node('figure', 'code-ref');
    const caption = append(node('figcaption', 'code-ref-head'), icon(ICON.file), append(node('span', 'code-ref-path'), node('bdi', '', ref.path)), node('span', 'code-ref-lines', first === last ? `line ${first}` : `lines ${first}–${last}`));
    caption.append(button('Open solved file', () => openInWorkspace(ref.path, ref.lines, { solution: true }), 'quiet code-ref-open'));
    const listing = renderCode(all.slice(first - 1, last).join('\n'), file.language || ref.path.split('.').pop(), { numbers: true, start: first });
    card.append(caption, listing);
    if (ref.walkthrough?.length) card.append(codeNotes(ref.walkthrough, listing, first));
    box.append(card);
  }
  return box;
}
