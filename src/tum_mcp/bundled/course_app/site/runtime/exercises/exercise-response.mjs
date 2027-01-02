import { node, svgNode, studyText, button, append, shuffled, answerMark, answerRadio } from '../shell/dom.mjs';
import { graphResponse, plotResponse } from './graph-response.mjs';
import { renderCode, codeEditor, languageName } from '../reading/code.mjs';
import { openInWorkspace, solvedCode } from '../shell/files.mjs';
import { renderBlockBody, diagram } from '../reading/reading.mjs';
import { iconButton } from '../shell/navigation.mjs';

// Existing callers keep importing the answer mark from here.
export { answerMark };

// A code model answer stays code: highlighted, literal and labelled with its language.
function modelAnswer(check) {
  // A text answer keeps the shape the task asks for: a table per case, a list, a formula.
  if (check.format !== 'code') return append(node('div', 'model-answer'), ...check.model_answer.map(block => renderBlockBody(block)));
  const region = node('div', 'code-region model-code'); region.tabIndex = 0;
  region.setAttribute('role', 'region'); region.setAttribute('aria-label', 'Model answer');
  region.append(node('span', 'small code-language', languageName(check.language, check.file || '') || 'Code'), renderCode(check.model_answer, check.language || (check.file || '').split('.').pop()));
  return region;
}

// What a learner compares their own work with, for every check except a choice.
export function expectedAnswer(check, files = new Map()) {
  const box = node('div', 'expected-answer');
  const value = text => studyText('p', 'expected-value', text);
  const number = item => `${item.answer}${item.unit ? ` ${item.unit}` : ''}`;
  switch (check.kind) {
    case 'self_check':
      // A step that writes into a project file shows the solved lines it produces.
      box.append(check.solution_code?.length ? solvedCode(check.solution_code, files) : modelAnswer(check), append(node('ul'), ...check.rubric.map(text => studyText('li', '', text))));
      break;
    case 'text': box.append(check.format === 'code' ? modelAnswer({ format: 'code', language: check.language, model_answer: check.answer }) : value(check.answer)); break;
    case 'numeric': box.append(value(number(check))); break;
    case 'table': {
      const table = node('table'), header = node('tr');
      for (const title of ['', ...check.columns]) { const th = studyText('th', '', title); th.scope = 'col'; header.append(th); }
      const body = node('tbody');
      for (const row of check.rows) body.append(append(node('tr'), studyText('th', '', row.label),
        ...row.cells.map(cell => studyText('td', '', cell.kind === 'given' ? cell.text : cell.kind === 'numeric' ? number(cell) : cell.answer))));
      table.append(append(node('thead'), header), body);
      const region = append(node('div', 'table-region'), table); region.tabIndex = 0; region.setAttribute('role', 'region'); region.setAttribute('aria-label', 'Expected answer');
      box.append(region);
      break;
    }
    case 'graph': {
      // The answer drawn on the graph itself, with the same answer in words as its caption.
      const label = new Map(check.graph.nodes.map(item => [item.key, item.label]));
      const name = key => key.split('--').map(part => label.get(part) || part).join('\u2013');
      const answer = check.answers[0], words = `${{ nodes: 'Nodes', edges: 'Edges', path: 'Path' }[check.mode]}: ${answer.map(name).join(check.mode === 'path' ? ' \u2192 ' : ', ')}`;
      const pairs = check.mode === 'path' ? answer.slice(1).map((key, i) => [answer[i], key]) : check.mode === 'edges' ? answer.map(key => key.split('--')) : [];
      const nodes = check.mode === 'edges' ? [...new Set(pairs.flat())] : answer;
      box.append(diagram({ ...check.graph, state_labels: 'caption', frames: [{ caption: words, active: nodes, frontier: [], visited: [], state: [], edges: pairs.map(([start, end]) => ({ start, end })) }] }));
      break;
    }
    case 'plot': {
      const table = node('table');
      table.append(append(node('thead'), append(node('tr'), studyText('th', '', check.plot.x_label), studyText('th', '', check.plot.y_label))));
      table.append(append(node('tbody'), ...check.x_values.map((x, i) => append(node('tr'), node('td', '', String(x)), node('td', '', String(check.answer[i]))))));
      box.append(append(node('div', 'table-region'), table));
      break;
    }
  }
  return box;
}

// After a choice is checked, in Practice, a Guide or an Exam pattern: why each other option
// is right or wrong, collapsed inside the verdict. The verdict already gives the chosen
// option's feedback, so the list leaves it out. `mark` anchors comments where the caller has them.

