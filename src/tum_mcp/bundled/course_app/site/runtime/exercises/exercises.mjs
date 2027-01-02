import data from '../../data.mjs';
import { askTarget, setRoute, node, studyText, button, append, announce, sourcesNote, shareCitations, pageCitation, focusHeading, scrollReadingTo, preparationDisclosure, topicRow, shuffled, pillPanel } from '../shell/dom.mjs';
import { renderReading, renderBlockBody, renderAnswers } from '../reading/reading.mjs';
import { arrowPaging, usePager, iconButton, iconGlyph, nextStep, cycleIndex } from '../shell/navigation.mjs';
import { renderResponse, optionExplanations, expectedAnswer } from './exercise-response.mjs';
import { annotateExercise } from '../comments/anchors.mjs';
import { markCompleted, isCompleted } from '../shell/completion.mjs';
import { recallRow, exerciseExamLinks } from '../study/recall.mjs';
import { codeReferences, filesIn } from '../shell/files.mjs';
import { renderCommentedView } from '../comments/comments.mjs';
import { editorWorkspace } from '../shell/workspace.mjs';
import { exerciseVideo } from '../lecture/video.mjs';

const flat = list => list.flatMap(group => group.exercises.map(exercise => ({ group, exercise })));
let sets = data.exercises?.sets || [];
let ordered = flat(sets);
// An Ask agent edit swaps the course data in place; the redraw that follows reads the new sets.
addEventListener('course-data', () => { sets = data.exercises?.sets || []; ordered = flat(sets); });
export const exerciseLink = (group, exercise, step = '') => `#exercises/${group.key}/${exercise.key}${step ? `/${step}` : ''}`;
// Only an upcoming deadline matters while studying; a passed one is left out.
const dueDate = new Intl.DateTimeFormat(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
function due(group) {
  const time = group.due_at && new Date(group.due_at);
  return time && time.getTime() > Date.now() ? `Due ${dueDate.format(time)}` : '';
}
// How a step's answer is reached: one sentence, or blocks such as a derivation or a walkthrough.
function working(step) {
  return typeof step.explanation === 'string' ? studyText('p', '', step.explanation)
    : append(node('div', 'reading-material'), ...step.explanation.map(block => renderBlockBody(block)));
}
// Compare as one piece: the working, with the answer marked where it is reached, so no line
// appears twice. A self-check's model answer is its working; a walkthrough or other drawing
// ends with the expected answer, marked.
function answerWithWorking(step, check, files) {
  const mark = element => {
    if (!element) return;
    element.classList.add('final-answer');
    element.prepend(node('span', 'visually-hidden', 'Answer: '));
  };
  const lastLine = root => [...root.querySelectorAll('.derivation-line')].pop();
  if (check?.kind === 'self_check') {
    const box = expectedAnswer(check, files);
    mark(lastLine(box));
    return [box, working(step)];
  }
  const root = working(step), last = root.lastElementChild;
  if (last?.querySelector('.derivation-line')) mark(lastLine(last));
  else if (last?.matches('.block-body') && last.querySelector(':scope > p, :scope > ul, :scope > ol') && !check) mark(last);
  else if (check) { const answer = expectedAnswer(check); mark(answer); return [root, answer]; }
  return [root];
}

const LABEL_TOKEN = /^(?:[a-z]|[ivx]{1,4}|\d{1,2})$/i;
const bareLabel = text => text.trim().replace(/\.+$/, '').replace(/^\(([^()]*)\)$/, '$1').trim();
const startsWithLabel = (tokens, prefix) => prefix.every((token, index) => token === tokens[index]);
function questionLabel(title, root, parents) {
  const bare = bareLabel(title.replace(/^\s*part\s+/i, ''));
  const matches = [...bare.matchAll(/[a-z]+|\d+/gi)];
  const tokens = matches.map(([token]) => token.toLowerCase());
  if (!tokens.length || tokens.join('') !== bare.toLowerCase().replace(/[\s().]/g, '')
    || !tokens.every(token => LABEL_TOKEN.test(token))) return null;
  const rootLength = root.length < tokens.length && startsWithLabel(tokens, root) ? root.length : 0;
  const relative = tokens.slice(rootLength);
  const parent = parents.findLast(path => path && path.length < relative.length && startsWithLabel(relative, path));
  const remaining = relative.length - (parent?.length || 0);
  if (!remaining || remaining > 3) return null;
  // Keep the original separators in every part of the label the reader has not already seen.
  const lastPrefix = matches[tokens.length - remaining - 1];
  const text = lastPrefix ? bareLabel(bare.slice(lastPrefix.index + lastPrefix[0].length).replace(/^[\s.)]+/, '')) : bare;
  const nearest = parents.findLast(Boolean);
  const path = nearest && relative.length === 1 ? [...nearest, ...relative] : relative;
  return { text: text + '.', path };
}
const problemNumber = text => bareLabel(text.replace(/^\s*(?:problem|exercise|question|task)\s*/i, '')).toLowerCase();

