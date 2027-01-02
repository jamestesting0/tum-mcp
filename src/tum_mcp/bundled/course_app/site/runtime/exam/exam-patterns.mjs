import data from '../../data.mjs';
import { setRoute, node, studyText, button, append, sourcesNote, pageCitation, shareCitations, plainText, shuffled, pillPanel, scrollReadingTo, askTarget } from '../shell/dom.mjs';
import { renderBlockBody, renderAnswers, pitfallItem } from '../reading/reading.mjs';
import { renderResponse, optionExplanations, expectedAnswer } from '../exercises/exercise-response.mjs';
import { annotateExam } from '../comments/anchors.mjs';
import { codeReferences, filesIn } from '../shell/files.mjs';
import { exam, patterns, pastQuestions, seen, list } from './exam-state.mjs';
import { examRecall } from '../study/recall.mjs';
import { fitMath } from '../reading/math-fit.mjs';
import { inlineExpression, texElement } from '../reading/mathml.mjs';
import { renderCode } from '../reading/code.mjs';
import { withMeanings } from '../reading/symbols.mjs';
import { iconButton, arrowPaging, cycleIndex } from '../shell/navigation.mjs';
import { openPanel } from '../shell/reference-panel.mjs';
import { paperResponse, questionSources, solutionFooter } from './exam-mock.mjs';
import { patternVideo } from '../lecture/video.mjs';

const plain = text => plainText(text || '');

function section(title, ...children) {
  const element = node('section', 'exam-section');
  element.append(studyText('h2', '', title), ...children);
  return element;
}
function blocksWithoutTitles(blocks) {
  const root = node('div', 'exam-stem');
  for (const block of blocks) root.append(renderBlockBody(block));
  return root;
}
// The same question can be attempted beside the sheet or on its own page.
const drafts = new Map();
addEventListener('course-data', () => drafts.clear());
function patternResponse(check, identity, changed = () => {}, shown = []) {
  return renderResponse(check, drafts.get(identity) || '', value => {
    drafts.set(identity, value);
    changed();
  }, identity, shown);
}

// An optional check, and the answer whenever the student wants it.
// A choice is checked; every other item is compared with its answer at will. A hint sits
// beside Check or Compare in one row, as in an Exercises step.
function answerControls(check, identity, answer, expected = true, shown = [], hintText = '') {
  const feedback = node('div', 'exercise-feedback'); feedback.setAttribute('role', 'status'); feedback.setAttribute('aria-live', 'polite');
  const response = patternResponse(check, identity, () => feedback.replaceChildren(), shown);
  const hints = node('div', 'exercise-hints stack'), actions = node('div', 'cluster exercise-actions');
  // The hint's place joins the step only when it is asked for.
  const hint = hintText && button('Hint', () => { hints.replaceChildren(studyText('p', '', hintText)); actions.before(hints); hint.hidden = true; }, 'secondary');
  const buildAnswer = () => (typeof answer === 'function' ? answer() : answer);
  if (check?.kind === 'choice') {
    let builtAnswer = null;
    actions.append(button('Check', () => {
      const result = response.validate();
      if (!result.valid) { feedback.replaceChildren(node('p', 'small', 'Choose an answer first.')); return; }
      response.showResult(true);
      builtAnswer ||= buildAnswer();
      // The same verdict as Practice and a Guide: the chosen option's feedback, the answer, then Explain.
      feedback.replaceChildren(append(node('section', `feedback${result.correct ? '' : ' incorrect'}`), node('h3', '', result.correct ? 'Correct' : 'Not quite'),
        ...result.repairs.map(text => studyText('p', '', text)), builtAnswer, optionExplanations(shuffled(check.options, identity), check.correct, result.chosen)));
    }, 'primary'));
  } else {
    // Compare reveals the same Answer box as an Exercises step.
    let revealed = null;
    const compare = button('Compare', () => {
      const open = !revealed || feedback.firstChild !== revealed;
      if (open && !revealed) {
        revealed = append(node('section', 'feedback compare'), node('h3', '', 'Answer'));
        if (check && expected) revealed.append(expectedAnswer(check));
        revealed.append(buildAnswer());
      }
      feedback.replaceChildren(...(open ? [revealed] : []));
      compare.setAttribute('aria-expanded', String(open));
    }, 'primary');
    compare.setAttribute('aria-expanded', 'false');
    actions.append(compare);
  }
  if (hint) actions.append(hint);
  return [response.root, feedback, actions];
}

