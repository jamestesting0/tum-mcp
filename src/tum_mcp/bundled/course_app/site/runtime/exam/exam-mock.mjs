import data from '../../data.mjs';
import { button, node, studyText, append, sourcesNote, shareCitations, plainText, pillPanel } from '../shell/dom.mjs';
import { renderBlockBody, renderAnswers } from '../reading/reading.mjs';
import { annotateExam } from '../comments/anchors.mjs';
import { exam, examPrefix, variants } from './exam-state.mjs';
import { renderResponse } from '../exercises/exercise-response.mjs';
import { filesIn } from '../shell/files.mjs';
import { exercisePage } from '../exercises/exercises.mjs';
import { questionRecall } from './exam-entry.mjs';

const plain = text => plainText(text || '');

// One inventory for the outline, overview and individual routes.
export const pastPapers = new Map();
for (const { sitting, variant } of variants) {
  const questions = [], omitted = [];
  for (const question of variant.questions) {
    if (question.statement?.length && question.solution) questions.push(question);
    else omitted.push(question.number);
  }
  if (!questions.length) continue;
  const label = sitting.variants.length > 1 ? `${plain(sitting.label)} · ${plain(variant.label)}` : plain(sitting.label);
  pastPapers.set(variant.key, { kind: 'paper', key: variant.key, revision: variant.revision, title: label, minutes: variant.duration_minutes, aids: variant.allowed_aids,
    label: omitted.length ? 'Selected questions' : 'Past paper', complete: !omitted.length, omitted, count: variant.questions.length,
    instructions: variant.instructions, forecast: false, questions, sources: variant.sources });
}

export function paperFor(kind, key) {
  if (kind === 'mock') {
    const mock = exam.mocks.find(item => item.key === key);
    return mock && { kind, key, revision: mock.revision, title: plain(mock.title), minutes: mock.kind === 'practice' ? null : mock.duration_minutes, instructions: mock.instructions,
      label: mock.kind === 'practice' ? 'Practice' : 'Mock exam', forecast: mock.kind !== 'practice', practice: mock.kind === 'practice', questions: mock.questions, item: `mock:${mock.key}` };
  }
  return pastPapers.get(key) || null;
}
const questionItem = (paper, question) => paper.kind === 'mock' ? paper.item : `question:${question.key}`;

// The question heading already names it, so statement block titles are not repeated.
function statementBody(blocks, mark = () => {}) {
  const root = node('div', 'exam-stem');
  blocks.forEach((block, index) => { const body = renderBlockBody(block); mark(body, index); root.append(body); });
  return root;
}

export function paperResponse(question, paper, store) {
  const id = `paper-${paper.kind || "worked"}-${paper.key}-${paper.revision}-${question.key}`;
  const key = examPrefix + id;
  const draft = store?.read(key, '');
  const save = value => store?.write(key, value);
  if (question.printed_options?.length) {
    const group = node('fieldset', 'exercise-choices');
    group.append(node('legend', 'visually-hidden', question.multiple ? 'Select all that apply' : 'Choose one'));
    const selected = new Set(Array.isArray(draft) ? draft : []);
    question.printed_options.forEach((text, index) => {
      const input = node('input');
      input.type = question.multiple ? 'checkbox' : 'radio';
      input.name = id; input.checked = selected.has(index);
      input.addEventListener('change', () => {
        if (!question.multiple) selected.clear();
        if (input.checked) selected.add(index); else selected.delete(index);
        save([...selected]);
      });
      group.append(append(node('label', 'option'), input, studyText('span', 'option-body', text)));
    });
    return group;
  }
  if (!question.check) return null;
  return renderResponse(question.check, typeof draft === 'string' ? draft : '', save, id, [], true).root;
}

export function questionSources(question, title) {
  const sources = [...new Set(question.statement.flatMap(block => block.sources))];
  return sourcesNote(sources, data.sources, data.course.synthetic, title, {}, question.statement[0]?.pages);
}

export function solutionFooter(question) {
  const foot = node('div', 'exam-solution-footer');
  const blocks = [...question.solution.answers.flatMap(answer => answer.blocks || []), ...(question.solution.notes || [])];
  const refs = [...new Set([question.solution.official_source, ...blocks.flatMap(block => block.sources)].filter(Boolean))];
  const label = question.solution.origin === 'official' ? 'Official solution' : 'Worked solution';
  foot.append(append(node('div', 'section-heading'), node('p', 'small', label),
    sourcesNote(refs, data.sources, data.course.synthetic, label, {}, blocks[0]?.pages)));
  if (question.marking?.length) {
    foot.append(node('p', 'small exam-marking-label', question.marking_basis === 'official' ? 'Official marking' : 'Suggested marking'),
      append(node('ul', 'exam-marking'), ...question.marking.map(item => studyText('li', '', `${item.text} (${item.points})`))));
  }
  return foot;
}

