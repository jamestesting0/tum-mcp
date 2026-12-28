import data from '../../data.mjs';
import { node, studyText, button, append, sourcesNote, focusHeading, shuffled, announce, answerRadio } from '../shell/dom.mjs';
import { openReference } from '../shell/reference-panel.mjs';
import { renderBlockBody } from '../reading/reading.mjs';
import { arrowPaging, iconButton, iconGlyph } from '../shell/navigation.mjs';
import { itemKey } from './revision.mjs';
import { annotate } from '../comments/anchors.mjs';
import { reviewQuestion, valueRight, valueText, valueTyped } from './question-review.mjs';
import { optionExplanations } from '../exercises/exercise-response.mjs';

// Legacy units have no reading guide. Match whole method names in the
// question, never in the answer options. A key such as ids-overhead also
// identifies "Iterative deepening search" when the stem uses its short name.
function practicePassages(lesson, question) {
  if (question.recall?.length) {
    return question.recall.map(ref => {
      const unit = ref.unit ? data.units.find(item => item.key === ref.unit) : lesson;
      const block = unit?.blocks.find(item => item.key === ref.block);
      return { unit, block, label: ref.label, cue: ref.cue };
    }).filter(item => item.block);
  }
  const words = text => text.toLowerCase().replace(/(\p{L})\*/gu, '$1star')
    .replace(/(\p{L})-(\d)/gu, '$1$2').match(/[\p{L}\p{N}]+/gu) || [];
  const prompt = ' ' + words(question.prompt).join(' ') + ' ';
  const keys = words(question.key);
  const topic = words(lesson.title || '');
  const headings = lesson.blocks.filter(block => block.title && block.kind !== 'definition');
  const matches = new Set();
  // Prefer a complete method name or acronym. Don't infer from the broad
  // learning objective, which can include several unrelated methods.
  const names = headings.map(block => words(block.title));
  for (const [index, terms] of names.entries()) {
    const acronym = terms.map(word => word[0]).join('');
    if ((terms.length > 1 && prompt.includes(' ' + terms.join(' ') + ' ')) ||
        (acronym.length >= 2 && keys.includes(acronym) &&
          (acronym.length >= 3 || keys.includes('vs') || prompt.includes(' ' + acronym + ' ')))) matches.add(headings[index]);
  }
  // For a short method name, look for a top-level heading introducing it.
  // Keep the whole section, including its traces, under one destination.
  for (const key of keys) {
    if (key.length < 3 || (!keys.includes('vs') && !prompt.includes(' ' + key + ' '))) continue;
    if (topic.includes(key) || topic.includes(key + 's')) continue;
    const candidates = headings.filter((block, i) => (block.level || 1) === 1 && names[i].includes(key));
    if (!candidates.length || candidates.length > 3) continue;
    const first = candidates[0];
    const title = words(first.title);
    if ((title[0] === key && key.length >= 5) || (candidates.length === 1 && /\d/.test(key))) matches.add(first);
  }
  if (!matches.size) {
    let heading;
    for (const block of lesson.blocks) {
      if (block.title && block.kind !== 'definition') heading = block;
      if (heading && block.term && words(block.term).length > 1 &&
          prompt.includes(' ' + words(block.term).join(' ') + ' ')) matches.add(heading);
    }
  }
  const targets = matches.size ? headings.filter(item => matches.has(item)) : headings;
  return targets.map(block => ({ unit: lesson, block, label: block.title, suggested: !!matches.size }));
}