function solutionPanel(...content) {
  const body = content.length === 1 && typeof content[0] === 'function' ? content[0] : append(node('div'), ...content);
  return pillPanel('Solution', [{ value: 'solution', label: 'Solution', content: body }]).element;
}

function drillGuide(item, pattern) {
  const panel = node('div', 'exam-drill-guide');
  const cards = item.guide.map((step, index) => guidedCard(pattern, step, `drill:${item.key}:${index}`, index, item.guide.length, filesIn(item.blocks || [])));
  let index = 0;
  const prev = iconButton('Previous step', 'left', () => show(index - 1));
  const next = iconButton('Next step', 'right', () => show(index + 1));
  const count = node('span', 'small');
  panel.append(append(node('ol', 'exam-guided'), ...cards), append(node('div', 'diagram-controls'), prev, count, next));
  arrowPaging(panel, prev, next);
  function show(position) {
    index = cycleIndex(position, cards.length);
    cards.forEach((card, at) => { card.hidden = at !== index; });
    prev.disabled = next.disabled = cards.length < 2;
    count.textContent = `Step ${index + 1} of ${cards.length}`;
    if (panel.isConnected) askTarget(cards[index]);
  }
  show(0);
  return panel;
}

// The complete task is attempted first; prepared help opens only on request.
function drillItem(item, pattern) {
  const root = node('div', 'exam-drill-item'), identity = `drill-${pattern.key}-${item.key}`;
  root.append(annotateExam(studyText('p', 'exam-drill-prompt', item.prompt), `pattern:${pattern.key}`, pattern.revision, `drill:${item.key}`));
  if (item.blocks?.length) root.append(blocksWithoutTitles(item.blocks));
  const buildWorked = () => (item.solution?.length ? [blocksWithoutTitles(item.solution)] : []);
  const buildFullSolution = () => {
    const body = node('div');
    if (item.check) body.append(expectedAnswer(item.check));
    // A self-check already prints the full model answer above the rubric.
    const answer = item.check?.kind === 'self_check' && item.check.model_answer;
    const repeated = Array.isArray(answer) && answer.some(block =>
      block.kind === 'text' && block.paragraphs.includes(item.explanation));
    if (!repeated) body.append(studyText('p', '', item.explanation));
    return append(body, ...buildWorked());
  };
  if (item.guide?.length) {
    if (item.check?.kind === 'choice') root.append(...answerControls(item.check, identity, () => studyText('p', '', item.explanation)));
    else root.append(patternResponse(item.check, identity).root);
    root.append(pillPanel('Help', [
      { value: 'guide', label: 'Guide', content: () => drillGuide(item, pattern) },
      { value: 'solution', label: 'Solution', content: buildFullSolution },
    ]).element);
    return root;
  }
  if (item.check?.kind === 'choice') {
    root.append(...answerControls(item.check, identity, () => studyText('p', '', item.explanation)));
    if (item.solution?.length) root.append(solutionPanel(() => append(node('div'), ...buildWorked())));
    return root;
  }
  // A code, table, graph or plot answer keeps its own input above the Solution.
  const response = patternResponse(item.check, identity);
  root.append(response.root, solutionPanel(buildFullSolution));
  return root;
}