// The whole paper on one page; each solution opens when the student wants to check.
export function renderPaper(paper, state, store) {
  const contexts = new Map(), disposers = [];
  const root = node('div', 'exam-mode'), heading = node('h1', '', paper.title);
  const eyebrow = node('p', 'eyebrow', paper.label);
  const header = append(node('div', 'unit-header'), eyebrow, heading);
  root.append(header);
  const total = paper.questions.reduce((sum, question) => sum + (question.points || 0), 0);
  const facts = [paper.minutes && `${paper.minutes} minutes`, total && `${total} points`, paper.forecast ? exam.profile?.allowed_aids : paper.aids].filter(Boolean);
  if (facts.length) header.append(studyText('p', 'small', facts.join(' · ')));
  if (paper.forecast) header.append(node('p', 'notice', 'AI-written from past patterns and course material. Not a past exam; the real exam can differ.'));
  if (paper.instructions) header.append(studyText('p', '', paper.instructions));
  for (const question of paper.questions) {
    const section = node('section', 'exam-section exam-question'); section.dataset.question = question.key;
    Object.assign(section.dataset, { askPaper: paper.key, askTitle: paper.title, askNumber: question.number });
    const title = `Question ${question.number}${question.points ? ` · ${question.points} points` : ''}`;
    // Solution citations only appear after a deliberate reveal.
    const cited = [...new Set(question.statement.flatMap(block => block.sources))];
    section.append(append(node('div', 'section-heading'), node('h2', '', title), questionSources(question, title)));
    const previous = contexts.get(question.context);
    if (previous) section.append(button('Shared question', () => {
      previous.tabIndex = -1; previous.focus({ preventScroll: true }); previous.scrollIntoView({ block: 'start' });
    }, 'quiet'));
    const offset = previous ? question.context_count : 0;
    const stem = statementBody(question.statement.slice(offset), (element, index) =>
      annotateExam(element, questionItem(paper, question), paper.revision, `${question.key}:statement:${index + offset}`));
    if (question.context && !previous) contexts.set(question.context, stem);
    section.append(stem);
    if (question.parts?.length) {
      const parts = node('ol', 'exam-parts');
      question.parts.forEach((text, index) => {
        const part = studyText('li', '', text), check = question.part_checks?.[index];
        if (check) part.append(paperResponse({ key: `${question.key}:${index}`, check }, paper, store));
        part.append(pillPanel('Part solution', [{ value: 'solution', label: `Solution ${question.solution.answers[index].label}`,
          content: () => renderAnswers({ ...question.solution, notes: [] }, undefined, index, filesIn(question.statement)) }]).element);
        parts.append(part);
      });
      section.append(parts);
    }
    const response = paperResponse(question, paper, store);
    if (response) section.append(response);
    const solutionBody = () => {
      const body = append(node('div'), renderAnswers(question.solution, undefined, null, filesIn(question.statement)));
      body.append(solutionFooter(question));
      return body;
    };
    const segments = [];
    if (question.guidance) segments.push({ value: 'guide', label: 'Guide', content: () => {
      const exercise = { ...question, ...question.guidance, key: `guidance-${paper.kind}-${paper.key}-${question.key}`, revision: paper.revision, title, label: title, parts: [],
        sources: cited.map(key => ({ key })) };
      const page = exercisePage(exercise, { state, embedded: true, guideOnly: true, untitledStatement: true, eyebrow: title,
        annotate: (element, field, step) => annotateExam(element, questionItem(paper, question), paper.revision,
          step ? step + ':' + field : field), comment: root => root });
      disposers.push(page.dispose);
      return page.root;
    } });
    segments.push({ value: 'solution', label: question.parts?.length ? 'Full solution' : 'Solution', content: solutionBody });
    const solution = pillPanel('Help', segments, {
      onChange: chosen => { if (chosen && root.dataset.citations !== undefined) shareCitations(root, eyebrow); },
    }).element;
    const actions = node('div', 'exam-question-actions');
    const recall = questionRecall(question);
    if (recall) actions.append(recall);
    actions.append(solution);
    section.append(actions);
    root.append(section);
  }
  shareCitations(root, eyebrow);
  return { root, heading, title: paper.title, dispose: () => disposers.forEach(dispose => dispose()), items: paper.kind === 'mock' ? [paper.item] : paper.questions.map(question => `question:${question.key}`) };
}