// A category is named only when it groups several sets and says more than their titles.
function categoryLabel(group) {
  const category = group.category || '', members = sets.filter(item => (item.category || '') === category);
  return category && members.length > 1 && !members.every(item => item.title.startsWith(category)) ? category : '';
}

export function exerciseOutline(current = '') {
  const root = node('nav', 'unit-list');
  root.setAttribute('aria-label', 'Course exercises');
  let category = null;
  for (const group of sets) {
    // Otherwise a thin rule marks where the next group starts.
    let starts = false;
    if ((group.category || '') !== category) {
      starts = category !== null; category = group.category || '';
      if (categoryLabel(group)) { root.append(studyText('p', 'small', category)); starts = false; }
    }
    const sheet = node('details', `unit-group exercise-sheet${starts ? ' group-start' : ''}`);
    sheet.open = group.exercises.some(item => item.key === current) || group === sets[0];
    sheet.append(append(node('summary'), studyText('span', '', group.title)));
    const list = node('div', 'group-children');
    for (const exercise of group.exercises) {
      const link = node('a', 'unit-link'); setRoute(link, exerciseLink(group, exercise));
      if (exercise.key === current) link.setAttribute('aria-current', 'page');
      link.append(studyText('span', 'unit-title', `${exercise.label} · ${exercise.title}`));
      list.append(link);
    }
    sheet.append(list); root.append(sheet);
  }
  return root;
}

// Any work on a problem: a viewed solution or a step drafted, hinted, compared, checked or skipped.
export const exerciseStarted = value => value.solutionViewed || Object.values(value.partSolutions).some(part => part.viewed)
  || Object.values(value.steps).some(step => step.draft || step.hints || step.compared || step.skipped || step.checked !== null);
function exerciseStatus(group, exercise, state) {
  if (isCompleted(exerciseLink(group, exercise))) return 'Done';
  return exerciseStarted(state.get(exercise)) ? 'In progress' : 'Not started';
}
// As on the Study home: continue the first problem in progress, or start the first one not started.
function resumeLink(state) {
  const rows = sets.flatMap(group => group.exercises.map(exercise => ({ group, exercise, status: exerciseStatus(group, exercise, state) })));
  const row = rows.find(item => item.status === 'In progress') || rows.find(item => item.status === 'Not started');
  if (!row) return null;
  const go = node('a', 'button primary resume'); setRoute(go, exerciseLink(row.group, row.exercise));
  go.append(iconGlyph('play'), node('span', 'visually-hidden', `${row.status === 'In progress' ? 'Continue' : 'Start'}: `),
    studyText('span', '', `${row.exercise.label} · ${row.exercise.title}`));
  return go;
}
// The Exercises home lists sheets the way the Study home lists topics: a group heading, then
// one row per problem with its status.
function exerciseList(state) {
  const root = node('section', 'home-topics exercise-list');
  root.setAttribute('aria-label', 'Course exercises');
  // Problems not prepared yet, so a partial workspace never looks complete.
  const pending = data.pending || [], unstarted = pending.filter(item => !item.set);
  let category = null;
  for (const group of sets) {
    if ((group.category || '') !== category) {
      category = group.category || '';
      if (categoryLabel(group)) root.append(studyText('h2', 'topic-group', category));
    }
    root.append(studyText('h3', 'topic-group', group.title));
    const meta = [group.week, due(group)].filter(Boolean).join(' · ');
    if (meta) root.append(node('p', 'small sheet-meta', meta));
    if (group.summary) root.append(studyText('p', 'sheet-summary', group.summary));
    for (const entry of pending.filter(item => item.set === group.key)) {
      root.append(studyText('p', 'small pending', `Not prepared yet: ${entry.labels.join(', ')}`));
    }
    root.append(append(node('ul', 'topic-list'), ...group.exercises.map(exercise =>
      topicRow(exerciseLink(group, exercise), `${exercise.label} · ${exercise.title}`, [], exerciseStatus(group, exercise, state)))));
  }
  for (const [provisional, title] of [[false, 'Not prepared yet'], [true, 'Extra practice']]) {
    const entries = unstarted.filter(entry => Boolean(entry.provisional) === provisional);
    if (entries.length) root.append(preparationDisclosure({ title, noun: 'sheet',
      entries: entries.map(entry => ({ title: entry.source, labels: [entry.labels.join(', ')] })),
    }));
  }
  return root;
}