// The workflow reads as a numbered procedure. A decision step lists its cases under it,
// what the student sees and the move it calls for, before the step's reason.
// What a step or case applies opens under it on a click: the rule, the formula, the code.
// Closed, the workflow reads as a procedure to recall; open, it shows exactly what to write.
const lineIdentity = text => (text || '').trim().replace(/\s+/g, ' ').replace(/[.;:!?]+$/u, '').toLowerCase();
function applyPanel(apply, summary) {
  const symbols = apply.symbols || [];
  const panel = node('div', 'disclosure-panel apply-panel');
  const names = symbols.map(item => item.symbol);
  if (apply.text && lineIdentity(apply.text) !== lineIdentity(summary)) {
    panel.append(studyText('p', 'apply-text', apply.text, (latex, markup) => {
      const math = inlineExpression(latex, markup, names);
      return math && withMeanings(math, symbols, latex);
    }));
  }
  const seen = new Set();
  for (const latex of apply.math || []) {
    const math = append(node('div', 'apply-math'), texElement(latex, { display: true, symbols: names, seen }) || node('code', '', latex));
    fitMath(math); panel.append(withMeanings(math, symbols, latex));
  }
  if (apply.code) panel.append(append(node('div', 'code-region apply-code'), renderCode(apply.code, apply.language)));
  return panel;
}

// The chevron stays on the line of the text's last word or formula.
function withChevron(element) {
  const chevron = node('span', 'apply-chevron'), tail = node('span', 'apply-tail');
  chevron.setAttribute('aria-hidden', 'true');
  let last = element.lastChild;
  while (last?.nodeType === Node.TEXT_NODE && !last.textContent.trim()) last = last.previousSibling;
  if (last?.nodeType === Node.TEXT_NODE) {
    const text = last.textContent.trimEnd(), at = text.search(/\S+$/);
    last.textContent = text.slice(0, at); tail.append(text.slice(at));
  } else if (last) tail.append(last);
  tail.append(chevron); element.append(tail);
  return element;
}

function applicable(tag, className, text, apply) {
  if (!apply || (!apply.math?.length && !apply.code && lineIdentity(apply.text) === lineIdentity(text))) return studyText(tag, className, text);
  const details = node('details', `workflow-apply ${className}`);
  details.append(append(node('summary'), withChevron(studyText('span', '', text))), applyPanel(apply, text));
  return details;
}

// The workflow as numbered steps, each opening what it applies; the cheatsheet entry of a
// concept the pattern uses shows the same steps.
const workflowId = (pattern, number) => `workflow-${pattern.key}-${number}`;
export function workflowSteps(pattern, mark = element => element, linked = false) {
  const steps = node('ol', 'exam-workflow');
  pattern.workflow.forEach((step, index) => {
    const body = append(node('div', 'workflow-body'), applicable('p', 'workflow-do', step.do, step.apply));
    if (step.cases?.length) {
      body.append(append(node('ul', 'workflow-cases'), ...step.cases.map(item => {
        const arrow = node('span', 'case-arrow', '→'); arrow.setAttribute('aria-hidden', 'true');
        return append(node('li'), studyText('span', 'case-when', item.when), arrow, applicable('span', 'case-then', item.then, item.apply));
      })));
    }
    if (step.why) body.append(studyText('p', 'workflow-why', step.why));
    // Only the pattern page's own workflow is the target of its step links; copies elsewhere
    // (cheatsheet entries) carry no id, so ids stay unique.
    const item = append(node('li'), body);
    item.dataset.workflow = String(index + 1);
    if (linked) item.id = workflowId(pattern, index + 1);
    steps.append(mark(item, `step:${index}`));
  });
  return steps;
}

function workflowSection(pattern, mark, linked) {
  return section('Workflow', workflowSteps(pattern, mark, linked));
}

// Each pitfall opens with the task moment it happens in, then the wrong working, its
// correction and why the wrong one fails.
function pitfallsSection(pattern, mark) {
  const rows = pattern.pitfalls.map((pitfall, index) => {
    return mark(pitfallItem(pitfall), `pitfall:${index}`);
  });
  return section('Pitfalls', append(node('ul', 'pitfalls'), ...rows));
}

