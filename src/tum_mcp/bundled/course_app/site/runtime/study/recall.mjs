import data from '../../data.mjs';
import { setRoute, node, studyText, button, toggletip } from '../shell/dom.mjs';
import { openReference } from '../shell/reference-panel.mjs';

export function recallGroup() {
  const row = node('div', 'recall-row');
  row.append(node('span', 'small recall-label', 'Recall'));
  return row;
}

// The ideas a task builds on, one chip each. The chip's name is the cue: the student can try
// to recall the idea, then open it to see it in one line and, beside the page, the Study
// passage that teaches it. Exam links open the full pattern beside the task. An item with
// nothing to open is its own text.
export function recallRow(items) {
  if (!items.length) return null;
  const row = recallGroup();
  for (const item of items) {
    if (item.href) {
      const link = studyText('a', 'recall-chip', item.label); setRoute(link, item.href);
      if (item.pattern) link.addEventListener('click', async event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button) return;
        event.preventDefault();
        const { patternTarget } = await import('../exam/exam-entry.mjs');
        patternTarget(item.pattern).open(link);
      });
      row.append(link); continue;
    }
    if (!item.line) { row.append(studyText('span', 'small', item.label)); continue; }
    const chip = studyText('button', 'recall-chip', item.label);
    row.append(toggletip(chip, bubble => {
      if (item.line !== item.label) bubble.append(studyText('span', 'term-statement', item.line));
      const unit = data.units.find(entry => entry.key === item.unit);
      const block = unit?.blocks.find(entry => item.block && entry.key === item.block);
      if (unit) bubble.append(button('Open lesson', () => openReference(unit, block, chip), 'quiet term-more'));
      if (item.concept) bubble.append(button('Open cheatsheet', async () => (await import('../exam/exam-entry.mjs')).openConcept(item.concept, chip), 'quiet term-more'));
    }, 'recall-tip'));
  }
  return row;
}

// An exam item names the patterns it follows and the concepts it tests. A concept opens the
// Study passage it names, or the first unit that teaches it, and its cheatsheet entry, both
// beside the page. The cheatsheet module loads only when a student opens an entry.
export function examRecall(conceptKeys, patternKeys = []) {
  const { patterns, ideas } = examRecallItems(conceptKeys, patternKeys);
  return recallRow([...patterns, ...ideas]);
}
export function examRecallItems(conceptKeys, patternKeys = []) {
  const exam = data.exam || { concepts: [], patterns: [] };
  const patterns = patternKeys.map(key => exam.patterns.find(item => item.key === key)).filter(Boolean)
    .map(pattern => ({ pattern, label: `Pattern: ${pattern.title}`, href: `#exam/patterns/${pattern.key}` }));
  const ideas = conceptKeys.map(key => exam.concepts.find(item => item.key === key)).filter(Boolean).map(concept => {
    const passage = concept.passages?.[0];
    return { label: concept.title, line: concept.line, unit: passage?.unit || concept.units?.[0], block: passage?.block, concept };
  });
  return { patterns, ideas };
}
// The cheatsheet entries that list an exercise, and the patterns built on them (the entry a
// pattern names first ranks first), so an exercise recalls its exam material too.
export function exerciseExamLinks(setKey, exerciseKey) {
  const exam = data.exam || { concepts: [], patterns: [] };
  const concepts = exam.concepts.filter(concept => (concept.exercises || []).some(link => link.set === setKey && link.exercise === exerciseKey)).map(concept => concept.key);
  const rank = pattern => Math.min(...concepts.map(key => pattern.concepts.indexOf(key)).filter(index => index >= 0));
  const patterns = exam.patterns.filter(pattern => pattern.concepts.some(key => concepts.includes(key)))
    .sort((a, b) => rank(a) - rank(b)).map(pattern => pattern.key);
  return examRecallItems(concepts, patterns);
}
