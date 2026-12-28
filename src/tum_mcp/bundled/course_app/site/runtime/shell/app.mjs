import data from '../../data.mjs';
import { installRoutes, setRoute, node, studyText, button, append, focusHeading, scrollReadingTo, confirmAction, shareCitations, SECTION_HEADING, preparationDisclosure, topicRow } from './dom.mjs';
import { renderCommentedView, stopComments } from '../comments/comments.mjs';
import { renderReading } from '../reading/reading.mjs';
import { renderExplore } from '../study/explore.mjs';
import { renderPractice } from '../study/learning.mjs';
import { renderFlashcards, flashcardShortcut } from '../study/flashcards.mjs';
import { renderSidebar, nextStep, contentsOutline, iconGlyph, workspacePicker } from './navigation.mjs';
import { revisionDeck, topicPicker, itemKey } from '../study/revision.mjs';
import { clearExerciseCompletions } from './completion.mjs';
import { exerciseState, exercisePrefix } from '../exercises/exercise-state.mjs';
import { renderExercises, exerciseOutline } from '../exercises/exercises.mjs';
import { renderLectures, lectureOutline } from '../lecture/lectures.mjs';
import { renderExam, examOutline } from '../exam/exam.mjs';
import { examPrefix } from '../exam/exam-state.mjs';
import { loadAudio, hasAudio, renderAudio, audioOutline, mountAudioDock, syncDock, audioShortcut } from '../audio/audio.mjs';

const storageKey = `study-space:${data.course.identity}:progress:v1`;
let memoryOnly = false;
const persistenceNote = node('p', 'notice'); persistenceNote.setAttribute('role', 'status');
function showPersistence() {
  persistenceNote.hidden = !memoryOnly;
  persistenceNote.textContent = memoryOnly ? 'Progress cannot be saved. It stays in memory for this session.' : '';
}
function readStored(key, fallback) {
  try { const raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; }
  catch { memoryOnly = true; return fallback; }
}
function store(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { memoryOnly = true; showPersistence(); return false; }
}
const workspaces = [...(data.workspaces || ['study'])];
const positionKey = `course-app:${data.course.identity}:positions:v1`;
const rawPositions = readStored(positionKey, {});
const positions = rawPositions && typeof rawPositions === 'object' && !Array.isArray(rawPositions) ? rawPositions : {};
let exercisePageView, currentScrollContainer = null;
let workspace = 'study', renderedHash = '', unavailable = false, routeMessage = '';
const exercises = exerciseState(readStored, store);
const ratingPrefix = `${storageKey}:rating:`;
function validRatings(value) {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value).filter(([key, rating]) => key.length < 300 && typeof rating === 'boolean')) : {};
}
const progress = {};
// Keep existing ratings as a baseline. Each new answer owns one key across all tabs.
function readRating(name) {
  const suffix = name.slice(ratingPrefix.length), separator = suffix.indexOf(':');
  const kind = suffix.slice(0, separator), key = suffix.slice(separator + 1);
  if (!['cards', 'questions'].includes(kind) || !key || key.length >= 300) return;
  const rating = readStored(name, null);
  if (typeof rating === 'boolean') progress[kind][key] = rating;
  else delete progress[kind][key];
}
function loadProgress() {
  const saved = readStored(storageKey, {});
  progress.cards = validRatings(saved?.cards);
  progress.questions = validRatings(saved?.questions);
  try {
    for (const name of Object.keys(localStorage)) if (name.startsWith(ratingPrefix)) readRating(name);
  } catch { memoryOnly = true; }
}
loadProgress();
for (const unit of data.units) {
  const previous = unit.progressFrom;
  if (!previous) continue;
  for (const kind of ['cards', 'questions']) {
    for (const key of previous[kind]) {
      const rating = progress[kind][`${unit.key}:${previous.previous}:${key}`];
      const current = itemKey(unit, { key });
      if (typeof rating === 'boolean' && progress[kind][current] === undefined) {
        progress[kind][current] = rating;
        store(`${ratingPrefix}${kind}:${current}`, rating);
      }
    }
  }
}
const preferredTheme = readStored('study-space:theme', null);
document.documentElement.dataset.theme = ['light', 'dark'].includes(preferredTheme) ? preferredTheme : matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
const states = new Map(), answers = new Map(), views = ['content', 'flashcards', 'practice'];
const selectionKey = `${storageKey}:revision`, lastKey = `${storageKey}:last`;
// Until the student chooses topics, Revision covers the whole course.
const storedSelection = readStored(selectionKey, null);
const selectedTopics = new Set(Array.isArray(storedSelection)
  ? storedSelection.filter(key => data.units.some(unit => unit.key === key)) : data.units.map(unit => unit.key));