// One step of a worked example. On a decision step it asks which case applies, with the
// workflow's own cases as the options.
function guidedCard(pattern, step, field, position, total, shownFiles) {
  const card = node('li', 'exam-guided-step');
  // The header only counts; the step number leads to the workflow step it applies.
  const label = button(`Step ${position + 1} of ${total}`, () => {
    const target = card.closest('.exam-pattern')?.querySelector(`[data-workflow="${step.step}"]`);
    if (!target && card.closest('.reference-panel')) {
      openPanel(patternReference(pattern, ''), label);
      return;
    }
    if (!target) return;
    if (card.closest('.reference-panel')) target.scrollIntoView({ block: 'center' });
    else scrollReadingTo(target);
    target.classList.remove('flash'); void target.offsetWidth; target.classList.add('flash');
  }, 'exam-guided-number');
  label.setAttribute('aria-description', `Workflow step ${step.step}`);
  card.append(append(node('p', 'exam-guided-label'), label));
  card.append(annotateExam(studyText('p', 'exam-guided-prompt', step.prompt), `pattern:${pattern.key}`, pattern.revision, `practice:${field}`));
  if (step.code?.length) card.append(codeReferences(step.code, shownFiles));
  const check = step.case ? {
    kind: 'choice', correct: `case-${step.case}`,
    options: pattern.workflow[step.step - 1].cases.map((item, index) => ({
      key: `case-${index + 1}`,
      text: step.case_options === 'then' ? item.then : item.when,
      feedback: step.case_feedback[index],
    })),
  } : step.check;
  card.append(...answerControls(check, `practice-${pattern.key}-${field}`, () => blocksWithoutTitles(step.answer), check?.kind !== 'self_check', (step.code || []).map(ref => ref.path), step.hint || ''));
  return card;
}

// The pattern's workflow applied to a question, one labelled step per move. When the
// question has parts, each part runs the workflow and is numbered on its own.
function exampleView(pattern, example, number) {
  const past = example.question && pastQuestions.get(example.question);
  const blocks = past ? past.question.statement : example.blocks, solution = past ? past.question.solution : example.solution;
  const view = node('div', 'pattern-example'), shownFiles = filesIn(blocks), groups = [];
  view.dataset.askExample = String(number);
  if (past) {
    const label = `From ${plain(past.sitting.label)}, question ${past.question.number}`;
    view.append(append(node('div', 'section-heading'), node('p', 'small', label), questionSources(past.question, label)));
  }
  view.append(blocksWithoutTitles(blocks));
  if (past) {
    const response = paperResponse(past.question, { key: `worked-${pattern.key}-${number}`, revision: pattern.revision });
    if (response) view.append(response);
  }
  example.steps.forEach((step, index) => {
    if (!groups.length || groups.at(-1).part !== step.part) groups.push({ part: step.part, steps: [] });
    groups.at(-1).steps.push({ step, index });
  });
  for (const group of groups) {
    if (group.part) view.append(node('p', 'example-part', `(${group.part})`));
    view.append(append(node('ol', 'exam-guided'), ...group.steps.map(({ step, index }, position) =>
      guidedCard(pattern, step, `${number}:${index}`, position, group.steps.length, shownFiles))));
  }
  view.append(solutionPanel(() => append(node('div'), renderAnswers(solution, undefined, null, shownFiles),
    ...(past ? [solutionFooter(past.question)] : []))));
  return view;
}

// Several examples sit behind neutral labels, one at a time, so a label never names the case.
function workedPractice(pattern, questionKey) {
  const views = pattern.examples.map(() => null);
  const root = section('Worked practice');
  root.dataset.patternTarget = 'worked';
  const ensure = index => {
    if (!views[index]) {
      views[index] = exampleView(pattern, pattern.examples[index], index);
      if (questionKey && pattern.examples[index].question && (questionKey === '*' || pattern.examples[index].question === questionKey)) {
        views[index] = append(node('details', 'disclosure'), node('summary', '', 'Show worked steps for this question'), views[index]);
      }
      root.append(views[index]);
    }
    return views[index];
  };
  if (pattern.examples.length > 1) {
    const switcher = node('div', 'example-switch'); switcher.setAttribute('role', 'group'); switcher.setAttribute('aria-label', 'Examples');
    const buttons = pattern.examples.map((_, index) => button(`Example ${index + 1}`, () => show(index)));
    const show = shown => {
      ensure(shown);
      views.forEach((view, index) => { if (view) view.hidden = index !== shown; });
      buttons.forEach((control, index) => control.setAttribute('aria-pressed', String(index === shown)));
      if (root.isConnected) askTarget(views[shown]);
    };
    switcher.append(...buttons); root.append(switcher); show(0);
  } else if (pattern.examples.length === 1) {
    ensure(0);
  }
  return root;
}

