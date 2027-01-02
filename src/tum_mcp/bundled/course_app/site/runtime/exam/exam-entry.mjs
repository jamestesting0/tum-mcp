import data from '../../data.mjs';
import { node, svgNode, studyText, plainText, append, button, sourcesNote } from '../shell/dom.mjs';
import { iconGlyph } from '../shell/navigation.mjs';
import { renderBlockBody } from '../reading/reading.mjs';
import { exam, formula, quietLink, relationLabel, statusMarker, concepts, patterns } from './exam-state.mjs';
import { destinations, openPanel, openReference } from '../shell/reference-panel.mjs';
import { workflowSteps, patternReference } from './exam-patterns.mjs';
import { exerciseLabel, exerciseReference } from '../exercises/exercises.mjs';
import { exercises } from '../exercises/exercise-state.mjs';
import { recallGroup } from '../study/recall.mjs';
import { symbolName } from '../reading/symbols.mjs';

// One cheatsheet entry, shown the same way in the list, the Recall panel and the map card.

const cueIcons = {
  cue: 'M8 3C4.4 3 1.7 5.3.6 8c1.1 2.7 3.8 5 7.4 5s6.3-2.3 7.4-5C14.3 5.3 11.6 3 8 3Zm0 8.2a3.2 3.2 0 1 1 0-6.4 3.2 3.2 0 0 1 0 6.4Zm0-1.7a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3Z',
  pitfall: 'M8.9 1.6a1 1 0 0 0-1.8 0L.4 13.5A1 1 0 0 0 1.3 15h13.4a1 1 0 0 0 .9-1.5L8.9 1.6ZM7.25 6h1.5v4h-1.5V6Zm0 5.5h1.5V13h-1.5v-1.5Z',
};

// The sources an entry cites, its details included.
export const citedBy = concept => [...new Set([...concept.sources.map(item => item.key), ...(concept.details || []).flatMap(block => block.sources)])].sort();

// The row a student scans: title, formula, status and the one line.
export function entryHead(concept) {
  const head = append(node('span', 'exam-entry-head'), studyText('strong', 'exam-entry-title', concept.title));
  const math = formula(concept.formula); if (math) head.append(math);
  head.append(statusMarker(concept));
  if (concept.tier === 'supporting') head.append(node('span', 'exam-tier', 'Supportive'));
  return head;
}

// What an entry shows when opened: cue, pitfall, meanings, conditions, its method and its
// details. Detail titles keep their levels below `base`, the heading level around the entry.
export function entryBody(concept, { mark = element => element, base = 3, help = false } = {}) {
  const body = node('div', 'exam-entry-body');
  // Recognition cue and pitfall read as two labelled rows; the label sits in a side column.
  const cues = node('dl', 'exam-entry-cues');
  for (const [field, label, tone] of [['trigger', 'When you see', 'cue'], ['pitfall', 'Watch out', 'pitfall']]) {
    if (!concept[field]) continue;
    const icon = svgNode('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true', focusable: 'false' });
    icon.append(svgNode('path', { d: cueIcons[tone], 'fill-rule': 'evenodd' }));
    cues.append(append(node('dt', `exam-cue ${tone}`), icon, node('span', '', label)), mark(studyText('dd', '', concept[field]), field));
  }
  if (cues.childNodes.length) body.append(cues);
  if (concept.formula) {
    if (concept.formula.symbols?.length) {
      const symbols = node('dl', 'symbols');
      for (const item of concept.formula.symbols) symbols.append(symbolName('dt', '', item.symbol), studyText('dd', '', item.meaning));
      body.append(symbols);
    }
    if (concept.formula.conditions) body.append(studyText('p', 'small', concept.formula.conditions));
  }
  // A non-formula entry's maths (in its line, tables or text) lists its meanings the same way.
  if (concept.symbols?.length) {
    const symbols = node('dl', 'symbols');
    for (const item of concept.symbols) symbols.append(symbolName('dt', '', item.symbol), studyText('dd', '', item.meaning));
    body.append(symbols);
  }
  // An entry whose method is a pattern's workflow shows those steps, each opening what it
  // applies, and leads on to practising them.
  const method = concept.workflow_from && exam.patterns.find(item => item.key === concept.workflow_from);
  if (method) {
    body.append(append(node('div', 'exam-entry-steps'),
      workflowSteps(method),
      ...(help ? [] : [append(node('div', 'recall-row'),
        destinations('Worked practice', [patternTarget(method, 'worked')]),
        ...(method.drill?.length ? [destinations('Practise', [patternTarget(method, 'practise')])] : []))])));
  }
  for (const [index, block] of (concept.details || []).entries()) {
    const section = node('div', 'exam-detail');
    section.dataset.askDetail = String(index);
    if (block.title) {
      const level = Math.min(6, base + (block.level || 1) - 1);
      const title = studyText(`h${level}`, '', block.title); title.dataset.level = String(block.level || 1);
      section.append(title);
    }
    section.append(mark(renderBlockBody(block), `detail:${index}`));
    body.append(section);
  }
  return body;
}

