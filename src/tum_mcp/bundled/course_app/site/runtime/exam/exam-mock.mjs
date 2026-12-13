import data from '../../data.mjs';
import { node, studyText, append, sourcesNote, shareCitations, plainText, pillPanel } from '../shell/dom.mjs';
import { renderBlockBody, renderAnswers } from '../reading/reading.mjs';
import { annotateExam } from '../comments/anchors.mjs';
import { exam } from './exam-state.mjs';
import { examRecall } from '../study/recall.mjs';

const plain = text => plainText(text || '');

// Authored sets and replayed past variants share their question and solution rendering.
export function paperFor(kind, key) {
  if (kind === 'mock') {
    const mock = exam.mocks.find(item => item.key === key);
    return mock && { kind, key, revision: mock.revision, title: plain(mock.title), minutes: mock.kind === 'practice' ? null : mock.duration_minutes, instructions: mock.instructions,
      label: mock.kind === 'practice' ? 'Practice' : 'Mock exam', forecast: mock.kind !== 'practice', practice: mock.kind === 'practice', questions: mock.questions, item: `mock:${mock.key}` };
  }
  for (const sitting of exam.sittings) for (const variant of sitting.variants) if (variant.key === key && variant.replayable) {
    const label = sitting.variants.length > 1 ? `${plain(sitting.label)} · ${plain(variant.label)}` : plain(sitting.label);
    return { kind: 'paper', key, revision: variant.revision, title: label, minutes: exam.profile?.duration_minutes || null,
      label: 'Past paper', instructions: '', forecast: false, questions: variant.questions, sitting };
  }
  return null;
}
const questionItem = (paper, question) => paper.kind === 'mock' ? paper.item : `question:${question.key}`;

// The question heading already names it, so statement block titles are not repeated.
function statementBody(blocks, mark = () => {}) {
  const root = node('div', 'exam-stem');
  blocks.forEach((block, index) => { const body = renderBlockBody(block); mark(body, index); root.append(body); });
  return root;
}

// The whole paper on one page; each solution opens when the student wants to check.
export function renderPaper(paper) {
  const root = node('div', 'exam-mode'), heading = node('h1', '', paper.title);
  const eyebrow = node('p', 'eyebrow', paper.label);
  const header = append(node('div', 'unit-header'), eyebrow, heading);
  root.append(header);
  const total = paper.questions.reduce((sum, question) => sum + (question.points || 0), 0);
  const facts = [paper.minutes && `${paper.minutes} minutes`, total && `${total} points`, !paper.practice && exam.profile?.allowed_aids].filter(Boolean);
  if (facts.length) header.append(studyText('p', 'small', facts.join(' · ')));
  if (paper.forecast) header.append(node('p', 'notice', 'AI-written from past patterns and course material. Not a past exam; the real exam can differ.'));
  if (paper.instructions) header.append(studyText('p', '', paper.instructions));
  for (const question of paper.questions) {
    const section = node('section', 'exam-section exam-question'); section.dataset.question = question.key;
    const title = `Question ${question.number}${question.points ? ` · ${question.points} points` : ''}`;
    // One citation per question, covering its statement and solution.
    const answers = [...question.solution.answers.flatMap(answer => answer.blocks), ...(question.solution.notes || [])];
    const cited = [...new Set([...question.statement, ...answers].flatMap(block => block.sources))];
    section.append(append(node('div', 'section-heading'), node('h2', '', title), sourcesNote(cited, data.sources, data.course.synthetic, title)));
    section.append(statementBody(question.statement, (element, index) => annotateExam(element, questionItem(paper, question), paper.revision, `${question.key}:statement:${index}`)));
    if (question.parts?.length) section.append(append(node('ol', 'exam-parts'), ...question.parts.map(text => studyText('li', '', text))));
    const solutionBody = () => {
      const body = append(node('div'), renderAnswers(question.solution));
      if (question.marking?.length) {
        body.append(node('p', 'small exam-marking-label', question.marking_basis === 'official' ? 'Official marking' : 'Where the marks are'),
          append(node('ul', 'exam-marking'), ...question.marking.map(item => studyText('li', '', `${item.text} (${item.points})`))));
      }
      // Recall waits behind the solution: recognising the pattern is what the paper practises.
      const recall = examRecall(question.concepts || [], question.patterns || []);
      if (recall) body.append(recall);
      return body;
    };
    section.append(pillPanel('Solution', [{ value: 'solution', label: 'Solution', content: solutionBody }], {
      onChange: chosen => { if (chosen && root.dataset.citations !== undefined) shareCitations(root, eyebrow); },
    }).element);
    root.append(section);
  }
  shareCitations(root, eyebrow);
  return { root, heading, title: paper.title, items: paper.kind === 'mock' ? [paper.item] : paper.questions.map(question => `question:${question.key}`) };
}
