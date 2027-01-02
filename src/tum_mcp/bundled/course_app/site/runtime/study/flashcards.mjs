import data from '../../data.mjs';
import { node, studyText, button, append, sourcesNote, announce } from '../shell/dom.mjs';
import { iconButton } from '../shell/navigation.mjs';
import { itemKey } from './revision.mjs';
import { annotate } from '../comments/anchors.mjs';

export function flashcardShortcut(event) {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  if (!(event.target instanceof Element)) return;
  const root = event.target.closest('.reference-panel')
    ? event.target.closest('[data-flashcards]') : document.querySelector('main [data-flashcards]');
  if (!root || event.target.closest('[data-comment-ui],input,textarea,select,[contenteditable],a,summary')) return;
  // The left and right arrows turn cards even while a view tab has focus.
  const control = event.target.closest('button'), arrow = event.key === 'ArrowLeft' || event.key === 'ArrowRight';
  if (control && !(arrow && control.getAttribute('role') === 'tab')) {
    if (!root.contains(control) || (event.key === ' ' && control.dataset.cardAction !== 'flip')) return;
  }
  const action = { ArrowLeft: 'previous', ArrowRight: 'next', ' ': 'flip', '1': 'again', '2': 'got' }[event.key];
  const target = action && root.querySelector(`[data-card-action="${action}"]`);
  if (!target || target.disabled || target.closest('[hidden],[inert]')) return;
  event.preventDefault(); if (!event.repeat) target.click();
}

function cardShortcuts(root) {
  const audio = document.documentElement.hasAttribute('data-audio-dock');
  for (const [action, label, key, hint] of [
    ['previous', 'Previous card', 'ArrowLeft', 'Left arrow'],
    ['next', 'Next card', 'ArrowRight', 'Right arrow'],
    ['flip', 'Flip card', 'Space', 'Space'],
  ]) {
    const control = root.querySelector(`[data-card-action="${action}"]`);
    if (action !== 'flip') control.setAttribute('aria-label', audio ? label : `${label} (${hint})`);
    if (audio) control.removeAttribute('aria-keyshortcuts');
    else control.setAttribute('aria-keyshortcuts', key);
  }
  const cue = root.querySelector('.card-cue');
  cue.replaceChildren('Show answer', audio
    ? node('span', 'card-audio-hint', ' · Space and ← → control audio')
    : node('kbd', '', 'Space'));
}
document.addEventListener('audio-dock-change', () => {
  for (const root of document.querySelectorAll('[data-flashcards]')) cardShortcuts(root);
});