// Nested Recall can reach the same example through a concept or a lesson.
function activePaperQuestion() {
  const match = /^#exam\/paper\/[^/]+\/([^/]+)/.exec(location.hash);
  return match ? match[1] === 'exam' ? '*' : match[1] : '';
}
export function patternTarget(pattern, mode = '', questionKey = '') {
  return { title: pattern.title, open(trigger) {
    const current = questionKey || trigger.closest('[data-question]')?.dataset.question || activePaperQuestion();
    openPanel(patternReference(pattern, mode, current), trigger);
  } };
}

function lessonTargets(ideas, prerequisites = []) {
  const result = new Map(), whole = new Set(), precise = new Set();
  for (const idea of ideas) for (const key of idea.units || []) whole.add(key);
  for (const ref of [...ideas.flatMap(idea => idea.passages || []), ...prerequisites]) {
    const unit = data.units.find(item => item.key === ref.unit);
    if (!unit) continue;
    const block = unit.blocks.find(item => item.key && item.key === ref.block);
    if (!block) { whole.add(unit.key); continue; }
    precise.add(unit.key);
    result.set(`${unit.key}/${block.key}`, { title: block.title || block.term || unit.title,
      open: trigger => openReference(unit, block, trigger) });
  }
  for (const key of whole) {
    const unit = data.units.find(item => item.key === key);
    if (unit && !precise.has(key)) result.set(key, { title: unit.title, open: trigger => openReference(unit, null, trigger) });
  }
  return [...result.values()];
}

export function questionRecall(question) {
  const ideas = (question.concepts || []).map(key => concepts.get(key)).filter(Boolean);
  const methods = (question.patterns || []).map(key => patterns.get(key)).filter(Boolean);
  const prerequisites = question.guidance?.prerequisites || [];
  const lessons = lessonTargets(ideas, prerequisites);
  if (!ideas.length && !methods.length && !lessons.length && !prerequisites.length) return null;
  const row = recallGroup();
  // Keep the method hidden until requested. A single target opens in one tap.
  if (ideas.length) row.append(destinations('Cheatsheet', ideas.map(idea => ({
    title: idea.title, open: trigger => openConcept(idea, trigger, true),
  })), 'Cheatsheet', true));
  if (methods.length) row.append(destinations('Exam pattern', methods.map(pattern => patternTarget(pattern, '', question.key)), 'Exam patterns', true));
  if (lessons.length) row.append(destinations('Lesson', lessons, 'Lessons', true));
  if (prerequisites.length) {
    const hint = button('Prerequisites', () => {
      const body = node('div');
      for (const item of prerequisites) body.append(studyText('p', '', item.explanation));
      openPanel({ title: 'Prerequisites', eyebrow: `Question ${question.number}`, body }, hint);
    }, 'recall-chip');
    hint.setAttribute('aria-haspopup', 'dialog');
    row.append(hint);
  }
  return row;
}