function disclosure(label, content, opened, onToggle) {
  const details = node('details', 'disclosure exercise-disclosure'); details.open = opened;
  // Exercise sections are disclosures rather than headings; mark them so the contents outline lists them.
  const summary = node('summary', '', label); summary.dataset.contentsEntry = '';
  // Guide, Solution and every other exercise section open into the same contained panel.
  content.classList.add('disclosure-panel');
  details.append(summary, content);
  details.addEventListener('toggle', () => onToggle(details.open)); return details;
}
function quietLink(label, href) { const link = node('a', '', label); setRoute(link, href); return link; }

export function renderExercises(hash, state) {
  const root = node('div', 'exercise-workspace'), [, setKey, exerciseKey, stepKey] = hash.split('/');
  let group = sets.find(item => item.key === setKey);
  let exercise = group?.exercises.find(item => item.key === exerciseKey);
  if (!exercise && exerciseKey) {
    group = sets.find(item => item.exercises.some(candidate => candidate.key === exerciseKey));
    exercise = group?.exercises.find(item => item.key === exerciseKey);
  }
  if (!exercise) {
    const heading = node('h1', '', 'Exercises'), header = append(node('div', 'unit-header'), node('p', 'eyebrow', data.course.title), heading);
    root.append(header);
    if (exerciseKey) root.append(node('p', 'notice', 'That exercise is no longer here.'));
    const empty = !sets.length && !data.pending?.some(item => !item.set);
    const resume = resumeLink(state);
    if (resume) header.append(append(node('div', 'cluster home-actions'), resume));
    if (!empty) root.append(exerciseList(state));
    else {
      root.append(node('p', '', 'Exercises have not been prepared for this course.'));
      if (data.units.length) root.append(quietLink('Open Lessons', '#home'));
    }
    return { root, heading, title: 'Exercises', empty };
  }
  const following = ordered[ordered.findIndex(item => item.exercise === exercise) + 1];
  return exercisePage(exercise, {
    state, stepKey, completes: exerciseLink(group, exercise), video: `${group.key}/${exercise.key}`, set: group.key,
    eyebrow: [group.title, exercise.label].filter(Boolean).join(' · '), due: due(group),
    link: step => exerciseLink(group, exercise, step),
    annotate: (element, field, step) => annotateExercise(element, group, exercise, field, step),
    comment: root => renderCommentedView({ ...exercise, setKey: group.key }, 'exercises', root).root,
    onward: following && { href: exerciseLink(following.group, following.exercise), title: following.exercise.title, detail: following.exercise.label },
  });
}

// A reference shares actual exercise drafts but never mounts the IDE or starts playback.
export const exerciseLabel = exercise => /^\d/.test(exercise.label) ? `Exercise ${exercise.label}` : exercise.label;
export function exerciseReference(group, exercise, state) {
  const title = exercise.title, eyebrow = exerciseLabel(exercise);
  const more = { label: 'Open in Exercises', href: exerciseLink(group, exercise) };
  const page = exercisePage(exercise, {
    state, embedded: true, set: group.key, eyebrow, annotate: (element, field, step) => annotateExercise(element, group, exercise, field, step), comment: root => root,
  });
  const header = page.root.querySelector('.unit-header');
  const sources = header.querySelector('.source-note');
  header.remove();
  return { title, eyebrow, more, sources, body: page.root, dispose: page.dispose };
}