const narrow = matchMedia('(max-width: 799px)');
const navigationState = { collapsed: narrow.matches };
let currentIndex = 0, currentView = 'content', revising = false, home = false, reviewing = false;
let main, unitHeading, unitEyebrow = null, step, headerDetails = [], syncMode = () => {};
let disposeView = () => {};
let studyVideo;
const tabButtons = new Map(), panels = new Map();
let unitByKey = new Map(data.units.map(unit => [unit.key, unit]));
const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;

function unitProgress(unit) {
  const result = (items, kind) => items.map(item => progress[kind][itemKey(unit, item)]);
  const questions = result(unit.questions, 'questions'), cards = result(unit.flashcards, 'cards');
  return {
    total: questions.length, answered: questions.filter(value => typeof value === 'boolean').length,
    correct: questions.filter(value => value === true).length,
    cards: cards.length, rated: cards.filter(value => typeof value === 'boolean').length,
    known: cards.filter(value => value === true).length,
  };
}
function practiceLabel(result) {
  return result.answered === result.total ? `${result.correct} of ${result.total} correct` : `${result.answered} of ${result.total} answered`;
}
// Review mode pools only items the student marked Again or answered incorrectly.
function needsReview(kind, key) { return progress[kind === 'flashcards' ? 'cards' : 'questions'][key] === false; }
function reviewItems(units, kind) {
  return units.reduce((sum, unit) => sum + unit[kind].filter(item => needsReview(kind, itemKey(unit, item))).length, 0);
}
function reviewCount(units) { return reviewItems(units, 'flashcards') + reviewItems(units, 'questions'); }
function selectedUnits() { return data.units.filter(unit => selectedTopics.has(unit.key)); }
function saveRating(kind, key, rating) {
  progress[kind][key] = rating;
  store(`${ratingPrefix}${kind}:${key}`, rating);
  const sep = key.indexOf(':');
  updateProgress(sep > 0 ? key.slice(0, sep) : null);
}
function showPracticeProgress(label, result) {
  label.hidden = !result.answered;
  if (result.answered === result.total && result.correct === result.total) {
    const score = node('span', 'visually-hidden', practiceLabel(result));
    label.replaceChildren(iconGlyph('check'), score);
    label.classList.add('practice-complete');
  } else {
    label.classList.remove('practice-complete');
    label.textContent = practiceLabel(result);
  }
}
function updateProgress(changedKey = null) {
  showPersistence();
  const changed = changedKey && unitByKey.get(changedKey);
  if (changed) {
    const result = unitProgress(changed);
    for (const label of document.querySelectorAll(`[data-study-progress="${CSS.escape(changedKey)}"]`)) {
      showPracticeProgress(label, result);
    }
  } else {
    for (const label of document.querySelectorAll('[data-study-progress]')) {
      const target = unitByKey.get(label.dataset.studyProgress);
      if (!target) continue;
      const result = unitProgress(target);
      showPracticeProgress(label, result);
    }
  }
  syncMode();
}
function stateFor(unit) {
  const key = revising ? '$revision' : unit.key;
  if (!states.has(key)) states.set(key, { card: 0, revealed: false, question: 0, answers });
  return states.get(key);
}
function activeUnit() { return revising ? revisionDeck(selectedTopics, reviewing ? needsReview : undefined) : data.units[currentIndex]; }
function activeViews() { return revising ? views.slice(1) : [...views, ...(activeUnit()?.explore?.length ? ['explore'] : [])]; }
function viewHash(view) { return revising ? `#revision?view=${view}${reviewing ? '&mode=review' : ''}` : `#${data.units[currentIndex].key}/${view}`; }
function stripLessonsPrefix(raw) {
  return raw.replace(/^(?:study|lessons)(?:\/|$)/, '');
}
function normalizeHash(value) {
  if (typeof value !== 'string') return '';
  const stripped = stripLessonsPrefix(value.replace(/^#/, ''));
  return !stripped || stripped === 'home' ? '#home' : `#${stripped}`;
}
function activeScrollTop() {
  if (narrow.matches) return scrollY;
  return (currentScrollContainer?.isConnected ? currentScrollContainer : main)?.scrollTop || 0;
}
function setActiveScrollTop(top) {
  if (narrow.matches) { window.scrollTo(0, top); return; }
  const target = currentScrollContainer?.isConnected ? currentScrollContainer : main;
  if (target) target.scrollTop = top;
}
function remember() {
  if (unavailable) return;
  if (workspace === 'study' && !home) {
    if (currentView !== 'explore') store(lastKey, viewHash(currentView).slice(1));
    store(`${positionKey}:lastWorkspace`, 'study');
  } else if (workspace !== 'study' && location.hash.split(/[/?]/).length > 1) store(`${positionKey}:lastWorkspace`, workspace);
}
function rememberPosition() {
  if (!main?.isConnected) return;
  positions[workspace] = { hash: renderedHash, scroll: activeScrollTop() };
  store(positionKey, positions);
}
function workspaceHref(value) {
  const saved = positions[value]?.hash;
  return value === workspace ? location.hash || (value === 'study' ? '#home' : `#${value}`)
    : typeof saved === 'string' && saved.startsWith('#') ? saved : value === 'study' ? '#lessons/home' : `#${value}`;
}
function readingStart() {
  window.scrollTo({ top: 0, behavior: 'instant' });
  if (main) main.scrollTop = 0;
  if (currentScrollContainer?.isConnected) currentScrollContainer.scrollTop = 0;
}
function changeView(view, fromBottom = false) {
  if (view === 'content' && currentView === 'content') return;
  currentView = view; history.replaceState(null, '', viewHash(view)); remember();
  renderedHash = location.hash;
  renderPanel();
  if (fromBottom) { readingStart(); tabButtons.get(view).focus({ preventScroll: true }); }
}
// A review pass starts unanswered; saved results stay until the student checks again.
function clearReviewAnswers() {
  for (const unit of data.units) for (const item of unit.questions) {
    const key = itemKey(unit, item);
    if (needsReview('questions', key)) answers.delete(key);
  }
}
function stepTarget(unit) {
  if (revising) {
    return currentView === 'flashcards' && unit.questions.length
      ? { href: viewHash('practice'), title: 'Practice', detail: plural(unit.questions.length, 'question'), activate: () => changeView('practice', true) } : null;
  }
  if (currentView === 'content') return { href: viewHash('flashcards'), title: 'Flashcards', detail: plural(unit.flashcards.length, 'card'), activate: () => changeView('flashcards', true) };
  if (currentView === 'flashcards') return { href: viewHash('practice'), title: 'Practice', detail: plural(unit.questions.length, 'question'), activate: () => changeView('practice', true) };
  if (currentView === 'explore') return { href: viewHash('content'), title: 'Back to Content', activate: () => changeView('content', true) };
  const following = data.units[currentIndex + 1];
  return following ? { href: `#${following.key}/content`, title: following.title, detail: `${following.minutes} min` }
    : { href: '#revision?view=flashcards', title: 'Revision', detail: 'Cards and questions across topics' };
}
function emptyMessage() {
  if (!selectedTopics.size) return 'Select topics to start revising.';
  return currentView === 'flashcards' ? 'No cards marked Again in these topics.' : 'No incorrect answers in these topics.';
}
function renderPanel() {
  studyVideo?.abort();
  studyVideo = currentView === 'content' ? new AbortController() : null;
  const videoSignal = studyVideo?.signal;
  stopComments();
  const unit = activeUnit(), ui = stateFor(unit);
  ui.card = Math.min(ui.card, Math.max(0, unit.flashcards.length - 1));
  ui.question = Math.min(ui.question, Math.max(0, unit.questions.length - 1));
  for (const [view, tab] of tabButtons) {
    const label = { content: 'Content', flashcards: 'Flashcards', practice: 'Practice', explore: 'Explore' }[view];
    const count = view === 'flashcards' ? ` · ${unit.flashcards.length}` : view === 'practice' ? ` · ${unit.questions.length}` : '';
    tab.replaceChildren(node('span', '', label));
    if (count) tab.append(node('span', 'tab-count', count));
    tab.setAttribute('aria-label', label + count);
    tab.setAttribute('aria-selected', String(view === currentView));
  }
  for (const element of headerDetails) element.hidden = currentView !== 'content';
  if (unitEyebrow) unitEyebrow.hidden = currentView === 'explore';
  for (const [view, element] of panels) element.hidden = view !== currentView;
  const panel = panels.get(currentView);
  if (revising && !unit[currentView === 'flashcards' ? 'flashcards' : 'questions'].length) {
    panel.replaceChildren(node('p', 'empty-state small', emptyMessage()));
  } else if (currentView === 'explore') {
    panel.replaceChildren(renderCommentedView(unit, 'explore', renderExplore(unit)).root);
    unitEyebrow?.parentElement?.querySelector('.page-citation')?.remove();
  } else {
    const view = currentView;
    function activity() {
      switch (view) {
        case 'content': return renderReading(unit, { videoSignal });
        case 'flashcards': return renderFlashcards(unit, ui, progress, saveRating);
        case 'practice': return renderPractice(unit, ui, progress, saveRating);
        default: throw new Error('Unknown study view.');
      }
    }
    const comments = renderCommentedView(unit, view, activity(), anchor => {
      const items = unit[view === 'flashcards' ? 'flashcards' : 'questions'];
      const index = items.findIndex(item => item.key === anchor.item_key && (item.origin?.key || unit.key) === anchor.unit_key);
      if (index < 0) return null;
      if (view === 'flashcards') { ui.card = index; ui.revealed = anchor.field === 'back'; } else ui.question = index;
      return activity();
    });
    panel.replaceChildren(comments.root);
    // Only the reading view shares one page citation; cards and questions cite their own.
    unitEyebrow?.parentElement?.querySelector('.page-citation')?.remove();
    if (view === 'content' && unitEyebrow) shareCitations(comments.root, unitEyebrow);
  }
  const target = revising && !selectedTopics.size ? null : stepTarget(unit);
  const replacement = target ? nextStep(target) : node('div');
  step.replaceWith(replacement); step = replacement;
  syncMode();
}
// Where else this topic is worked on, derived from links authors already made: the lecture's
// notes, exercises that build on the topic and exam patterns whose cheatsheet entries cite it.
function relatedWork(unit) {
  const groups = [];
  const notes = (unit.lectures || []).map(key => data.lectures?.lectures.find(item => item.key === key)).filter(Boolean);
  if (notes.length) groups.push(['Lectures', notes.map(lecture => [lecture.title, `#lectures/${encodeURIComponent(lecture.key)}`])]);
  const work = (data.exercises?.sets || []).flatMap(group => group.exercises.filter(exercise => exercise.prerequisites.some(item => item.unit === unit.key))
    .map(exercise => [`${exercise.label} · ${exercise.title}`, `#exercises/${group.key}/${exercise.key}`]));
  if (work.length) groups.push(['Exercises', work]);
  const tested = new Set((data.exam?.concepts || []).filter(concept => (concept.units || []).includes(unit.key)).map(concept => concept.key));
  const patterns = (data.exam?.patterns || []).filter(pattern => pattern.concepts.some(key => tested.has(key)));
  if (patterns.length) groups.push(['Exam', patterns.map(pattern => [pattern.title, `#exam/patterns/${pattern.key}`])]);
  if (!groups.length) return null;
  const line = node('p', 'small related-work');
  groups.forEach(([name, links], index) => {
    if (index) line.append(' · ');
    line.append(node('span', 'related-label', `${name}: `));
    links.forEach(([title, href], position) => { if (position) line.append(', '); const link = studyText('a', '', title); setRoute(link, href); line.append(link); });
  });
  return line;
}
function confirmReset(trigger) {
  const isExercise = workspace === 'exercises', isExam = workspace === 'exam';
  confirmAction({
    title: 'Reset progress?', action: 'Reset', trigger,
    message: isExam ? 'This clears review marks, guided past-paper progress and practice exam attempts. Other workspaces and comments stay.'
      : isExercise ? 'This clears exercise responses, hints and automatic completions. Manual marks, lesson progress and comments stay.' : 'This clears practice answers and card ratings for this course. Comments and topic choices stay.',
    onConfirm() {
      if (isExam) {
        try {
          for (const key of Object.keys(localStorage)) if (key.startsWith(examPrefix)) localStorage.removeItem(key);
        } catch { memoryOnly = true; }
        delete positions.exam; store(positionKey, positions); location.reload(); return;
      }
      if (isExercise) {
        return exercises.reset(() => {
          try {
            for (const key of Object.keys(localStorage)) if (key.startsWith(exercisePrefix)) localStorage.removeItem(key);
          } catch { memoryOnly = true; }
          clearExerciseCompletions();
          delete positions.exercises; store(positionKey, positions);
          render(); document.querySelector('.home-reset')?.focus();
        });
      } else {
        progress.cards = {}; progress.questions = {}; states.clear(); answers.clear();
        try {
          for (const key of Object.keys(localStorage)) if (key.startsWith(ratingPrefix)) localStorage.removeItem(key);
          store(storageKey, { reset: Date.now() });
        } catch { memoryOnly = true; }
      }
      render(); document.querySelector('.home-reset')?.focus();
    },
  });
}
function resetButton() {
  const control = button('Reset progress', () => confirmReset(control), 'quiet home-reset');
  return append(node('div', 'home-footer'), control);
}
function resumeTarget() {
  const last = readStored(lastKey, '');
  if (typeof last === 'string' && /^revision(?:\?view=(?:practice|flashcards)(?:&mode=review)?)?$/.test(last))
    return { href: last === 'revision' ? '#revision?view=flashcards' : `#${last}`, action: 'Continue', label: 'Revision' };
  const [key, view] = typeof last === 'string' ? last.split('/') : [];
  const unit = unitByKey.get(key);
  return unit ? { href: `#${unit.key}/${views.includes(view) ? view : 'content'}`, action: 'Continue', label: unit.title }
    : { href: `#${data.units[0].key}/content`, action: 'Start', label: data.units[0].title };
}
function studyPreparation() {
  const root = node('section', 'study-preparation');
  root.setAttribute('aria-label', 'Lesson preparation');
  const pending = data.studyPreparation?.pending || [];
  if (pending.length) root.append(preparationDisclosure({ title: 'Not prepared yet · course-wide backlog', noun: 'source',
    entries: pending.map(entry => ({ title: entry.title, labels: entry.outcomes.map(outcome =>
      `${outcome.text} · ${outcome.locator}`) })),
  }));
  return root;
}
function renderHome() {
  const header = node('div', 'unit-header');
  unitHeading = node('h1', '', data.course.title);
  header.append(node('p', 'eyebrow', data.course.semester), unitHeading, studyText('p', 'unit-summary', data.introduction));
  const resume = resumeTarget(), actions = node('div', 'cluster home-actions');
  // The play icon says resume or start; screen readers still hear the action word.
  const go = node('a', 'button primary resume');
  go.append(iconGlyph('play'), node('span', 'visually-hidden', `${resume.action}: `), studyText('span', '', resume.label)); setRoute(go, resume.href); actions.append(go);
  const pool = selectedUnits(), due = reviewCount(pool);
  if (due) {
    const review = node('a', 'button', `Review ${plural(due, 'item')}`);
    setRoute(review, `#revision?view=${reviewItems(pool, 'flashcards') ? 'flashcards' : 'practice'}&mode=review`); actions.append(review);
  }
  header.append(actions);
  const topics = node('section', 'home-topics'); topics.setAttribute('aria-labelledby', 'home-topics-title');
  const title = node('h2', '', 'Topics'); title.id = 'home-topics-title'; topics.append(title);
  let list, group;
  for (const unit of data.units) {
    const path = (unit.path || []).join(' · ');
    if (!list || path !== group) {
      group = path;
      if (path) topics.append(node('h3', 'topic-group', path));
      list = node('ul', 'topic-list'); topics.append(list);
    }
    const result = unitProgress(unit), status = [];
    if (result.answered) status.push(`Practice ${practiceLabel(result)}`);
    if (result.rated) status.push(`Cards ${result.known} of ${result.cards} known`);
    const metadata = [path ? `${unit.minutes} min` : `${unit.label} · ${unit.minutes} min`];
    list.append(topicRow(`#${unit.key}/content`, unit.title, metadata, status.join(' · ') || 'Not started'));
  }
  return [header, topics, studyPreparation(), resetButton()];
}
function modePicker() {
  const group = node('fieldset', 'mode-options');
  group.append(node('legend', 'visually-hidden', 'Items to study'));
  const review = node('span');
  for (const [value, label] of [['all', 'All items'], ['review', review]]) {
    const option = node('label'), input = node('input');
    input.type = 'radio'; input.name = 'revision-mode'; input.value = value; input.checked = (value === 'review') === reviewing;
    input.addEventListener('change', () => {
      reviewing = value === 'review'; history.replaceState(null, '', viewHash(currentView)); remember();
      states.delete('$revision'); if (reviewing) clearReviewAnswers(); renderPanel();
    });
    option.append(input, typeof label === 'string' ? node('span', '', label) : label); group.append(option);
  }
  syncMode = () => { review.textContent = `To review · ${reviewCount(selectedUnits())}`; };
  return group;
}
function render() {
  studyVideo?.abort(); studyVideo = null;
  disposeView(); disposeView = () => {};
  stopComments(); syncMode = () => {};
  const shell = node('div', 'shell');
  const exercisePage = workspace === 'exercises' ? renderExercises(location.hash.slice(1) || 'exercises', exercises) : null;
  const lecturePage = workspace === 'lectures' ? renderLectures(location.hash.slice(1) || 'lectures') : null;
  const examPage = workspace === 'exam' ? renderExam(location.hash.slice(1) || 'exam', readStored, store) : null;
  const audioPage = workspace === 'audio' ? renderAudio(location.hash.slice(1) || 'audio') : null;
  const notesPage = exercisePage || lecturePage || examPage || audioPage;
  disposeView = notesPage?.dispose || (() => {});
  currentScrollContainer = notesPage?.scrollContainer || null;
  exercisePageView = exercisePage || (examPage?.navigateStep ? examPage : null);
  // A workspace's own home marks the course title as the current page, as the Study home does.
  navigationState.location = notesPage ? (notesPage.current ? workspace : 'home') : home ? 'home' : revising ? 'revision' : currentIndex;
  navigationState.context = notesPage ? notesPage.title : unavailable ? 'Course' : home ? data.course.title : revising ? 'Revision' : data.units[currentIndex].title;
  navigationState.outline = audioPage ? () => audioOutline(audioPage.current) : examPage ? () => examOutline(examPage.current, examPage.currentKey) : lecturePage ? () => lectureOutline(lecturePage.current) : exercisePage ? () => exerciseOutline(exercisePage.current) : unavailable ? () => node('div') : null;
  navigationState.homeHref = workspace === 'study' ? '#home' : `#${workspace}`;
  navigationState.showRevision = workspace === 'study' && !unavailable;
  navigationState.workspace = workspace;
  navigationState.workspaces = workspaces;
  navigationState.workspaceHref = workspaceHref;
  navigationState.theme = value => {
    document.documentElement.dataset.theme = value;
    try { localStorage.setItem('study-space:theme', JSON.stringify(value)); } catch { memoryOnly = true; updateProgress(); }
  };
  const sidebar = renderSidebar(navigationState);
  main = node('main', 'main'); main.id = 'content'; main.tabIndex = -1;
  const reading = node('div', 'reading'); reading.append(persistenceNote);
  tabButtons.clear(); panels.clear(); headerDetails = []; unitEyebrow = null;
  if (notesPage) {
    unitHeading = notesPage.heading; document.title = `${notesPage.title} · ${data.course.title}`;
    reading.append(notesPage.root);
    if (((exercisePage && !exercisePage.current) || (examPage && !examPage.current)) && !notesPage.empty) reading.append(resetButton());
  } else if (unavailable) {
    unitHeading = node('h1', '', 'Lessons');
    const first = workspaces.find(item => item !== 'study');
    const link = node('a', '', { lectures: 'Open Lectures', exam: 'Open Exam', audio: 'Open Audio' }[first] || 'Open Exercises'); setRoute(link, `#${first}`);
    reading.append(unitHeading, node('p', '', 'Lessons have not been prepared for this course.'));
    if (first) reading.append(link);
    reading.append(studyPreparation());
  } else if (home) {
    document.title = data.course.title;
    reading.append(...renderHome());
    if (routeMessage) reading.prepend(node('p', 'notice', routeMessage));
  } else {
    const unit = activeUnit(); document.title = `${unit.title} · ${data.course.title}`;
    if (routeMessage) reading.append(node('p', 'notice', routeMessage));
    const heading = node('div', 'unit-header'); unitHeading = studyText('h1', '', unit.title);
    if (revising) {
      heading.append(node('p', 'eyebrow', data.course.title), unitHeading, topicPicker(selectedTopics, () => {
        states.delete('$revision');
        try { localStorage.setItem(selectionKey, JSON.stringify([...selectedTopics])); } catch { memoryOnly = true; }
        renderPanel(); updateProgress();
      }));
    } else {
      const ancestry = unit.path || [];
      // A group label such as "Lecture 4 · Informed search" often already names the unit's label.
      const named = ancestry.some(part => part.split(' · ').includes(unit.label));
      const breadcrumb = [...ancestry, ...(named ? [] : [unit.label])].join(' · ');
      const summary = studyText('p', 'unit-summary', unit.summary), objectives = node('div', 'objectives');
      objectives.append(node('p', 'small objectives-label', 'Objectives'), append(node('ul'), ...unit.objectives.map(item => studyText('li', '', item.text))));
      unitEyebrow = node('p', 'eyebrow', `${breadcrumb} · ${unit.minutes} min`);
      heading.append(unitEyebrow, unitHeading, summary, objectives);
      headerDetails = [summary, objectives];
      const related = relatedWork(unit);
      if (related) { heading.append(related); headerDetails.push(related); }
    }
    const tabs = node('div', 'tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Lesson view');
    const available = activeViews();
    tabs.classList.toggle('has-explore', available.includes('explore'));
    for (const view of available) {
      const tab = button('', () => changeView(view)); tab.id = `tab-${view}`;
      tab.setAttribute('role', 'tab'); tab.setAttribute('aria-controls', `panel-${view}`);
      // The arrow keys belong to the view's own content (turning flashcards), so the tabs are
      // plain buttons in the Tab order rather than an arrow-key tablist.
      tabButtons.set(view, tab); tabs.append(tab);
    }
    for (const view of available) {
      const element = node('div'); element.id = `panel-${view}`; element.setAttribute('role', 'tabpanel');
      element.setAttribute('aria-labelledby', `tab-${view}`); element.tabIndex = 0; panels.set(view, element);
    }
    const viewBar = node('div', 'view-bar'); viewBar.append(tabs);
    if (revising) viewBar.append(modePicker());
    step = node('div'); reading.append(heading, viewBar, ...panels.values(), step);
  }
  main.append(append(node('div', 'page-layout'), reading)); shell.append(sidebar, main);
  document.querySelector('#app').replaceChildren(shell);
  sidebar.restoreOutline();
  if (!notesPage && !unavailable && !home) renderPanel();
  // An editor workspace is its own layout: its task panel scrolls apart from the code.
  contentsOutline(reading, !(home || unavailable || (notesPage && !notesPage.current) || notesPage?.workspace));
  updateProgress();
  syncDock();
}
function route(initial = false) {
  rememberPosition();
  const raw = location.hash.slice(1);
  const oldParts = renderedHash.replace(/^#/, '').split('/'), newParts = raw.split('/');
  // Step links inside one guided exercise update in place: #exercises/set/exercise/step, #exam/paper/variant/question/step.
  const depth = { exercises: 4, exam: 5 }[workspace];
  if (!initial && depth && newParts[0] === workspace && newParts.length === depth &&
      oldParts.slice(0, depth - 1).join('/') === newParts.slice(0, depth - 1).join('/') &&
      exercisePageView?.navigateStep?.(newParts[depth - 1])) {
    renderedHash = location.hash; remember(); updateProgress(); return;
  }
  const prefix = raw.split(/[/?]/)[0];
  workspace = ['exercises', 'lectures', 'exam', 'audio'].includes(prefix) ? prefix : !raw ? workspaces[0] : 'study';
  // The Audio page explains itself when the local preview has no tracks.
  unavailable = workspace !== 'audio' && !workspaces.includes(workspace);
  const hash = stripLessonsPrefix(raw);
  revising = hash === 'revision' || hash.startsWith('revision?');
  const params = new URLSearchParams(revising ? hash.split('?')[1] || '' : '');
  const [key, view] = revising ? ['', params.get('view')] : hash.split('/');
  const index = data.units.findIndex(unit => unit.key === key);
  home = workspace === 'study' && !revising && index < 0; reviewing = revising && params.get('mode') === 'review';
  routeMessage = workspace === 'study' && home && hash && hash !== 'home' ? 'That topic is no longer here.' : '';
  currentIndex = Math.max(index, 0);
  currentView = home ? 'content' : activeViews().includes(view) ? view : activeViews()[0];
  if (!home && workspace === 'study' && !revising && view === 'explore' && currentView !== 'explore') {
    routeMessage = 'Explore is no longer available for this topic.';
    history.replaceState(null, '', viewHash('content'));
  }
  if (reviewing) { states.delete('$revision'); clearReviewAnswers(); }
  if (narrow.matches) navigationState.collapsed = true;
  remember(); render();
  renderedHash = location.hash;
  const previous = positions[workspace];
  const restore = previous && normalizeHash(previous.hash) === normalizeHash(renderedHash) && Number.isFinite(previous.scroll);
  if (restore) {
    requestAnimationFrame(() => setActiveScrollTop(previous.scroll));
  } else if (!initial) readingStart();
  if (!initial) focusHeading(unitHeading);
  if (workspace === 'lectures' && raw.split('/')[2] && !restore) {
    const target = main.querySelector('[data-lecture-active-section]');
    if (target) { focusHeading(target.querySelector(SECTION_HEADING) || target); scrollReadingTo(target); }
  }
  if (workspace === 'exercises' && raw.split('/')[3] && !restore) {
    focusHeading(unitHeading); scrollReadingTo(main.querySelector('.step-navigation') || unitHeading);
  }
  if (workspace === 'exam' && newParts[1] === 'patterns' && newParts[3] && !restore) {
    const target = main.querySelector(`[data-pattern-target="${CSS.escape(newParts[3])}"]`);
    if (target) { focusHeading(target.querySelector('h2')); scrollReadingTo(target); }
  }
  // #unit/content/block opens the lesson at one keyed passage, as definitions and references link it.
  const passage = workspace === 'study' && !revising && currentView === 'content' && hash.split('/')[2];
  const section = passage && main.querySelector(`[data-block="${CSS.escape(passage)}"]`);
  if (section) { scrollReadingTo(section); focusHeading(section.querySelector(SECTION_HEADING) || section); }
  if (workspace === 'study' && currentView === 'explore') {
    const target = main.querySelector('[data-explore-target]');
    if (target) { scrollReadingTo(target); focusHeading(target.querySelector(SECTION_HEADING) || target.querySelector('h2') || target); }
  }
}
installRoutes();
document.querySelector('.skip').addEventListener('click', event => { event.preventDefault(); main.focus(); });
addEventListener('hashchange', () => route());
addEventListener('storage', event => {
  if (event.storageArea !== localStorage) return;
  if (event.key === null || event.key === storageKey) {
    loadProgress(); states.clear(); answers.clear();
    if (workspace === 'study' && !home && !unavailable && ['practice', 'flashcards'].includes(currentView)) renderPanel();
  } else if (event.key?.startsWith(ratingPrefix) && event.newValue !== null) readRating(event.key);
  else return;
  if (workspace === 'study' && home) render();
  else updateProgress();
});
// An Ask agent edit replaced the course data: redraw this view where the reader is.
addEventListener('course-data', () => { unitByKey = new Map(data.units.map(unit => [unit.key, unit])); route(true); });
addEventListener('keydown', event => {
  audioShortcut(event);
  if (workspace === 'study' && currentView === 'flashcards') flashcardShortcut(event);
});
addEventListener('pagehide', rememberPosition);
route(true);
// Published audio adds a workspace and the mini player once the local preview lists it.
loadAudio().then(() => {
  if (!hasAudio()) return;
  if (!workspaces.includes('audio')) workspaces.push('audio');
  mountAudioDock();
  if (workspace === 'audio' || unavailable) { route(true); return; }
  for (const footer of document.querySelectorAll('.sidebar-footer')) {
    if (footer.firstElementChild) footer.firstElementChild.replaceWith(workspacePicker(navigationState));
  }
  syncDock();
});