export function exerciseTargets(refs) {
  const tasks = new Map();
  for (const ref of refs) {
    const group = data.exercises?.sets.find(item => item.key === ref.set);
    const exercise = group?.exercises.find(item => item.key === ref.exercise);
    if (exercise) tasks.set(`${ref.set}/${ref.exercise}`, { label: exerciseLabel(exercise),
      group: group.title, title: exercise.title,
      open: trigger => openPanel(exerciseReference(group, exercise, exercises), trigger) });
  }
  const choices = [...tasks.values()];
  return choices.map(item => choices.some(other => other !== item && other.label === item.label)
    ? { ...item, label: `${item.group} · ${item.label}` } : item);
}

export function entryLinks(concept, help = false) {
  const links = node('div', 'recall-row exam-entry-links');
  const lessons = lessonTargets([concept]);
  if (lessons.length) links.append(destinations('Lesson', lessons, 'Lessons'));
  {
    const items = exerciseTargets(concept.exercises || []);
    if (items.length) links.append(destinations(items[0].label, items, 'Exercises'));
  }
  const related = exam.patterns.filter(item => (help || item.key !== concept.workflow_from) && item.concepts.includes(concept.key));
  const practice = related.filter(item => !help && item.drill?.length);
  const methods = related.filter(item => !practice.includes(item));
  if (practice.length) links.append(destinations('Practise', practice.map(item => patternTarget(item, 'practise'))));
  if (methods.length) links.append(destinations('Exam pattern', methods.map(item => patternTarget(item)), 'Exam patterns'));
  return links.childNodes.length ? links : null;
}

// Related links and citations belong inside the expansion, including for one-line facts.
export function entry(concept, { cite = false, mark = element => element, base = 3, id = true } = {}) {
  const article = node('article', `exam-entry ${concept.tier}`);
  article.dataset.askConcept = concept.key;
  if (id) { article.id = `concept-${concept.key}`; article.dataset.concept = concept.key; }
  const line = mark(studyText('span', 'exam-entry-line', concept.line), 'line');
  const body = entryBody(concept, { mark, base });
  const recall = body.childNodes.length > 0;
  const footer = node('div', 'exam-entry-footer');
  const links = entryLinks(concept); if (links) footer.append(links);
  if (cite) footer.append(sourcesNote(citedBy(concept), data.sources, data.course.synthetic, concept.title));
  const opens = body.childNodes.length || footer.childNodes.length;
  if (!opens) {
    article.append(append(node('div', 'exam-entry-row static'), entryHead(concept), line));
    return { article, details: null };
  }
  const details = node('details', `exam-entry-details${recall ? ' has-recall' : ''}`);
  const summary = append(node('summary', 'exam-entry-row'), entryHead(concept), line);
  // An entry taller than the screen ends with a way to close it, so the student need not
  // scroll back to its title; closing returns to that title.
  const collapse = button('', () => {
    details.open = false;
    summary.scrollIntoView({ block: 'nearest' }); summary.focus({ preventScroll: true });
  }, 'quiet exam-entry-collapse');
  const chevron = svgNode('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true', focusable: 'false' });
  chevron.append(svgNode('path', { d: 'M4 10l4-4 4 4' }));
  collapse.append(chevron, node('span', '', 'Collapse'));
  collapse.setAttribute('aria-label', `Collapse ${studyText('span', '', concept.title).textContent}`);
  collapse.hidden = true; footer.prepend(collapse); body.append(footer);
  details.addEventListener('toggle', () => {
    if (details.open) requestAnimationFrame(() => { collapse.hidden = body.offsetHeight < innerHeight * 0.8; });
  });
  details.append(summary, body);
  article.append(details);
  return { article, details };
}