export function optionExplanations(options, correct, chosen, mark = element => element) {
  const box = node('details', 'disclosure plain option-explanations');
  box.append(node('summary', '', 'Explain'));
  const list = node('ul', 'option-explanation-list');
  for (const option of options.filter(item => item.key !== chosen)) {
    const right = option.key === correct, item = node('li', right ? 'right' : 'wrong');
    item.append(answerMark(right), append(node('div', 'option-explanation-body'),
      mark(studyText('p', 'option-explanation-title', option.text), `option:${option.key}`),
      mark(studyText('p', '', option.feedback), `feedback:${option.key}`)));
    list.append(item);
  }
  box.append(list);
  return box;
}

// Only a choice is answered on screen. Code opens its skeleton in an editor and diagrams
// and plots stay interactive; every other answer is worked on paper, then compared.
// `shown` lists the files whose lines the step already shows; those open from the excerpt.
export function renderResponse(check, draft, edit, identity, shown = [], printed = false) {
  const root = node('div', 'exercise-response');
  // A second copy can be open in Recall. Keep the same shuffle seed but separate controls.
  const instance = document.getElementsByName(identity).length || document.getElementById(`code-${identity}`)
    ? `reference-${identity}` : identity;
  const result = { root, validate: () => ({ valid: true, correct: false, repairs: [] }), showResult: () => {} };
  if (!check) return result;
  if (check.kind === 'choice') {
    let value = draft;
    const choices = node('fieldset', 'exercise-choices'); choices.append(node('legend', 'visually-hidden', 'Your answer'));
    for (const option of printed ? check.options : shuffled(check.options, identity)) {
      const label = node('label', 'option'), input = answerRadio(instance, option);
      input.checked = value === option.key;
      input.addEventListener('change', () => { value = option.key; edit(option.key); }); label.append(input, studyText('span', 'option-body', option.text)); choices.append(label);
    }
    root.append(choices);
    result.validate = () => ({ valid: check.options.some(option => option.key === value), correct: value === check.correct, chosen: value,
      repairs: [check.options.find(option => option.key === value)?.feedback || 'Choose an answer.'] });
    return result;
  }
  if (check.kind === 'graph') return graphResponse(check, draft, edit);
  if (check.kind === 'plot') return plotResponse(check, draft, edit);
  if (check.kind === 'self_check' && check.format === 'code' && check.file) {
    // The code is written where it lives: in the project file, as in the real exercise.
    if (!shown.includes(check.file)) root.append(button(`Open ${check.file.split('/').pop()}`, () => openInWorkspace(check.file), 'secondary project-target'));
    return result;
  }
  if (check.kind === 'self_check' && check.format === 'code') {
    // A linked label, not a wrapping one, so the editor's highlighted copy stays out of its name.
    const input = node('textarea'), label = node('label', '', `Your code${check.language ? ` (${languageName(check.language)})` : ''}`);
    input.id = `code-${instance}`; label.htmlFor = input.id;
    // Reset sits beside the label, like Undo and Clear beside a graph answer.
    const head = append(node('div', 'response-head'), label);
    if (check.starter_code) head.append(iconButton('Reset to starter code', 'reset', () => { input.value = check.starter_code; input.dispatchEvent(new Event('input')); input.focus(); }));
    const wrapper = append(node('div', 'stack'), head);
    input.value = draft || check.starter_code || ''; input.maxLength = 20000;
    input.addEventListener('input', () => edit(input.value));
    wrapper.append(codeEditor(input, check.language));
    root.append(wrapper, node('p', 'small code-editor-hint', 'Code is not run. Tab indents; Esc, then Tab, leaves the editor.'));
    return result;
  }
  if (check.kind === 'table') {
    const region = node('div', 'table-region answer-table'); region.tabIndex = 0; region.setAttribute('role', 'region'); region.setAttribute('aria-label', check.caption);
    const table = node('table'), header = node('tr'); table.setAttribute('aria-label', check.caption);
    region.append(studyText('p', 'table-caption', check.caption));
    const rowTitle = node('th'); rowTitle.scope = 'col'; rowTitle.append(node('span', 'visually-hidden', 'Row')); header.append(rowTitle);
    for (const title of check.columns) { const th = studyText('th', '', title); th.scope = 'col'; header.append(th); }
    table.append(append(node('thead'), header)); const body = node('tbody');
    for (const row of check.rows) {
      const tr = node('tr'), th = studyText('th', '', row.label); th.scope = 'row'; tr.append(th);
      for (const cell of row.cells) tr.append(cell.kind === 'given' ? studyText('td', '', cell.text) : append(node('td', 'blank-cell'), node('span', 'visually-hidden', 'to fill in')));
      body.append(tr);
    }
    table.append(body); region.append(table);
    root.append(region);
  }
  return result;
}