export function renderPractice(unit, ui, progress, persist) {
  const root = node('div');
  const question = unit.questions[ui.question];
  const key = itemKey(unit, question);
  const last = ui.question === unit.questions.length - 1;
  const state = ui.answers.get(key) || { selected: null, checked: false };
  ui.answers.set(key, state);
  const count = node('p', 'small', `Question ${ui.question + 1} of ${unit.questions.length} · ${question.level === 'recall' ? 'Recall' : question.level === 'apply' ? 'Application' : 'Reasoning'}`);
  const form = node('form', 'practice-question');
  const group = node('fieldset');
  group.append(annotate(studyText('legend', '', question.prompt), unit, question, 'practice', 'prompt'));
  // The picture the question is about sits with it, so pooled Revision needs nothing from the lesson.
  if (question.blocks?.length) group.append(append(node('div', 'question-context'), ...question.blocks.map(block => renderBlockBody(block))));
  const labels = new Map(), order = shuffled(question.options, key), value = question.answer;
  // A numeric question takes the student's own number; `selected` then holds the typed text.
  const answerable = () => value ? Boolean(state.selected?.trim()) : state.selected !== null;
  const right = () => value ? valueRight(value, state.selected) : state.selected === question.correct;
  // Check stays available for any typed text, so text it cannot read is explained, not ignored.
  const unread = node('p', 'small', 'Enter a number such as -1 or 2.5, with a point for decimals.');
  unread.id = `unread-${key}`; unread.hidden = true;
  let input;
  const readable = ok => {
    unread.hidden = ok;
    if (ok) { input.removeAttribute('aria-invalid'); input.removeAttribute('aria-describedby'); }
    else { input.setAttribute('aria-invalid', 'true'); input.setAttribute('aria-describedby', unread.id); announce(unread.textContent); }
  };
  if (value) {
    const label = node('label'); input = node('input');
    // The plain keyboard: a phone's decimal pad may lack the minus key or type only a comma.
    input.type = 'text'; input.autocomplete = 'off'; input.maxLength = 200;
    input.value = state.selected ?? ''; input.disabled = state.checked;
    input.addEventListener('input', () => {
      state.selected = input.value; check.disabled = !answerable();
      if (!unread.hidden && (valueTyped(input.value) || !answerable())) readable(true);
    });
    label.append(node('span', '', 'Your answer'), ...(value.unit ? [studyText('span', 'small', ` (${value.unit})`)] : []), input);
    // The exercise answer field's look, so typed answers match across the app.
    group.append(append(node('div', 'exercise-response'), label, unread));
  }
  for (const option of order) {
    const label = node('label', 'option');
    const radio = answerRadio('answer', option);
    radio.checked = state.selected === option.key; radio.disabled = state.checked;
    radio.addEventListener('change', () => { state.selected = option.key; check.disabled = false; });
    const body = node('span', 'option-body');
    body.append(annotate(studyText('span', '', option.text), unit, question, 'practice', `option:${option.key}`));
    label.append(radio, body);
    label.addEventListener('click', event => {
      const selection = getSelection();
      if (event.target !== radio && selection && !selection.isCollapsed && label.contains(selection.anchorNode) && label.contains(selection.focusNode)) event.preventDefault();
    });
    labels.set(option.key, label); group.append(label);
  }
  const check = node('button', 'primary', 'Check');
  check.type = 'submit'; check.disabled = !answerable();
  const actions = append(node('div', 'card-actions'), check); actions.hidden = state.checked;
  const hint = studyText('p', 'question-hint', question.hint || ''); hint.hidden = !question.hint || !state.hint;
  if (question.hint && !state.hint) {
    const reveal = button('Hint', () => {
      state.hint = true; hint.hidden = false; reveal.remove(); announce(hint.textContent);
    }, 'secondary');
    reveal.type = 'button'; actions.append(reveal);
  }
  const lesson = question.origin ? data.units.find(item => item.key === question.origin.key) : unit;
  let recall;
  if (lesson?.blocks?.length) {
    recall = button('Recall', () => {
      const passages = practicePassages(lesson, question);
      openReference(lesson, null, recall, passages);
    }, 'secondary practice-recall');
    recall.setAttribute('aria-haspopup', 'dialog');
    actions.append(recall);
  }
  form.append(group, hint, actions);
  const feedback = node('div'); feedback.setAttribute('aria-live', 'polite');
  const sources = sourcesNote(question.sources, data.sources, data.course.synthetic); sources.hidden = !state.checked;
  const ending = node('div');
  function mark() {
    form.dataset.checked = 'true';
    for (const [optionKey, label] of labels) {
      const correct = optionKey === question.correct, chosen = optionKey === state.selected;
      label.dataset.state = correct ? 'correct' : chosen ? 'incorrect' : 'other';
      if (!correct && !chosen) continue;
      const tag = node('span', 'option-state');
      tag.append(iconGlyph(correct ? 'check' : 'close'), chosen ? 'Your answer' : 'Correct answer');
      label.querySelector('.option-body').append(tag);
      const radio = label.querySelector('input');
      if (radio.ariaLabel) radio.ariaLabel += ' ' + tag.textContent;
    }
  }
  function summary() {
    const results = unit.questions.map((item, index) => ({ index, item, value: progress.questions[itemKey(unit, item)] }));
    const correct = results.filter(result => result.value === true).length;
    const missing = results.filter(result => typeof result.value !== 'boolean').length;
    const box = node('div', 'practice-summary');
    box.append(node('h3', '', 'End of set'), node('p', '', `${correct} of ${results.length} correct${missing ? ` · ${missing} not answered` : ''}`));
    const open = results.filter(result => result.value !== true);
    if (open.length) {
      const list = node('ul', 'summary-list');
      for (const result of open) {
        const item = node('li');
        const jump = button('', () => reviewQuestion({
          unit, question: result.item, answer: ui.answers.get(itemKey(unit, result.item)),
          answered: typeof result.value === 'boolean', trigger: jump,
          position: `${result.index + 1} of ${results.length}`,
        }), 'summary-item');
        const copy = node('span', 'summary-copy');
        copy.append(studyText('span', 'summary-prompt', `${result.index + 1}. ${result.item.prompt}`), node('span', 'small', result.value === false ? 'Missed' : 'Not answered'));
        const action = node('span', 'summary-action'); action.append('Review', iconGlyph('right'));
        jump.append(copy, action);
        item.append(jump); list.append(item);
      }
      box.append(list);
    }
    return box;
  }
  function showFeedback() {
    mark();
    const correct = right();
    const panel = node('section', `feedback${correct ? '' : ' incorrect'}`);
    const title = node('h3', '', correct ? 'Correct' : 'Not quite'); title.tabIndex = -1;
    panel.append(title);
    if (value) {
      // Nothing else on screen shows the value, so it is stated for everyone.
      if (!correct) panel.append(studyText('p', '', value.feedback), studyText('p', '', `Correct answer: ${valueText(value)}`));
    } else {
      const chosen = question.options.find(option => option.key === state.selected);
      const correctChoice = question.options.find(option => option.key === question.correct);
      panel.append(annotate(studyText('p', '', chosen.feedback), unit, question, 'practice', `feedback:${chosen.key}`));
      // The marked option already shows the answer; screen readers also hear it with the feedback.
      if (!correct) {
        const answer = node('p', 'visually-hidden', 'Correct answer: '); answer.append(annotate(studyText('span', '', correctChoice.text), unit, question, 'practice', 'correct')); panel.append(answer);
      }
    }
    panel.append(annotate(studyText('p', '', question.explanation), unit, question, 'practice', 'explanation'));
    if (!value) panel.append(optionExplanations(order, question.correct, state.selected, (element, field) => annotate(element, unit, question, 'practice', field)));
    const next = node('div', 'cluster feedback-actions');
    // A retry after seeing the answer is practice, not new evidence: the first result stays
    // saved, so a miss remains in To review until a later fresh attempt gets it right.
    next.append(button('Try again', () => {
      state.selected = null; state.checked = false; state.retry = true;
      replaceQuestion();
    }, 'secondary'));
    if (!correct && recall) next.append(recall);
    if (!last) next.append(button('Next question', () => go(ui.question + 1), 'primary'));
    panel.append(next);
    feedback.replaceChildren(panel);
    sources.hidden = false;
    ending.replaceChildren(...(last ? [summary()] : []));
    return title;
  }
  form.addEventListener('submit', event => {
    event.preventDefault(); if (!answerable() || state.checked) return;
    if (value && !valueTyped(state.selected)) { readable(false); input.focus(); return; }
    state.checked = true;
    if (!state.retry) persist('questions', key, right());
    group.querySelectorAll('input').forEach(input => { input.disabled = true; });
    actions.hidden = true; showFeedback().focus();
    root.dispatchEvent(new CustomEvent('study-activity-change', { bubbles: true }));
  });
  if (state.checked) showFeedback();
  const meta = node('div', 'recall-meta practice-meta');
  const position = node('div'); position.append(count);
  if (question.origin) position.append(node('p', 'small', question.origin.title));
  const navigation = node('div', 'item-actions practice-navigation');
  navigation.setAttribute('role', 'group'); navigation.setAttribute('aria-label', 'Question navigation');
  const prev = iconButton('Previous question', 'left', () => go(ui.question - 1)); prev.disabled = ui.question === 0;
  const next = iconButton('Next question', 'right', () => go(ui.question + 1)); next.disabled = last;
  function go(index) {
    if (index < 0 || index >= unit.questions.length) return;
    ui.question = index; replaceQuestion();
  }
  function replaceQuestion() {
    const replacement = renderPractice(unit, ui, progress, persist); root.replaceWith(replacement);
    replacement.dispatchEvent(new CustomEvent('study-activity-change', { bubbles: true }));
    const legend = replacement.querySelector('legend'); focusHeading(legend); legend.scrollIntoView({ block: 'nearest' });
  }
  navigation.append(prev, next); meta.append(position, append(node('div', 'item-actions'), sources, navigation));
  root.append(meta, form, feedback, ending);
  arrowPaging(root, prev, next, { active: true });
  return root;
}
