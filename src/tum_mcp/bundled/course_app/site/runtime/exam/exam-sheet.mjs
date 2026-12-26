import data from '../../data.mjs';
import { node, studyText, append, button, sourcesNote, pageCitation } from '../shell/dom.mjs';
import { annotateExam } from '../comments/anchors.mjs';
import { exam, topics } from './exam-state.mjs';
import { semesterMap } from './exam-layers.mjs';
import { entry, citedBy } from './exam-entry.mjs';

export function renderSheet(focusKey) {
  const root = node('div', 'exam-sheet');
  const heading = node('h1', '', 'Cheatsheet');
  const eyebrow = node('p', 'eyebrow', 'Exam');
  root.append(append(node('div', 'unit-header'), eyebrow, heading));
  if (!exam.concepts.length) {
    root.append(node('p', '', 'The cheatsheet has not been prepared yet.'));
    return { root, heading, title: 'Cheatsheet', items: [] };
  }
  const phone = matchMedia('(max-width: 719px)');
  const list = node('div', 'exam-list-start', 'All entries');
  let reading = !!focusKey;
  const openList = button('All entries', showList, 'quiet exam-phone');
  const map = semesterMap(openList, phone.matches ? focusKey : null);
  root.append(map);
  function layout() {
    map.hidden = phone.matches && reading;
    list.hidden = phone.matches && !reading;
    root.classList.toggle('exam-map-only', list.hidden);
  }
  function showList() {
    reading = true;
    layout();
    list.focus({ preventScroll: true });
    list.scrollIntoView({ block: 'start' });
  }
  if (exam.map?.nodes?.length) {
    list.prepend(button('‹ Topics', () => {
      // Leaving a deep link must let the same entry trigger navigation again.
      if (focusKey) history.replaceState(history.state, '', '#exam/sheet');
      reading = false;
      layout();
      openList.focus({ preventScroll: true });
      map.scrollIntoView({ block: 'start' });
    }, 'quiet exam-phone'));
    list.tabIndex = -1;
    root.append(list);
    root.classList.add('has-semester-map');
    layout();
    phone.addEventListener('change', layout);
  }
  const entries = [], same = list => new Set(list.map(concept => citedBy(concept).join(' '))).size === 1;
  // Shared sources are cited once: for the page when every entry shares them, else per section.
  const pageWide = same(exam.concepts);
  if (pageWide) pageCitation(sourcesNote(citedBy(exam.concepts[0]), data.sources, data.course.synthetic), eyebrow);
  for (const topic of topics) {
    const members = exam.concepts.filter(concept => concept.topic === topic.key);
    if (!members.length) continue;
    const shared = !pageWide && same(members), title = studyText('h2', '', topic.title);
    const section = append(node('section', 'exam-topic'), shared ? append(node('div', 'section-heading'), title, sourcesNote(citedBy(members[0]), data.sources, data.course.synthetic, topic.title)) : title);
    // A section path groups related references inside the topic; a heading opens where the
    // path changes, so authored order stays the order on the page.
    let previous = [];
    for (const concept of members) {
      const path = concept.path || [];
      path.forEach((label, depth) => {
        if (previous[depth] === label && previous.slice(0, depth).join('\n') === path.slice(0, depth).join('\n')) return;
        section.append(studyText(`h${3 + depth}`, 'exam-path', label));
      });
      previous = path;
      const mark = (element, field) => annotateExam(element, `concept:${concept.key}`, concept.revision, field);
      const made = entry(concept, { cite: !pageWide && !shared, mark, base: 3 + path.length });
      entries.push({ ...made, concept });
      section.append(made.article);
    }
    root.append(section);
  }
  if (focusKey) {
    const target = entries.find(item => item.concept.key === focusKey);
    if (target) {
      if (target.details) target.details.open = true;
      requestAnimationFrame(() => {
        target.article.scrollIntoView({ block: 'center', behavior: 'instant' });
        const focus = target.details?.querySelector('summary') || target.article;
        if (!target.details) target.article.tabIndex = -1;
        focus.focus({ preventScroll: true });
      });
    }
  }
  return { root, heading, title: 'Cheatsheet', items: exam.concepts.map(concept => `concept:${concept.key}`),
    dispose() { phone.removeEventListener('change', layout); map.dispose?.(); } };
}
