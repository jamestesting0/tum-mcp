import data from '../../data.mjs';
import { annotate } from '../comments/anchors.mjs';
import { askAvailable, askTarget, node, studyText, button, sourcesNote, append, shuffled } from '../shell/dom.mjs';
import { iconButton, iconGlyph } from '../shell/navigation.mjs';
import { renderBlockBody } from '../reading/reading.mjs';
import { itemKey } from './revision.mjs';
import { optionExplanations } from '../exercises/exercise-response.mjs';
import { numeric } from '../exercises/graph-response.mjs';

// A numeric question accepts exactly its answer, typed as a plain number; the prompt states
// any rounding, and the unit is shown beside the field rather than typed. The minus sign
// copied from rendered math (U+2212) is the same minus. A decimal comma stays unread, since
// "1,000" could mean either 1 or 1000.
const plain = typed => (typed ?? '').replaceAll('\u2212', '-');
export const valueTyped = typed => numeric(plain(typed));
// The typed digits must be the answer's authored digits, kept as text: comparing doubles
// would take 1e-325 for 0 and 9007199254740993 for 9007199254740992. Both are read as a
// signed digit string and power of ten without leading or trailing zeros.
function decimal(text) {
  const parts = /^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(text.trim());
  if (!parts || !(parts[2] + (parts[3] || ''))) return null;
  const whole = (parts[2] + (parts[3] || '')).replace(/^0+/, ''), digits = whole.replace(/0+$/, '');
  if (!digits) return '0';
  // BigInt keeps every exponent exact; a Number would merge exponents past 2^53.
  const power = BigInt(parts[4] || 0) - BigInt((parts[3] || '').length) + BigInt(whole.length - digits.length);
  return `${parts[1] === '-' ? '-' : ''}${digits}e${power}`;
}
export const valueRight = (check, typed) => valueTyped(typed) && decimal(plain(typed)) === decimal(String(check.answer));
export const valueText = check => `${check.answer}${check.unit ? ` ${check.unit}` : ''}`;

export function markOption(row, correct, chosen) {
  row.dataset.state = correct ? 'correct' : chosen ? 'incorrect' : 'other';
  if (!correct && !chosen) return;
  const radio = row.querySelector('input');
  const label = chosen ? 'Your answer' : 'Correct answer';
  const description = correct ? 'Correct' : 'Incorrect';
  const tag = node('span', 'option-state');
  tag.append(iconGlyph(correct ? 'check' : 'close'), node('span', 'visually-hidden',
    !radio && chosen ? `${label} · ${description}` : label));
  row.append(tag);
  if (radio?.ariaLabel) radio.ariaLabel += ' ' + label;
  if (radio && chosen) radio.setAttribute('aria-description', description);
}

export function reviewQuestion(context) {
  const { unit, question, answer, trigger, position } = context;
  const dialog = node('dialog', 'question-review');
  const header = node('div', 'question-review-header');
  const owner = question.origin?.title || unit.title;
  header.append(node('p', 'small', `${position} · ${owner}`), iconButton('Close review', 'close', () => dialog.close()));
  if (askAvailable) header.insertBefore(iconButton('Ask agent', 'sparkle', () => askTarget(null, 'open')), header.lastChild);
  const body = annotate(node('div', 'question-review-body'), unit, question, 'practice', 'prompt');
  const heading = studyText('h2', '', question.prompt); heading.id = 'question-review-title';
  dialog.setAttribute('aria-labelledby', heading.id);
  body.append(heading);
  if (question.blocks?.length) body.append(append(node('div', 'question-context'), ...question.blocks.map(block => renderBlockBody(block))));
  const order = shuffled(question.options, itemKey(unit, question));
  const choices = node('div', 'question-review-options'); choices.setAttribute('role', 'list');
  const explanation = node('div', 'question-review-explanation');
  const row = (text, state) => {
    const item = append(node('div', 'option'), append(node('span', 'option-body'), studyText('span', '', text)));
    item.setAttribute('role', 'listitem'); item.dataset.state = state; return item;
  };
  function reveal(show) {
    choices.replaceChildren(); explanation.replaceChildren();
    if (question.answer) {
      const typed = answer?.checked ? answer.selected.trim() : null, right = typed !== null && valueRight(question.answer, typed);
      if (typed !== null) choices.append(row(`Your answer: ${typed}`, right ? 'correct' : 'incorrect'));
      if (show && !right) choices.append(row(`Correct answer: ${valueText(question.answer)}`, 'correct'));
      if (show) {
        if (typed !== null && !right) explanation.append(studyText('p', '', question.answer.feedback));
        explanation.append(studyText('p', '', question.explanation), sourcesNote(question.sources, data.sources, data.course.synthetic));
      } else explanation.append(button('Show answer', () => { reveal(true); explanation.focus(); }, 'quiet'));
      return;
    }
    for (const option of order) {
      const row = node('div', 'option'); row.setAttribute('role', 'listitem');
      const correct = show && option.key === question.correct;
      const chosen = answer?.checked && option.key === answer.selected;
      row.append(studyText('span', 'option-body', option.text));
      markOption(row, correct, chosen);
      choices.append(row);
    }
    if (show) {
      const chosen = answer?.checked && question.options.find(option => option.key === answer.selected);
      if (chosen && chosen.key !== question.correct) explanation.append(studyText('p', '', chosen.feedback));
      // The other options explain themselves as they do after a check.
      explanation.append(studyText('p', '', question.explanation), optionExplanations(order, question.correct, chosen?.key),
        sourcesNote(question.sources, data.sources, data.course.synthetic));
    } else explanation.append(button('Show answer', () => { reveal(true); explanation.focus(); }, 'quiet'));
  }
  explanation.tabIndex = -1;
  reveal(context.answered);
  body.append(choices, explanation); dialog.append(header, body);
  trigger.closest('.practice-summary').append(dialog);
  function remove() { dialog.close(); }
  dialog.addEventListener('close', () => {
    askTarget(dialog, 'close');
    removeEventListener('hashchange', remove); dialog.remove();
    if (trigger.isConnected) trigger.focus({ preventScroll: true });
  }, { once: true });
  dialog.addEventListener('click', event => {
    const box = dialog.getBoundingClientRect();
    if (event.target === dialog && (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom)) dialog.close();
  });
  addEventListener('hashchange', remove, { once: true });
  dialog.showModal();
  askTarget(body, 'reference');
}
