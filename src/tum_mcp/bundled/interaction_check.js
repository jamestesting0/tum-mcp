// The interaction smoke: on the open page, use every stepping and help control the way a
// student would and report each one that does not respond. Returns the problems found and
// how many controls were exercised. Runs in the app page; never edits content.
async ({ query, study, exercise, lectureRoute, firstLecture, previewOnly }) => {
  const problems = [], frame = () => new Promise(resolve => requestAnimationFrame(() => resolve()));
  let used = 0;
  const say = (control, problem) => problems.push({ control, problem });
  const visible = element => Boolean(element && element.getClientRects().length && !element.closest('[hidden]'));
  const label = element => (element.closest('section')?.querySelector('h2, h3, h4')?.textContent || '').trim().slice(0, 60);
  const formulaBox = '.inline-math, .equation, .derivation-left, .derivation-relation, .derivation-right, .derivation-whole, .tex, math';
  const checked = new WeakMap();
  const scrolls = (mode, extent, client) => mode === 'scroll' || (mode === 'auto' && extent > client);
  const mathVisible = element => visible(element)
    && !element.closest('[inert], .katex-mathml, details:not([open]) > :not(summary)')
    && getComputedStyle(element).visibility === 'visible';
  const mathText = value => typeof value === 'string' ? /\\\(|<math[\s>]/.test(value)
    : value !== null && typeof value === 'object' && Object.values(value).some(mathText);
  const mathRoute = study || exercise;
  const data = mathRoute || lectureRoute ? (await import(new URL('data.mjs', location.href).href)).default : null;
  if (lectureRoute) {
    const [, key, section] = lectureRoute.split('/');
    const lectures = data.lectures.lectures;
    const lecture = lectures.find(item => item.key === key);
    const entry = id => document.querySelector(`[data-lecture-section="${CSS.escape(id)}"]`);
    if (!document.querySelector('.lecture-workspace')) say(lectureRoute, 'Lecture workspace did not open');
    if (key && !lecture) say(key, 'Lecture is absent from built data');
    if (document.documentElement.scrollWidth > innerWidth) say(lectureRoute, 'Lecture overflows the reading width');
    const checkImage = async (img, src, id) => {
      if (!img || img.getAttribute('src') !== src) { say(id, 'Expected lecture preview is absent'); return; }
      img.scrollIntoView({ block: 'center', behavior: 'instant' });
      let timer;
      try {
        await Promise.race([
          img.decode(),
          new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Preview timed out')), 5000); }),
        ]);
      } catch {
        say(id, 'Lecture preview failed to decode in view');
        return;
      } finally { clearTimeout(timer); }
      if (!visible(img) || !img.naturalWidth) say(id, 'Decoded lecture preview is hidden');
    };
    if (section) {
      if (document.activeElement !== entry(section)?.querySelector('h3')) say(section, 'Highlight heading did not receive focus');
    } else if (lecture) {
      for (const chapter of lecture.chapters || []) {
        const row = entry(chapter.key);
        const time = row?.querySelector('.lecture-chapter-time a');
        if (!time || time.href !== chapter.url || time.tabIndex < 0) say(chapter.key, 'Missing chapter recording link');
        if (chapter.slide_preview) await checkImage(row?.querySelector('.lecture-preview'), chapter.slide_preview, chapter.key);
      }
      for (const highlight of lecture.highlights) {
        await checkImage(entry(highlight.key)?.querySelector('.lecture-thumb img'), highlight.thumbnail.asset, highlight.key);
      }
    } else if (!key) {
      // Older and locally customised templates still use native fragment links.
      const index = new Map([...document.querySelectorAll('.topic-row a')].map(link =>
        [link.dataset.route ?? link.getAttribute('href'), link]));
      for (const item of lectures) {
        const row = index.get(`#lectures/${item.key}`);
        if (!row) say(item.key, 'Lecture missing from index');
        const cover = item.highlights[0]?.thumbnail.asset || item.chapters?.find(chapter => chapter.slide_preview)?.slide_preview;
        if (cover) await checkImage(row?.querySelector('img'), cover, item.key);
      }
      const destination = `#lectures/${firstLecture}`;
      const link = index.get(destination);
      if (firstLecture && link) {
        link.click(); await frame(); await frame(); used++;
        if (location.hash !== destination || !document.querySelector('.lecture-workspace h1')) say(firstLecture, 'Index row did not open the lecture');
      }
    }
    if (previewOnly) return { problems, used };
  }
  const { katexGroups, mathSizeFloor } = mathRoute
    ? await import(new URL('runtime/reading/math-fit.mjs', location.href).href) : {};
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const steps = exercise && data.exercises.sets.flatMap(set => set.exercises)
    .find(item => item.key === exercise).steps;
  const guideMath = mathText(steps || null);

  function layoutOf(element, cache) {
    let layout = cache.get(element);
    if (layout) return layout;
    const style = getComputedStyle(element), box = element.getBoundingClientRect();
    // An SVG foreignObject has a viewport in screen coordinates, but no HTML client box.
    const svg = element.localName === 'foreignObject';
    const scaleX = element.offsetWidth ? box.width / element.offsetWidth : 1;
    const scaleY = element.offsetHeight ? box.height / element.offsetHeight : 1;
    const left = box.left + (element.clientLeft || 0) * scaleX;
    const top = box.top + (element.clientTop || 0) * scaleY;
    const clientWidth = svg ? 0 : element.clientWidth;
    const clientHeight = svg ? 0 : element.clientHeight;
    const overflowX = svg ? 'clip' : style.overflowX;
    const overflowY = svg ? 'clip' : style.overflowY;
    layout = {
      box, left, top, scaleX, scaleY, svg, fontSize: parseFloat(style.fontSize),
      width: svg ? box.width : clientWidth * scaleX,
      height: svg ? box.height : clientHeight * scaleY,
      overflowX, overflowY, clientWidth, clientHeight,
      scrollWidth: overflowX === 'visible' ? 0 : element.scrollWidth,
      scrollLeft: overflowX === 'visible' ? 0 : element.scrollLeft,
      scrollHeight: overflowY === 'visible' ? 0 : element.scrollHeight,
      scrollTop: overflowY === 'visible' ? 0 : element.scrollTop,
    };
    cache.set(element, layout);
    return layout;
  }

  function mathIssue(formula, cache) {
    const marks = [...formula.querySelectorAll(`${katexGroups}, math`)].filter(mathVisible);
    if (!marks.length) marks.push(...[...formula.querySelectorAll('.katex-html')].filter(mathVisible));
    if (!marks.length && formula.matches('math')) marks.push(formula);
    const svg = formula.closest('svg');
    const matrix = svg?.getScreenCTM();
    const scale = matrix ? Math.hypot(matrix.c, matrix.d) : 1;
    const scrollOwner = svg?.closest('.graph-region, .uml-region')
      || formula.closest('td, th')?.closest('.table-region');
    const floor = mathSizeFloor(formula, rem);
    const width = layoutOf(formula, cache).box.width;
    const viewportWidth = document.documentElement.clientWidth;
    for (const mark of marks) {
      const layout = layoutOf(mark, cache);
      const size = layout.fontSize * scale;
      if (size < floor - .1) return { reason: `is too small (${size.toFixed(1)} px, minimum ${floor.toFixed(1)} px)`, width };
      let boxLeft = layout.box.left, boxRight = layout.box.right;
      let boxTop = layout.box.top, boxBottom = layout.box.bottom;
      let own = true;
      for (let node = mark; node && node !== document.body; node = node.parentElement) {
        const region = layoutOf(node, cache);
        const modeX = region.overflowX;
        if (modeX !== 'visible' && (region.clientWidth || region.scrollWidth || region.svg)) {
          const scrolling = scrolls(modeX, region.scrollWidth, region.clientWidth);
          if (own && scrolling) return { reason: 'has its own scrollbar', width: region.width };
          const shift = scrolling ? region.scrollLeft * region.scaleX : 0;
          const span = scrolling ? region.scrollWidth * region.scaleX : region.width;
          const min = region.left - shift;
          if (boxLeft < min - 2 || boxRight > min + span + 2) return { reason: 'is clipped', width: region.width };
          if (scrolling && node !== scrollOwner && boxRight > min + region.width + 2)
            return { reason: 'requires horizontal scrolling outside its table or diagram', width: region.width };
          if (scrolling) {
            const length = Math.min(boxRight - boxLeft, region.width);
            boxLeft = Math.max(region.left, Math.min(boxLeft, region.left + region.width - length));
            boxRight = boxLeft + length;
          }
        }
        const modeY = region.overflowY;
        if (modeY !== 'visible' && (region.clientHeight || region.scrollHeight || region.svg)) {
          const scrolling = scrolls(modeY, region.scrollHeight, region.clientHeight);
          if (own && scrolling) return { reason: 'has its own scrollbar', width: region.width };
          const shift = scrolling ? region.scrollTop * region.scaleY : 0;
          const span = scrolling ? region.scrollHeight * region.scaleY : region.height;
          const min = region.top - shift;
          if (boxTop < min - 2 || boxBottom > min + span + 2) return { reason: 'is clipped', width: region.width };
          if (scrolling) {
            const length = Math.min(boxBottom - boxTop, region.height);
            boxTop = Math.max(region.top, Math.min(boxTop, region.top + region.height - length));
            boxBottom = boxTop + length;
          }
        }
        if (node === formula) own = false;
      }
      if (boxLeft < -2 || boxRight > viewportWidth + 2)
        return { reason: 'extends beyond the reading viewport', width: viewportWidth };
    }
    return null;
  }

  async function inspectMath(root, context) {
    if (!root || !mathRoute) return;
    if (document.fonts.status === 'loading') { await document.fonts.ready; await frame(); }
    const cache = new Map(), suspects = [];
    for (const formula of root.querySelectorAll(formulaBox)) {
      if (formula.parentElement.closest(formulaBox) || !mathVisible(formula)) continue;
      const width = checked.has(formula) ? formula.getBoundingClientRect().width : layoutOf(formula, cache).box.width;
      if (checked.get(formula) === width) continue;
      checked.set(formula, width);
      if (mathIssue(formula, cache)) suspects.push(formula);
    }
    if (!suspects.length) return;
    await frame(); await frame();
    let settled = new Map();
    for (const formula of suspects) {
      let issue = mathIssue(formula, settled);
      if (issue && formula.matches('study-equation')) {
        formula.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        await frame(); await frame();
        settled = new Map();
        issue = mathIssue(formula, settled);
      }
      if (!issue) continue;
      const ink = [...formula.querySelectorAll('.katex-html')].map(node => node.textContent).join(' ') || formula.textContent;
      const excerpt = ink.replace(/\s+/g, ' ').trim().slice(0, 72);
      const heading = label(formula);
      say('math', `${context}${heading ? ` · ${heading}` : ''}: formula "${excerpt}" ${issue.reason} (available width ${Math.round(issue.width)} px). Split at a valid math boundary or use shorter notation.`);
    }
  }

  async function inspectDetails(root, context) {
    if (!study && !exercise) return;
    for (const details of root.querySelectorAll('details')) {
      if (details.open || !mathVisible(details) || !details.querySelector(formulaBox)) continue;
      details.open = true;
      await frame();
      await inspectMath(details, context);
      // A nested answer may also start closed. Keep its parent open until it is checked.
      await inspectDetails(details, context);
      details.open = false;
    }
  }

  async function inspectReading(root, context = 'Lesson or statement') {
    await inspectMath(root, context);
    await inspectDetails(root, context);
    for (const region of root.querySelectorAll('.equation, .derivation, .code-region, .term-bubble')) {
      if (!visible(region) || region.scrollWidth <= region.clientWidth + 2) continue;
      const overflow = getComputedStyle(region).overflowX;
      if (overflow === 'hidden' || overflow === 'clip') say('reading', 'Clipped content in ' + (label(region) || region.className));
    }
    for (const term of root.querySelectorAll('button.term')) {
      if (!visible(term)) continue;
      used++;
      term.scrollIntoView({ block: 'center', inline: 'nearest' });
      term.click();
      const bubble = term.parentElement.querySelector('.term-bubble');
      if (!bubble?.textContent.trim()) say('term', 'The term opened without a meaning');
      await inspectMath(bubble, `${context} · term`);
      if (term.closest('.annotation-tip') && bubble) {
        const box = bubble.getBoundingClientRect();
        if (box.left < 0 || box.right > innerWidth || box.top < 0 || box.bottom > innerHeight) {
          say('term', 'The annotation extends beyond the viewport');
        }
      }
      term.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      if (term.getAttribute('aria-expanded') === 'true') say('term', 'Escape did not close the meaning');
    }
  }

  await inspectReading(document.querySelector('main') || document.body);

  for (const walk of document.querySelectorAll('.walk')) {
    used++;
    const name = `walkthrough '${label(walk)}'`, next = walk.querySelector('[aria-label="Next step"]');
    const runs = [...walk.querySelectorAll('.segmented .segment')];
    for (const run of runs.length ? runs : [null]) {
      if (run) { run.click(); await frame(); }
      const jump = walk.querySelector('.walk-jump');
      if (jump) { jump.click(); await frame(); }
      const choices = [...walk.querySelectorAll(jump ? '.walk-menu-step' : '.walk-dot')];
      choices[0].click(); await frame();
      await inspectMath(walk, name);
      const first = walk.querySelector('.walk-card').innerText, seen = new Set([first]);
      for (let place = 1; place < choices.length; place++) {
        next.click(); await frame();
        await inspectMath(walk, name);
        const text = walk.querySelector('.walk-card').innerText;
        if (seen.has(text)) { say(name, 'Next did not change the step card'); break; }
        seen.add(text);
      }
      if (choices.length !== seen.size) say(name, `${seen.size} steps reached but ${choices.length} steps offered`);
      next.click(); await frame();
      if (walk.querySelector('.walk-card').innerText !== first) say(name, 'Next did not cycle to the first step');
      const all = walk.querySelector('.walk-toggle');
      all.click(); await frame();
      if (!visible(walk.querySelector('.walk-trace'))) say(name, 'All steps did not show the trace');
      await inspectMath(walk, `${name} · all steps`);
      all.click(); await frame();
      if (!visible(walk.querySelector('.walk-card'))) say(name, 'Step through did not bring back the step card');
    }
  }
  for (const controls of document.querySelectorAll('.diagram-controls:not(.walk-controls), .code-walk-controls')) {
    if (!visible(controls)) continue;
    used++;
    const next = controls.querySelector('[aria-label="Next step"], [aria-label="Next stop"]');
    const counter = controls.querySelector('.small, .code-walk-count');
    let guard = 0, before = counter?.textContent;
    const first = before;
    while (next && !next.disabled && guard++ < 120) {
      next.click(); await frame();
      await inspectMath(controls.parentElement, 'Stepper');
      if (counter && counter.textContent === before) { say(`stepper '${label(controls)}'`, 'Next did not advance'); break; }
      if (counter && counter.textContent === first) break;
      before = counter?.textContent;
    }
  }
  for (const pill of document.querySelectorAll('.pill-panel')) {
    if (!visible(pill)) continue;
    used++;
    const panel = pill.querySelector('.pill-content'), name = `pill '${label(pill)}'`;
    for (const segment of pill.querySelectorAll(':scope > .segmented .segment')) {
      segment.click(); await frame();
      if (panel.hidden || !panel.textContent.trim()) say(name, `${segment.textContent} opened an empty panel`);
      const guide = panel.querySelector('.exercise-step');
      const counter = guide?.querySelector('.step-count'), first = counter?.textContent;
      let remaining = guideMath ? steps.length : 1;
      do {
        const context = `${name} · ${segment.textContent}${counter ? ` · ${counter.textContent}` : ''}`;
        await inspectReading(panel, context);
        if (guideMath) {
          const hint = guide?.querySelector('.exercise-actions .secondary');
          while (visible(hint)) {
            const hints = guide.querySelector('.exercise-hints'), count = hints.childElementCount;
            hint.click();
            if (hints.childElementCount <= count) { say(name, 'Hint did not reveal its text'); break; }
            await inspectMath(hints, `${context} · hint`);
          }
        }
        const action = panel.querySelector('.exercise-actions .primary');
        if (action?.textContent === 'Compare') {
          action.click(); await frame();
          const feedback = panel.querySelector('.feedback');
          if (!feedback) say(name, 'Compare showed no answer');
          else await inspectReading(feedback, `${context} · answer`);
        } else if (guideMath && action?.textContent === 'Check') {
          for (const choice of guide.querySelectorAll('input[type="radio"]')) {
            choice.click(); action.click();
            await inspectReading(guide.querySelector('.exercise-feedback'), `${context} · feedback`);
            if (action.textContent !== 'Check') break;
          }
        }
        const next = guide?.querySelector('.step-navigation [aria-label="Next step"]');
        if (!guideMath || !next || next.disabled) break;
        const previous = counter.textContent;
        next.click(); await frame(); await frame();
        if (counter.textContent === previous) { say(name, 'Guide did not advance to the next step'); break; }
      } while (--remaining && counter.textContent !== first);
      segment.click(); await frame();
      if (!panel.hidden) say(name, `choosing the open ${segment.textContent} again did not close it`);
    }
  }
  if (study) {
    const unit = data.units.find(item => item.key === study);
    const tab = async view => {
      document.querySelector(`[role="tab"][aria-controls="panel-${view}"]`).click();
      await frame();
    };
    if (mathText(unit.explore)) {
      await tab('explore');
      await inspectReading(document.querySelector('#panel-explore'), 'Explore');
    }
    if (mathText(unit.flashcards)) {
      await tab('flashcards');
      for (const [index, card] of unit.flashcards.entries()) {
        if (mathText(card)) {
          const deck = document.querySelector('#panel-flashcards'), context = `Flashcard ${index + 1}`;
          await inspectMath(deck, context);
          deck.querySelector('[data-card-action="flip"]').click(); await frame();
          await inspectMath(deck, `${context} · answer`);
        }
        document.querySelector('#panel-flashcards [data-card-action="next"]').click();
      }
    }
    // A numeric question is answered even without math, so the app must accept its typed value.
    if (mathText(unit.questions) || unit.questions.some(item => item.answer)) {
      await tab('practice');
      for (const [index, question] of unit.questions.entries()) {
        const panel = document.querySelector('#panel-practice'), context = `Practice question ${index + 1}`;
        if (mathText(question) || question.answer) {
          panel.querySelector('.card-actions .secondary')?.click();
          await inspectReading(panel, context);
          if (question.answer) {
            const input = panel.querySelector('.practice-question input');
            input.value = String(question.answer.answer); input.dispatchEvent(new Event('input'));
          } else panel.querySelector(`input[value="${CSS.escape(question.correct)}"]`).click();
          panel.querySelector('button[type="submit"]').click(); await frame(); used++;
          if (panel.querySelector('.feedback h3')?.textContent !== 'Correct') say(context, 'the authored answer was not accepted as correct');
          await inspectReading(panel, `${context} · feedback`);
        }
        panel.querySelector('.practice-navigation [aria-label="Next question"]').click();
      }
    }
  }
  for (const action of document.querySelectorAll('.exam-guided-step .exercise-actions .primary')) {
    if (!/Compare/.test(action.textContent)) continue;
    used++;
    action.click(); await frame();
    if (!action.closest('.exam-guided-step').querySelector('.feedback')) say('worked practice', 'Compare showed no answer');
  }
  if (query) {
    used++;
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
    await frame();
    const input = document.querySelector('dialog.search-dialog[open] .search-input');
    if (!input) say('search', '"/" did not open search');
    else {
      input.value = query; input.dispatchEvent(new Event('input'));
      await frame();
      if (!document.querySelector('.search-result')) say('search', `no result for "${query}"`);
      input.closest('dialog').close();
    }
  }
  return { problems, used };
}
