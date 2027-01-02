import { askTarget, append, button, node, plainText, studyText } from '../shell/dom.mjs';
import { iconGlyph } from '../shell/navigation.mjs';
import { concepts, exam, patterns, topics } from './exam-state.mjs';
import { entry, mapEntry } from './exam-entry.mjs';
import { previewCluster } from './exam-clusters.mjs';
import { renderMap } from './exam-map.mjs';

// Paths describe membership. Only the authored links describe dependencies.
function hierarchy() {
  const root = { title: 'Semester', children: [] };
  const leaves = new Map(), mapped = new Set(exam.map.nodes.map(item => item.key));
  for (const topic of topics) {
    const branch = { title: topic.title, topic: topic.key, children: [], parent: root };
    for (const concept of exam.concepts) {
      if (concept.topic !== topic.key || !mapped.has(concept.key)) continue;
      let parent = branch;
      for (const title of concept.path || []) {
        let group = parent.children.find(item => !item.key && item.title === title);
        if (!group) {
          group = { title, parent, children: [] };
          parent.children.push(group);
        }
        parent = group;
      }
      const leaf = { title: concept.title, key: concept.key, parent };
      leaves.set(concept.key, leaf);
      parent.children.push(leaf);
    }
    if (branch.children.length) root.children.push(branch);
  }
  // Keep the topic, but skip a section that would only ask for another click.
  function compact(parent) {
    if (parent.key) return;
    while (parent !== root && parent.children.length === 1 && !parent.children[0].key) {
      parent.children = parent.children[0].children;
    }
    parent.children = parent.children.map(child => {
      while (parent !== root && child.children?.length === 1) child = child.children[0];
      child.parent = parent;
      return child;
    });
    parent.children.forEach(compact);
    parent.members = parent.children.flatMap(item => item.key ? [item.key] : item.members);
    parent.count = parent.members.length;
  }
  compact(root);
  if (root.children.length === 1) {
    const [topic] = root.children;
    topic.parent = null;
    return { root: topic, leaves };
  }
  return { root, leaves };
}

function pathTo(item) {
  const path = [];
  for (let part = item; part; part = part.parent) path.unshift(part);
  return path;
}

function control(item, action, style) {
  const result = button('', action, style);
  result.append(studyText('span', '', item.title));
  return result;
}

// A final branch doubles as a reading view. Keep the nodes for exploring links.
function levelEntries(children) {
  const section = node('section', 'exam-level');
  const heading = append(node('div', 'exam-level-heading'),
    node('h3', '', children.length + ' concepts'));
  section.append(heading);
  const disclosures = [];
  for (const child of children) {
    const { article, details } = entry(concepts.get(child.key), { id: false, cite: true });
    section.append(article);
    if (details) disclosures.push(details);
  }
  if (disclosures.length > 1) {
    const allOpen = () => disclosures.every(detail => detail.open);
    const toggle = button('Expand all', () => {
      const expand = !allOpen();
      for (const detail of disclosures) detail.open = expand;
    }, 'quiet');
    section.addEventListener('toggle', () => {
      toggle.textContent = allOpen() ? 'Collapse all' : 'Expand all';
    }, true);
    heading.append(toggle);
  }
  return section;
}