export function renderFlashcards(unit, ui, progress, persist) {
  const root = node('div', 'flashcard-activity'); root.dataset.flashcards = '';
  const card = unit.flashcards[ui.card], key = itemKey(unit, card);
  const last = ui.card === unit.flashcards.length - 1;
  const meta = node('div', 'recall-meta');
  const position = node('div');
  position.append(node('p', 'small', `Card ${ui.card + 1} of ${unit.flashcards.length}`));
  if (card.origin) position.append(node('p', 'small', card.origin.title));
  meta.append(position);
  const arrows = node('div', 'item-actions');
  const prev = iconButton('Previous card', 'left', () => go(ui.card - 1));
  const next = iconButton('Next card', 'right', () => go(ui.card + 1));
  prev.disabled = ui.card === 0; next.disabled = last;
  prev.dataset.cardAction = 'previous'; next.dataset.cardAction = 'next';
  const note = sourcesNote(card.sources, data.sources, data.course.synthetic);
  arrows.append(note, prev, next); meta.append(arrows);
  const surface = button('', flip, 'flashcard'); surface.dataset.cardAction = 'flip';
  const turn = node('span', 'card-turn');
  const front = node('span', 'card-face card-front'); front.id = ui.embedded ? 'reference-card-front' : 'card-front';
  const cue = node('span', 'small card-cue'); cue.setAttribute('aria-hidden', 'true');
  front.append(node('span', 'small', 'Question'), annotate(studyText('span', 'recall-prompt', card.front), unit, card, 'flashcards', 'front'), cue);
  const back = node('span', 'card-face card-back'); back.id = ui.embedded ? 'reference-card-back' : 'card-back';
  back.append(node('span', 'small', 'Answer'), annotate(studyText('span', 'recall-prompt', card.back), unit, card, 'flashcards', 'back'));
  turn.append(front, back); surface.append(turn);
  const status = node('p', 'card-status small'); status.setAttribute('aria-live', 'polite');
  const again = button('Again', () => rate(false)); again.dataset.cardAction = 'again';
  const got = button('Got it', () => rate(true)); got.dataset.cardAction = 'got';
  for (const [control, keyLabel] of [[again, '1'], [got, '2']]) {
    control.setAttribute('aria-label', control.textContent);
    control.append(node('kbd', '', keyLabel)); control.setAttribute('aria-keyshortcuts', keyLabel);
  }
  const ratings = append(node('div', 'cluster card-ratings'), again, got);
  const restart = button('Start over', () => go(0), 'quiet'); restart.hidden = true;
  const end = append(node('div', 'cluster card-end'), status, restart); end.hidden = true;
  function update() {
    surface.dataset.revealed = String(ui.revealed);
    surface.setAttribute('aria-pressed', String(ui.revealed));
    surface.setAttribute('aria-labelledby', ui.revealed ? back.id : front.id);
    front.setAttribute('aria-hidden', String(ui.revealed)); back.setAttribute('aria-hidden', String(!ui.revealed));
    front.inert = ui.revealed; back.inert = !ui.revealed;
    ratings.inert = !ui.revealed; note.hidden = !ui.revealed;
    again.setAttribute('aria-pressed', String(progress.cards[key] === false));
    got.setAttribute('aria-pressed', String(progress.cards[key] === true));
  }
  function flip(event) {
    const selection = getSelection();
    if (event.detail > 0 && selection && !selection.isCollapsed && root.contains(selection.anchorNode) && root.contains(selection.focusNode)) return;
    ui.revealed = !ui.revealed; update(); root.dispatchEvent(new CustomEvent('study-activity-change', { bubbles: true }));
  }
  function rate(remembered) {
    if (!ui.revealed) return;
    persist('cards', key, remembered);
    if (!last) { announce(`${remembered ? 'Got it' : 'Marked Again'}. Card ${ui.card + 2} of ${unit.flashcards.length}.`); go(ui.card + 1); return; }
    update();
    const values = unit.flashcards.map(item => progress.cards[itemKey(unit, item)]);
    const unrated = values.filter(value => typeof value !== 'boolean').length;
    status.textContent = `End of deck: ${values.filter(value => value === true).length} known, ${values.filter(value => value === false).length} marked Again${unrated ? `, ${unrated} not rated` : ''}.`;
    restart.hidden = false; end.hidden = false;
  }
  function go(index) {
    if (index < 0 || index >= unit.flashcards.length) return;
    ui.card = index; ui.revealed = false;
    const replacement = renderFlashcards(unit, ui, progress, persist);
    const action = document.activeElement?.closest?.('[data-card-action="previous"],[data-card-action="next"]')?.dataset.cardAction;
    root.replaceWith(replacement); replacement.dispatchEvent(new CustomEvent('study-activity-change', { bubbles: true }));
    // Focus stays on a focused arrow button; otherwise it rests on the deck, which draws no
    // ring, so turning a card never paints it as selected. Space and the arrows still work.
    const same = action && replacement.querySelector(`[data-card-action="${action}"]`);
    if (same && !same.disabled) same.focus({ preventScroll: true });
    else { replacement.tabIndex = -1; replacement.focus({ preventScroll: true }); }
  }
  update(); root.append(meta, surface, ratings, end); cardShortcuts(root);
  return root;
}