// One exercise with optional guided steps and a solution; Exam reuses it for past papers.
export function exercisePage(exercise, options) {
  const { state, stepKey } = options;
  const videoController = new AbortController();
  const root = node('div', 'exercise-workspace');
  const value = state.get(exercise);
  const move = key => {
    if (options.embedded) page.navigateStep(key);
    else location.hash = options.link(key);
  };
  const notice = node('p', 'notice');
  notice.setAttribute('role', 'status');
  notice.hidden = true;
  function notify(message) { notice.hidden = false; notice.textContent = message; }
  const save = finish => state.save(exercise, notify, finish);
  const requestedStep = stepKey || value.lastStep;
  const workspaceFiles = filesIn(exercise.statement);
  const heading = studyText('h1', '', exercise.title), header = node('div', 'unit-header');
  const target = (element, field, step = '') => options.annotate(element, field, step);
  const activityChanged = () => root.dispatchEvent(new Event('study-activity-change', { bubbles: true }));
  const eyebrow = studyText('p', 'eyebrow', options.eyebrow);
  header.append(eyebrow);
  if (options.questionSources) pageCitation(options.questionSources, eyebrow);
  // The deadline has its own line under the label, so a narrow task panel never splits it.
  if (options.due) header.append(node('p', 'eyebrow due', options.due));
  header.append(heading);
  if (exercise.kind === 'distilled') {
    const practice = node('p', 'small practice-for', 'Practice for ');
    exercise.distilled_from.forEach((key, index) => {
      const original = ordered.find(entry => entry.exercise.key === key);
      if (!original) return;
      if (index) practice.append(', ');
      practice.append(quietLink(`${original.exercise.label} · ${original.exercise.title}`, exerciseLink(original.group, original.exercise)));
    });
    header.append(practice);
  }
  root.append(header, notice);
  const projectBlock = !options.embedded && exercise.statement.find(block => block.kind === 'files');
  // Under a "Question N" heading the statement's own block titles would only repeat it.
  const statement = options.guideOnly ? node('div') : options.untitledStatement
    ? append(node('div', 'exam-stem'), ...exercise.statement.map(block => renderBlockBody(block, { skipFiles: projectBlock })))
    : renderReading({ blocks: options.embedded ? exercise.statement.map(block => block.kind === 'files'
      ? { ...block, files: block.files.map(file => ({ ...file, editable: false })) } : block) : exercise.statement },
      { skipFiles: projectBlock, withVideo: !options.embedded });
  if (!options.embedded) statement.id = 'exercise-question';
  [...statement.querySelectorAll(options.untitledStatement ? '.block-body' : '.reading-material')].forEach((element, index) => target(element, `statement:${index}`));
  const partSections = new Map(), cited = new Set(), parentLabels = [];
  const number = problemNumber(exercise.label);
  const rootLabel = /^\d+(?:\.\d+)*$/.test(number) ? number.split('.') : [];
  let partSection = null, partLevel = 0, partDepth = 0;
  for (const section of [...statement.children]) {
    const block = exercise.statement[Number(section.dataset.blockIndex)];
    const part = Object.entries(exercise.part_blocks || {}).find(([, key]) => key === block?.key)?.[0];
    if (part) {
      partSection = node('div', 'exercise-part'); partSection.dataset.part = part;
      statement.insertBefore(partSection, section); partSections.set(part, partSection);
      partLevel = block.level || 1; partDepth = 0;
    } else if (partSection && block?.title && (block.level || 1) <= partLevel) {
      partSection = null;
    }
    if (partSection) partSection.append(section);
    if (!block || options.untitledStatement) continue;
    // A title that only repeats the problem number or a question label is not a heading:
    // the number is in the eyebrow, and a label hangs before its question text.
    const heading = section.querySelector(':scope > .reading-material > .section-heading');
    const title = heading?.querySelector(':scope > :is(h2, h3, h4, h5, h6)');
    const level = block.level || 1;
    if (title) parentLabels.length = level - 1;
    const repeatsNumber = title && level === 1 && !part && rootLabel.length > 0 && problemNumber(block.title) === number;
    const label = title && !repeatsNumber ? questionLabel(block.title, rootLabel, parentLabels) : null;
    const sourceKey = `${[...block.sources].sort().join(',')}|${block.pages || ''}`;
    if (label || repeatsNumber) {
      title.remove(); heading.classList.add('untitled');
      // The citation shows once while the following questions cite the same pages.
      if (cited.has(sourceKey) && !block.insight) heading.remove();
    }
    cited.add(sourceKey);
    if (!label) continue;
    parentLabels[level - 1] = label.path;
    const indented = part ? partSection : section;
    indented.classList.add('labelled');
    indented.style.setProperty('--indent', String(level - (part || !partSection ? 0 : partDepth)));
    if (part) partDepth = level;
    const marker = node('span', 'question-label', label.text);
    const first = section.querySelector('.block-body > p');
    if (first) first.prepend(marker, ' ');
    else section.querySelector('.reading-material').prepend(append(node('p'), marker));
  }
  // A coding exercise's project leaves the statement for the editor workspace; comment anchors
  // were set above, so the other blocks keep their places.
  const shownProject = projectBlock && statement.querySelector('.project');
  if (shownProject) {
    // Untitled blocks after the project share its section, so only the project's own body
    // leaves; its section goes too once nothing else is in it.
    const own = shownProject.closest('.block-body') || shownProject, section = own.closest('.read-section');
    own.remove();
    if (section && !section.querySelector('.block-body, dl.definitions')) section.remove();
    else if (section && exercise.statement[Number(section.dataset.blockIndex)] === projectBlock) {
      section.querySelector(':scope > .reading-material > .section-heading > :is(h2, h3, h4, h5, h6)')?.remove();
    }
  }
  // Collect only rows left with a book icon, before guides add their own headings.
  const sourceRows = options.untitledStatement ? [] : [...statement.querySelectorAll(
    '.read-section > .reading-material > .section-heading:has(> .source-note:only-child)'
  )];
  let workspace = null;
  const openStepFile = step => {
    const file = step.check?.kind === 'self_check' && step.check.file;
    if (workspace && file) workspace.ide.open(file);
  };
  if (options.response) statement.append(options.response);
  root.append(statement);
  // The lesson first, then the cheatsheet entry, then the exam patterns that use it.
  const examLinks = options.set ? exerciseExamLinks(options.set, exercise.key) : { patterns: [], ideas: [] };
  const recall = recallRow([...exercise.prerequisites.map(prerequisite => {
    const unit = data.units.find(item => item.key === prerequisite.unit);
    const index = unit ? unit.blocks.findIndex(item => prerequisite.block && item.key === prerequisite.block) : -1;
    // Before Study is prepared, the explanation itself is the reminder.
    if (!unit) return { label: prerequisite.explanation };
    // An untitled block is named by the section it continues.
    const named = unit.blocks.slice(0, index + 1).reverse().find(item => item.title || item.term);
    return { label: named ? named.title || named.term : unit.title, line: prerequisite.explanation, unit: prerequisite.unit, block: prerequisite.block };
  }), ...examLinks.ideas, ...examLinks.patterns].filter((item, at, all) => all.findIndex(other => other.label === item.label) === at));
  if (options.questionRecall) statement.after(options.questionRecall);
  else if (recall) root.insertBefore(recall, statement);
  // One guide per original part, as each part is its own problem; a single-part exercise has one.
  const groups = [];
  for (const step of exercise.steps) {
    const last = groups[groups.length - 1];
    if (last && last.part === (step.part || null)) last.steps.push(step);
    else groups.push({ part: step.part || null, steps: [step] });
  }
  const multi = groups.length > 1;
  const onward = options.onward && nextStep(options.onward);
  const help = node('div', 'exercise-help');
  function verdict(correct, ...paragraphs) {
    const section = node('section', `feedback${correct ? '' : ' incorrect'}`);
    section.append(node('h3', '', correct ? 'Correct' : 'Not quite'), ...paragraphs);
    return section;
  }
  const guides = groups.map((group, groupIndex) => {
    const steps = group.steps, lastGroup = groupIndex === groups.length - 1;
    const partBlock = !options.untitledStatement && group.part
      && exercise.statement.find(block => block.key === exercise.part_blocks[group.part]);
    const guideLevel = partBlock ? (partBlock.level || 1) + 2 : 2;
    const panel = node('section', 'exercise-step');
    const owns = key => steps.some(item => item.key === key);
    const opened = Boolean(stepKey) ? owns(stepKey) : value.helpOpen && (owns(value.lastStep) || (!multi));
    let index = steps.findIndex(item => item.key === (stepKey || value.lastStep));
    if (index < 0) index = 0;
    const navigation = node('div', 'step-navigation'), counter = node('span', 'step-count');
    const prev = iconButton('Previous step', 'left', event => { event.currentTarget.focus({ preventScroll: true }); move(steps[cycleIndex(index - 1, steps.length)].key); });
    const next = iconButton('Next step', 'right', event => {
      event.currentTarget.focus({ preventScroll: true });
      const savedStep = value.steps[steps[index].key];
      if (savedStep.checked === null && !savedStep.compared) savedStep.skipped = true;
      save();
      move(steps[cycleIndex(index + 1, steps.length)].key);
    });
    navigation.append(append(node('p', 'small'), counter), prev, next);
    const body = node('div', 'step-body'); panel.append(navigation, body);
    arrowPaging(panel, prev, next, { active: opened });
    let painted = false, lastTitle = null;
    function paint() {
      painted = true;
      const step = steps[index], saved = value.steps[step.key];
      value.lastStep = step.key; body.replaceChildren();
      counter.textContent = `Step ${index + 1} of ${steps.length}`;
      prev.disabled = next.disabled = steps.length < 2;
      body.dataset.askStep = String(index + 1);
      const title = target(studyText(`h${Math.min(6, guideLevel)}`, '', step.prompt), 'prompt', step.key);
      title.dataset.stepPrompt = '';
      lastTitle = title;
      const citations = step.sources?.length ? step.sources : step.check?.graph?.sources || step.check?.plot?.sources || exercise.sources.map(item => item.key);
      body.append(append(node('div', 'section-heading'), title, sourcesNote(citations, data.sources, data.course.synthetic, step.prompt)));
      if (step.blocks?.length) {
        const rich = renderReading({ blocks: step.blocks }, { depth: guideLevel, inherited: citations });
        [...rich.querySelectorAll('.reading-material')].forEach((element, i) => target(element, `block:${i}`, step.key));
        body.append(rich);
      }
      if (step.code?.length) body.append(codeReferences(step.code, workspaceFiles, { compact: Boolean(projectBlock) }));
      for (const copy of state.alternatives(exercise, step)) {
        const other = node('details', 'notice');
        other.append(node('summary', '', 'Another saved response'),
          node('p', '', copy.draft || 'No answer entered'),
          button('Use this response', () => copy.resolve(true, notify), 'quiet'),
          button('Keep current response', () => copy.resolve(false, notify), 'quiet'));
        body.append(other);
      }
      const feedback = node('div', 'exercise-feedback');
      feedback.setAttribute('role', 'status'); feedback.setAttribute('aria-live', 'polite');
      let checked = saved.checked === saved.draft && saved.checked !== null;
      const check = step.check;
      // Only a choice is checked; every other step, including one without a check, is compared.
      const compares = !check || check.kind !== 'choice';
      const response = renderResponse(check, saved.draft, text => {
        const wasCompared = saved.compared, wasChecked = checked;
        saved.draft = text.slice(0, 64000); saved.checked = null; checked = false; saved.compared = false;
        save();
        if (!compares || wasCompared || wasChecked) { update(); activityChanged(); }
      // In the workspace the step's own file is already open beside it.
      }, `exercise-${exercise.key}-${step.key}`, [...(step.code || []).map(ref => ref.path), ...(projectBlock && check?.file ? [check.file] : [])]);
      if (response.root.matches('.reading-material')) target(response.root, 'graph', step.key);
      for (const element of response.root.querySelectorAll('.reading-material')) target(element, 'graph', step.key);
      const primary = button('', event => {
        if (event.detail > 1) return;
        const result = response.validate();
        if ((checked && result.correct) || (compares && saved.compared)) { advance(); return; }
        if (compares) { saved.compared = true; state.attempt(exercise, step); }
        else if (result.valid) { saved.checked = saved.draft; checked = true; state.attempt(exercise, step, result.correct); }
        save(); update(); activityChanged();
      }, 'primary');
      primary.addEventListener('keydown', event => { if (event.repeat) event.preventDefault(); });
      const hints = node('div', 'exercise-hints stack');
      function paintHelp() {
        hints.replaceChildren();
        for (const [i, text] of step.hints.slice(0, saved.hints).entries()) hints.append(target(studyText('p', '', text), `hint:${i}`, step.key));
      }
      // Hints are the only help before Compare; Compare is the one place the answer and its reasoning appear.
      const hint = button('', () => {
        if (saved.hints >= step.hints.length) return;
        saved.hints++; announce(step.hints[saved.hints - 1]);
        paintHelp(); update(); save(); activityChanged();
      }, 'secondary');
      const finishes = index === steps.length - 1 && lastGroup;
      function update() {
        const result = response.validate(); feedback.replaceChildren(); target(feedback, 'feedback', step.key);
        response.showResult(!compares && checked);
        if (compares && saved.compared) {
          const section = node('section', 'feedback compare');
          section.append(node('h3', '', 'Answer'));
          if (typeof step.explanation === 'string' && check?.kind !== 'self_check') {
            if (check) section.append(expectedAnswer(check));
            section.append(working(step));
          } else section.append(...answerWithWorking(step, check, workspaceFiles));
          if (check?.feedback) section.append(append(node('p', 'small'), node('strong', '', 'If yours differs: '), studyText('span', '', check.feedback)));
          feedback.append(section);
        } else if (checked && result.valid) {
          // A choice opens with the chosen option's feedback, as in Practice; Explain covers the rest.
          const choice = check.kind === 'choice', said = (choice || !result.correct ? result.repairs : []).map(repair => studyText('p', '', repair));
          const section = verdict(result.correct, ...said, ...(result.correct ? [working(step)] : []));
          if (choice) section.append(optionExplanations(shuffled(check.options, `exercise-${exercise.key}-${step.key}`), check.correct, result.chosen));
          feedback.append(section);
        }
        const ready = compares ? saved.compared : checked && result.correct;
        primary.textContent = ready ? (finishes ? 'Finish' : 'Next step') : compares ? 'Compare' : 'Check';
        primary.disabled = Boolean(check && !compares && !result.valid);
        hint.textContent = 'Hint';
        hint.hidden = ready || saved.hints >= step.hints.length;
      }
      // The answer appears before the button that moves on, so the student reads it first.
      const actions = append(node('div', 'cluster exercise-actions'), primary, hint);
      body.append(response.root, hints, feedback, actions);
      paintHelp();
      function advance() {
        if (index < steps.length - 1) { move(steps[index + 1].key); return; }
        // The last step of one part leads to the next part's guide.
        if (!lastGroup) { move(groups[groupIndex + 1].steps[0].key); return; }
        // Finishing the last step marks the exercise completed, as right-clicking its entry does.
        if (options.completes) save(() => {
          markCompleted(options.completes, exercise.revision);
          announce('Marked completed.');
        });
        const destination = onward?.querySelector('a');
        if (destination) { scrollReadingTo(onward); destination.focus({ preventScroll: true }); }
      }
      update(); if (root.dataset.citations !== undefined) shareCitations(root, eyebrow); return title;
    }
    return { part: group.part, reveal: () => {}, steps, panel, navigation, owns, opened, paint, ensurePainted: () => (painted ? lastTitle : paint()), get painted() { return painted; }, get title() { return lastTitle; }, get index() { return index; }, set index(value) { index = value; } };
  });
  const active = guides.find(guide => guide.owns(requestedStep)) || guides[0];
  if (stepKey) active?.ensurePainted();
  if (active) value.lastStep = active.steps[active.index].key;
  root.append(help);
  let trim = null;
  // Guide and Solution share one pill and one panel per part; the open segment is remembered.
  const guideValue = guide => `guide:${guides.indexOf(guide)}`;
  function helpPill(own, solution, solutionOpen, saveSolution) {
    const segments = own.map(guide => ({ value: guideValue(guide), label: own.length > 1 && guide.part ? `Guide ${guide.part}` : 'Guide', content: () => { guide.ensurePainted(); return guide.panel; } }));
    if (solution) segments.push({ value: 'solution', label: 'Solution', content: solution });
    const openGuide = own.find(guide => guide.opened);
    const selected = options.embedded ? null : solution && solutionOpen ? 'solution' : openGuide ? guideValue(openGuide) : null;
    const choose = chosen => {
      const guide = guides.find(item => guideValue(item) === chosen);
      value.helpOpen = Boolean(guide);
      if (guide) { value.lastStep = guide.steps[guide.index].key; usePager(guide.panel); }
      if (solution) saveSolution(chosen === 'solution');
      if (chosen && root.dataset.citations !== undefined) shareCitations(root, eyebrow);
      save(); activityChanged();
    };
    const pill = pillPanel('Help', segments, { selected, onChange: choose });
    for (const guide of own) guide.reveal = () => { pill.open(guideValue(guide)); choose(guideValue(guide)); };
    return pill.element;
  }
  const placed = new Set();
  if (options.guideOnly) {
    header.remove(); statement.remove(); recall?.remove();
    if (guides.length === 1) {
      active.ensurePainted();
      help.append(active.panel);
    } else help.append(helpPill(guides, null));
  } else if (partSections.size) {
    exercise.parts.forEach((part, index) => {
      const saved = value.partSolutions[part], own = guides.filter(guide => guide.part === part);
      own.forEach(guide => placed.add(guide));
      const answer = () => renderAnswers(exercise.solution, (element, field) => target(element, field), index, workspaceFiles);
      partSections.get(part).append(append(node('div', 'exercise-part-help'), helpPill(own, answer, saved.open, opened => {
        saved.open = opened; saved.viewed ||= opened;
      })));
    });
    const loose = guides.filter(guide => !placed.has(guide));
    if (loose.length) help.append(helpPill(loose, null));
    if (options.video) help.append(exerciseVideo(exercise, options.video, null, videoController.signal));
  } else {
    const solution = node('div', 'solution-answers');
    let solutionBuilt = false;
    function ensureSolution() {
      if (solutionBuilt) return solution;
      solutionBuilt = true;
      const built = renderAnswers(exercise.solution, (element, field) => target(element, field), null, workspaceFiles);
      if (options.solutionFooter) built.append(options.solutionFooter());
      const videoSlot = solution.querySelector(':scope > .video-slot');
      const nodes = [...built.childNodes];
      if (videoSlot) videoSlot.before(...nodes);
      else solution.append(...nodes);
      return solution;
    }
    help.append(helpPill(guides.filter(guide => guide.steps.length), ensureSolution, value.solutionOpen, opened => {
      value.solutionOpen = opened; value.solutionViewed ||= opened;
    }));
    if (options.video) {
      if (exercise.parts?.length > 1) help.append(exerciseVideo(exercise, options.video, null, videoController.signal));
      else exerciseVideo(exercise, options.video, solution, videoController.signal);
    }
  }
  if (exercise.transfer) {
    const answer = node('details', 'disclosure answer-reveal');
    answer.append(node('summary', '', 'Compare'), append(node('section', 'feedback compare'), node('h3', '', 'Answer'),
      target(append(node('div', 'reading-material'), ...exercise.transfer.answer.map(block => renderBlockBody(block))), 'transfer-answer')));
    answer.addEventListener('toggle', activityChanged);
    help.append(disclosure('Try another', append(node('div', 'stack'), target(studyText('p', '', exercise.transfer.prompt), 'transfer-prompt'), answer), false, activityChanged));
  }
  if (onward) root.append(onward);
  shareCitations(root, eyebrow);
  // The prompt and numbered questions can cite different documents or pages.
  // Keep the original links and locators together in one header menu.
  let sourceList = null;
  for (const row of sourceRows) {
    const note = row.firstElementChild;
    if (note && !note.hidden) {
      const list = note.querySelector('.citation-panel ul');
      if (!sourceList) {
        pageCitation(note, eyebrow, 'Sources');
        sourceList = list;
      } else {
        for (const item of [...list.children]) {
          if (![...sourceList.children].some(other => other.isEqualNode(item))) sourceList.append(item);
        }
      }
    }
    row.remove();
  }
  const task = options.comment(root);
  if (projectBlock) {
    // The same count the step's own guide shows: within its part.
    const ownSteps = step => exercise.steps.filter(item => (item.part || null) === (step.part || null));
    const stepLabel = () => {
      const step = exercise.steps.find(item => item.key === value.lastStep);
      return step ? `${ownSteps(step).indexOf(step) + 1}/${ownSteps(step).length}` : '';
    };
    // Each solved file's explained sections: the walkthrough stops of the steps that write it and
    // of the Solution, in line order. A range explained twice keeps its step's note.
    const notes = new Map();
    const addNotes = (refs, step) => {
      for (const ref of refs || []) for (const stop of ref.walkthrough || []) {
        const [first, last = first] = String(stop.lines).split('-').map(Number);
        if (!notes.has(ref.path)) notes.set(ref.path, []);
        const list = notes.get(ref.path);
        if (!list.some(item => item.first === first && item.last === last)) list.push({ first, last, note: stop.note, step });
      }
    };
    for (const step of exercise.steps) addNotes(step.check?.solution_code, { key: step.key, label: ownSteps(step).indexOf(step) + 1, prompt: step.prompt });
    for (const answer of exercise.solution.answers) addNotes(answer.code, null);
    for (const list of notes.values()) list.sort((a, b) => a.first - b.first);
    // A link to the step already in the address changes nothing, so that step is shown directly.
    const openStep = key => { if (location.hash === options.link(key)) page.navigateStep(key); else location.hash = options.link(key); };
    const stepFile = active?.steps[active.index]?.check?.kind === 'self_check' ? active.steps[active.index].check.file : null;
    workspace = editorWorkspace({ block: projectBlock, task, exerciseKey: exercise.key, stepLabel, notes, openStep, initialFile: stepFile });
    target(workspace.querySelector('.project'), 'statement:' + exercise.statement.indexOf(projectBlock));
  }
  const page = { root: workspace || task, workspace: Boolean(workspace),
    heading: stepKey ? active.panel.querySelector('[data-step-prompt]') : heading,
    // A guided past question is labelled and titled "Question N"; the header names it once.
    title: [...new Set([exercise.label, exercise.title])].join(' · '), current: exercise.key,
    dispose() { trim?.(); videoController.abort(); },
    navigateStep(key) {
      const guide = guides.find(item => item.owns(key));
      if (!guide) return false;
      const nextIndex = guide.steps.findIndex(item => item.key === key), navigation = guide.navigation;
      const usingArrows = navigation.contains(document.activeElement);
      const previousTop = navigation.getBoundingClientRect().top;
      const scroller = root.closest('.reference-panel, .ide-task') || (matchMedia('(max-width: 799px)').matches ? document.scrollingElement : root.closest('main'));
      trim?.(); root.style.paddingBottom = '0px';
      const wasPainted = guide.painted;
      guide.index = nextIndex; guide.reveal();
      const prompt = wasPainted ? guide.paint() : guide.title;
      openStepFile(guide.steps[nextIndex]);
      if (usingArrows) { if (document.activeElement.disabled) navigation.querySelector('button:not(:disabled)')?.focus({ preventScroll: true }); }
      else focusHeading(prompt);
      if (previousTop >= 0 && previousTop <= innerHeight - 44) {
        const desired = scroller.scrollTop + navigation.getBoundingClientRect().top - previousTop;
        const space = Math.max(0, desired - (scroller.scrollHeight - scroller.clientHeight));
        if (space) root.style.paddingBottom = `${Math.ceil(space)}px`;
        scroller.scrollTo({ top: desired, behavior: 'instant' });
        if (space) {
          // The padding only holds the arrows in place; it shrinks as the student scrolls up,
          // so the page never offers empty space below its end.
          const target = scroller === document.scrollingElement ? window : scroller;
          const shrink = () => {
            const padding = parseFloat(root.style.paddingBottom) || 0;
            const need = Math.max(0, Math.ceil(scroller.scrollTop + scroller.clientHeight - (scroller.scrollHeight - padding)));
            if (need < padding) root.style.paddingBottom = `${need}px`;
            if (!need) trim();
          };
          trim = () => { target.removeEventListener('scroll', shrink); trim = null; };
          target.addEventListener('scroll', shrink, { passive: true });
        }
      } else scrollReadingTo(navigation);
      announce(`Step ${nextIndex + 1} of ${guide.steps.length}. ${guide.steps[nextIndex].prompt}`);
      askTarget(prompt);
      activityChanged(); return true;
    } };
  return page;
}