export function semesterMap(openList, initialKey) {
  if (!exam.map?.nodes?.length) return renderMap();
  const { root, leaves } = hierarchy();
  const host = node('div');
  const section = node('section', 'exam-map exam-layers');
  section.setAttribute('aria-label', 'Semester map');
  const title = node('h2', '', 'Semester map');
  const panel = node('div');
  const find = button('Find', search, 'quiet');
  find.prepend(iconGlyph('search'));
  const full = button('Full graph', () => showFull(), 'quiet');
  full.prepend(iconGlyph('network'));
  openList.prepend(iconGlyph('section'));
  const tools = append(node('div', 'exam-layer-tools'), find, full, openList);
  section.append(append(node('div', 'section-heading exam-map-heading'), title, tools), panel);
  host.append(section);
  let current = root, graph = null;
  const previous = [];
  // Keep the open entry and its workflow steps on the way back from another page.
  const opened = new Map();
  const locationKey = item => item.key || JSON.stringify(pathTo(item).map(part => part.topic || part.title));
  function remember() {
    const details = panel.querySelectorAll('details');
    if (details.length) opened.set(locationKey(current), [...details].map(detail => detail.open));
  }
  const returnTargets = fromPanel => (graph || panel).querySelectorAll(fromPanel ? '[aria-haspopup="dialog"]' : 'a');
  function saveLocation(event) {
    // In native fullscreen the panel lives inside the graph. The trigger already
    // saved the return position when the panel dispatched reference-leave.
    if (event.target.closest('.reference-panel')) return;
    const fromPanel = event.type === 'reference-leave';
    const link = fromPanel ? event.target : event.target.closest('a[data-route]');
    if (!link || event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    remember();
    const examMap = { key: current.key, graph: graph?.snapshot(),
      path: pathTo(current).slice(1).map(item => item.key || item.topic || item.title),
      trail: previous.map(item => item.key),
      opened: [...opened], fromPanel,
      index: [...returnTargets(fromPanel)].indexOf(link),
      href: link.dataset.route, top: link.getBoundingClientRect().top };
    history.replaceState({ ...history.state, examMap }, '');
  }
  section.addEventListener('click', saveLocation);
  section.addEventListener('reference-leave', saveLocation);

  function showFull(saved) {
    const topic = pathTo(current).find(part => part.topic);
    graph = renderMap(topic?.topic, current.key, root, leaves, saved);
    graph.addEventListener('click', saveLocation);
    graph.addEventListener('reference-leave', saveLocation);
    const back = button('', () => {
      graph.dispose(); graph = null;
      host.replaceChildren(section);
      askTarget(section.querySelector('.exam-map-card [data-ask-concept]'));
      full.focus({ preventScroll: true });
    }, 'quiet exam-return-layers');
    back.setAttribute('aria-label', 'Browse topics');
    const label = append(node('span'), node('span', 'exam-return-verb', 'Browse '), 'topics');
    back.append(iconGlyph('left'), label);
    graph.querySelector('.exam-map-heading h2').after(back);
    host.replaceChildren(graph);
    back.focus({ preventScroll: true });
  }

  function search() {
    const input = node('input');
    input.type = 'search';
    input.placeholder = 'Find a concept or section';
    input.setAttribute('aria-label', input.placeholder);
    const matches = node('div', 'exam-layer-results');
    const close = () => { panel.hidden = false; box.remove(); find.focus(); };
    const box = node('div');
    if (panel.hidden) { section.querySelector('input').focus(); return; }
    const items = [];
    function collect(parent) {
      for (const child of parent.children) {
        items.push(child);
        if (!child.key) collect(child);
      }
    }
    collect(root);
    for (const concept of exam.concepts) {
      if (!leaves.has(concept.key)) items.push({ ...concept, direct: true });
    }
    const normal = text => plainText(text).toLowerCase().replace(/[-–—\s]+/g, ' ').trim();
    const index = items.map(item => {
      const concept = concepts.get(item.key);
      const method = patterns.get(concept?.workflow_from);
      const steps = (method?.workflow || []).flatMap(step => [step.do, step.apply?.text, step.why]);
      const name = normal(item.title);
      const methodName = normal(method?.title || '');
      const terms = normal([concept?.line, concept?.trigger, ...steps].join(' '));
      return { item, name, key: normal(item.key || ''), methodName, terms };
    });
    function filter() {
      const term = normal(input.value);
      matches.replaceChildren();
      const words = term.split(' ');
      function rank({ name, key, methodName, terms }) {
        if (name === term) return 0;
        if (name.includes(term)) return 1;
        if (words.every(word => name.includes(word))) return 2;
        if (key.includes(term)) return 3;
        if (!words.every(word => [name, methodName, terms].some(part => part.includes(word)))) return 6;
        return words.some(word => methodName.split(' ').includes(word)) ? 4 : 5;
      }
      // A shared method can have distinct entries. Keep them together in
      // fallback results, after exact and partial name matches.
      const hits = index.map(row => ({ ...row, rank: rank(row) })).filter(hit => hit.rank < 6);
      const methods = [...new Set(hits.map(hit => hit.methodName))];
      hits.sort((a, b) => a.rank - b.rank || (a.rank === 4
        ? methods.indexOf(a.methodName) - methods.indexOf(b.methodName) : 0));
      for (const { item } of hits) {
        const row = control(item, () => {
          close();
          if (item.direct) location.hash = '#exam/sheet/' + item.key;
          else show(item, true);
        }, 'quiet');
        const context = item.direct ? ['Cheatsheet', topics.find(topic => topic.key === item.topic)?.title]
          : pathTo(item.parent).map(part => part.title);
        row.append(node('span', 'small', context.map(plainText).join(' › ')));
        matches.append(row);
      }
      if (!matches.childElementCount) matches.append(node('p', 'small', 'No matches. Try a shorter name.'));
      matches.scrollTop = 0;
    }
    input.addEventListener('input', filter);
    input.addEventListener('keydown', event => {
      if (event.key === 'Enter') matches.querySelector('button')?.click();
    });
    panel.hidden = true;
    box.append(append(node('div', 'exam-layer-search'), input, button('Close', close, 'quiet')), matches);
    section.append(box);
    filter(); input.focus();
  }

  function follow(item) {
    const back = previous.indexOf(item);
    const from = current.key;
    if (back === -1) previous.push(current);
    else previous.splice(back);
    show(item, true, true);
    if (back !== -1) panel.querySelector(`[data-related="${CSS.escape(from)}"]`)?.focus();
  }

  function show(item, focus = false, detour = false) {
    if (item !== root && item.count === 1) item = item.children[0];
    remember();
    const departing = current;
    current = item;
    if (!detour) previous.length = 0;
    let marker;
    const path = pathTo(item);
    const trail = node('nav', 'exam-layer-path');
    trail.setAttribute('aria-label', 'Map location');
    for (const part of path.slice(0, -1)) {
      if (part !== root && part.count === 1) continue;
      const label = control(part, () => show(part, true), 'quiet');
      label.setAttribute('aria-label', plainText(part.title));
      trail.append(label);
    }
    panel.replaceChildren();
    if (item !== root) panel.append(trail);
    if (previous.length) {
      const target = previous.at(-1);
      panel.append(button('← Back to ' + plainText(target.title), () => follow(target), 'quiet'));
    }
    if (item.key) {
      const concept = concepts.get(item.key);
      const { article, actions, relations } = mapEntry(concept, leaves, follow);
      article.querySelector('.exam-entry-title').setAttribute('aria-current', 'page');
      const card = append(node('div', 'exam-map-card'), article, actions, relations);
      panel.append(card);
      if (focus) askTarget(article);
    } else {
      if (focus) askTarget(null);
      const mark = pathTo(departing).find(part => part.parent === item);
      const board = node('div', 'exam-canopy');
      const split = item.children.length >= 4 ? Math.ceil(item.children.length / 2) : 0;
      if (split && split * 2 === item.children.length) {
        board.classList.add('paired');
        board.style.setProperty('--rows', split);
      }
      const hub = node('div', 'exam-hub');
      hub.append(studyText('span', '', item.title));
      if (!item.topic && item === root) {
        hub.classList.add('semester-root');
        hub.append(node('span', 'exam-topic-count', item.children.length + ' topics'));
      }
      if (item.children.some(child => !child.key)) {
        const unit = node('span', 'exam-hub-unit', 'Concepts');
        unit.setAttribute('aria-hidden', 'true');
        hub.append(unit);
      }
      hub.setAttribute('aria-current', 'page');
      board.append(hub);
      if (split) board.classList.add('branched');
      const tiles = item.children.every(child => !child.key);
      if (tiles) board.classList.add('topic-tiles');
      for (const [side, children] of [['west', item.children.slice(0, split)], ['east', item.children.slice(split)]]) {
        if (!children.length) continue;
        const arm = node('div', 'exam-arm ' + side);
        for (const child of children) {
          const choice = control(child, () => show(child, true), 'exam-branch');
          if (child === mark) { marker = choice; choice.classList.add('returning'); }
          if (tiles) {
            choice.dataset.tone = item.children.indexOf(child) % 8;
            choice.append(previewCluster(child.members, exam.map));
          }
          if (!child.key) {
            const count = node('span', 'small', child.count);
            count.append(node('span', 'exam-count-unit', child.count === 1 ? ' concept' : ' concepts'));
            choice.append(count);
          }
          arm.append(choice);
        }
        board.append(arm);
      }
      panel.append(board);
      if (item.children.length > 1 && item.children.every(child => child.key)) {
        panel.append(levelEntries(item.children));
      }
    }
    const flags = opened.get(locationKey(item));
    if (flags) panel.querySelectorAll('details').forEach((detail, i) => { detail.open = !!flags[i]; });
    if (focus) {
      const target = marker || panel.querySelector('[aria-current]') || title;
      if (!marker) target.tabIndex = -1;
      target.focus({ preventScroll: true });
      const box = section.getBoundingClientRect();
      if (marker || box.top < 0 || target.getBoundingClientRect().bottom > innerHeight) {
        (marker || section).scrollIntoView({ block: marker ? 'nearest' : 'start', behavior: 'instant' });
      }
    }
  }

  section.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    if (panel.hidden) section.querySelector('.exam-layer-search button').click();
    else if (previous.length) follow(previous.at(-1));
    else if (current.parent) show(current.parent.count === 1 ? root : current.parent, true);
    else return;
    event.preventDefault();
  });
  host.dispose = () => graph?.dispose();
  const saved = history.state?.examMap;
  if (saved && (saved.graph || !saved.key || leaves.has(saved.key))) {
    previous.push(...saved.trail.map(key => leaves.get(key)).filter(Boolean));
    for (const [key, flags] of saved.opened) opened.set(key, flags);
    let origin = root;
    for (const id of saved.path || []) {
      const child = origin.children?.find(item => (item.key || item.topic || item.title) === id);
      if (!child) break;
      origin = child;
    }
    show(leaves.get(saved.key) || origin, false, true);
    if (saved.graph && leaves.has(saved.graph.key)) showFull(saved.graph);
    history.replaceState({ ...history.state, examMap: null }, '');
    requestAnimationFrame(() => {
      const link = returnTargets(saved.fromPanel)[saved.index];
      if (!link?.isConnected || link.dataset.route !== saved.href) return;
      link.focus({ preventScroll: true });
      const scroller = matchMedia('(max-width: 799px)').matches ? window : link.closest('main');
      scroller?.scrollBy({ top: link.getBoundingClientRect().top - saved.top, behavior: 'instant' });
      link.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    });
  } else show(leaves.get(initialKey) || root);
  return host;
}