export function patternReference(pattern, mode = '', questionKey = '') {
  const page = renderPattern(pattern.key, { embedded: true, questionKey });
  const suffix = mode ? `/${mode}` : '';
  return { body: page.root, title: pattern.title, eyebrow: 'Exam pattern', sources: page.sources,
    target: mode && page.root.querySelector(`[data-pattern-target="${mode}"]`), dispose: page.dispose,
    more: { label: 'Open in Exam patterns', href: `#exam/patterns/${pattern.key}${suffix}` } };
}

export function renderPattern(key, { embedded = false, questionKey = '' } = {}) {
  const pattern = patterns.get(key);
  if (!pattern) return null;
  const videoController = new AbortController();
  const item = `pattern:${pattern.key}`, mark = (element, field) => annotateExam(element, item, pattern.revision, field);
  const stats = exam.statistics.patterns[pattern.key];
  const root = node('div', 'exam-pattern');
  root.dataset.askPattern = pattern.key;
  const heading = studyText('h1', '', pattern.title);
  const eyebrow = node('p', 'eyebrow', 'Exam pattern');
  const header = append(node('div', 'unit-header'), eyebrow, heading, mark(studyText('p', 'unit-summary', pattern.summary), 'summary'));
  // Past-exam evidence appears only when there is some; the citation says where the pattern comes from.
  // A frequency means something only across several exams; one exam is listed in the table.
  if (stats.sittings_considered > 1) header.append(node('p', 'small exam-badge', seen(stats)));
  // The pattern is named already, so its concepts can be recalled before the student starts.
  const recall = examRecall(pattern.concepts);
  if (recall) header.append(recall);
  root.append(header, patternVideo(pattern, videoController.signal));
  const cited = sourcesNote(pattern.sources.map(source => source.key), data.sources, data.course.synthetic, pattern.title);
  if (embedded) { eyebrow.remove(); heading.remove(); }
  else pageCitation(cited, eyebrow);
  root.dataset.citations = cited.dataset.sources;
  root.append(section('Recognise it', mark(list('exam-cues', pattern.cues), 'cues')));
  root.append(workflowSection(pattern, mark, !embedded));
  if (pattern.marking?.length) root.append(section('Where the marks are', mark(list('', pattern.marking), 'marking')));
  if (pattern.pitfalls?.length) root.append(pitfallsSection(pattern, mark));
  root.append(workedPractice(pattern, questionKey));
  if (pattern.variations?.length) root.append(section('How it varied', mark(list('', pattern.variations), 'variations')));
  if (pattern.drill?.length) {
    const practice = section('Practise', ...pattern.drill.map(drill => drillItem(drill, pattern)));
    practice.dataset.patternTarget = 'practise';
    root.append(practice);
  }
  if (stats.instances.length) {
    const table = node('table', 'exam-instances'), head = node('tr');
    for (const title of ['Exam', 'Question', 'Points']) { const th = node('th', '', title); th.scope = 'col'; head.append(th); }
    table.append(append(node('thead'), head));
    const body = node('tbody');
    for (const instance of stats.instances) {
      const row = node('tr'), number = node('td');
      // A stored question opens in its paper, so a past instance is practised where it was asked.
      if (instance.stored) { const link = node('a', '', instance.number); setRoute(link, `#exam/paper/${encodeURIComponent(instance.paper)}/${encodeURIComponent(instance.question)}`); number.append(link); }
      else number.textContent = instance.number;
      row.append(node('td', '', `${instance.label}${instance.variant && instance.variant !== instance.label ? ` · ${instance.variant}` : ''}`), number,
        node('td', '', instance.points == null ? '–' : String(instance.points)));
      body.append(row);
    }
    table.append(body);
    const region = append(node('div', 'table-region'), table); region.tabIndex = 0; region.setAttribute('role', 'region'); region.setAttribute('aria-label', 'Past questions of this pattern');
    root.append(section('In past exams', region));
  }
  shareCitations(root, eyebrow);
  return { root, heading, sources: cited, title: plain(pattern.title), items: [item], dispose: () => videoController.abort() };
}