function neighbours(key, leaves, follow) {
  const links = node('div', 'exam-relations');
  const groups = new Map();
  for (const edge of exam.links) {
    if (key !== edge.start && key !== edge.end) continue;
    const outgoing = key === edge.start;
    const other = leaves.get(outgoing ? edge.end : edge.start);
    if (!other) continue;
    const compare = edge.kind === 'contrasts';
    const label = relationLabel(edge.kind, outgoing);
    if (!groups.has(label)) {
      const group = node('div', 'exam-related-items');
      group.setAttribute('role', 'group');
      group.setAttribute('aria-label', label);
      groups.set(label, group);
      const branch = append(node('div'), node('strong', 'small', label), group);
      branch.dataset.tone = compare ? 2 : outgoing ? 1 : 0;
      links.append(branch);
    }
    const jump = button('', () => follow(other), 'quiet exam-relation-link');
    jump.append(studyText('span', '', compare ? 'Open entry' : other.title), iconGlyph('right'));
    jump.dataset.related = other.key;
    const row = node('div');
    if (compare) {
      // Reading the other rule leaves the current example and return path intact.
      const peer = concepts.get(other.key);
      const preview = node('details', 'exam-compare');
      preview.append(append(node('summary', 'exam-relation-link'), studyText('span', '', peer.title), iconGlyph('right')));
      const math = formula(peer.formula);
      if (math) preview.append(math);
      jump.setAttribute('aria-label', 'Open entry for ' + plainText(peer.title));
      preview.append(studyText('div', 'exam-entry-line', peer.line), jump);
      row.append(preview);
    } else row.append(jump);
    if (edge.note) row.append(studyText('span', 'small', edge.note));
    groups.get(label).append(row);
  }
  return links;
}

function mapAction(control, glyph, caption, label = caption) {
  control.setAttribute('aria-label', label);
  control.append(iconGlyph(glyph), node('span', '', caption));
  return control;
}

// Topic browsing and the graph offer the same summary and practice shortcut.
export function mapEntry(concept, leaves, follow) {
  const made = entry(concept, { id: false });
  if (made.details) {
    const toggle = node('span', 'exam-detail-label');
    toggle.append(iconGlyph('right'), node('span', '', 'Show details'), node('span', '', 'Hide details'));
    made.details.querySelector('summary').append(toggle);
  }
  const actions = node('div', 'exam-map-actions small');
  // Some rules have a linked practice but no workflow embedded in the entry.
  // Keep ambiguous choices in the named list inside the entry.
  const methods = exam.patterns.filter(method => method.drill?.length && method.concepts.includes(concept.key));
  const practice = methods.find(method => method.key === concept.workflow_from)
    || (methods.length === 1 ? methods[0] : null);
  if (practice) {
    const quick = button('', () => patternTarget(practice, 'practise').open(quick), 'exam-quick-practice');
    quick.setAttribute('aria-haspopup', 'dialog');
    actions.append(mapAction(quick, 'pencil', 'Try a question'));
  }
  actions.append(mapAction(quietLink('', '#exam/sheet/' + concept.key), 'lecture', 'Full sheet', 'View in full sheet'));
  const relations = neighbours(concept.key, leaves, follow);
  return { ...made, actions, relations };
}

// A cheatsheet entry beside the page, as a Study passage opens, so the question stays in place.
export function openConcept(concept, trigger, help = false) {
  const body = node('div', 'exam-entry exam-entry-panel');
  body.dataset.askConcept = concept.key;
  const head = append(node('p', 'exam-entry-head'), studyText('span', 'exam-entry-line', concept.line));
  const math = formula(concept.formula); if (math) head.prepend(math, ' ');
  body.append(head, entryBody(concept, { help }));
  const links = entryLinks(concept, help); if (links) body.append(links);
  openPanel({
    eyebrow: 'Cheatsheet', title: concept.title, body,
    sources: sourcesNote(citedBy(concept), data.sources, data.course.synthetic, concept.title),
    more: { label: 'Open in Cheatsheet', href: `#exam/sheet/${concept.key}` },
  }, trigger);
}
