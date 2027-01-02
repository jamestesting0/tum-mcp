import { clusterDiagram } from './exam-clusters.mjs';
import { askAvailable, askTarget, node, svgNode, studyText, button, append, plainText } from '../shell/dom.mjs';
import { exam, concepts, topics, conceptBadge, relationLabel } from './exam-state.mjs';
import { mapEntry } from './exam-entry.mjs';
import { iconButton, iconGlyph } from '../shell/navigation.mjs';

function lines(text, width = 20) {
  const words = text.split(/\s+/), result = [];
  for (const word of words) {
    const last = result.at(-1);
    if (last && (last + ' ' + word).length <= width) result[result.length - 1] = `${last} ${word}`;
    else result.push(word);
  }
  // A 56px card holds three 13px lines; only a longer title is shortened.
  return result.length > 3 ? [...result.slice(0, 2), `${result.slice(2).join(' ').slice(0, width - 1)}…`] : result;
}
const plainTitle = key => studyText('span', '', concepts.get(key)?.title || key).textContent;

const ICONS = {
  out: 'M3.5 8h9', in: 'M8 3.5v9M3.5 8h9',
  fit: 'M5.5 2H2v3.5M10.5 2H14v3.5M14 10.5V14h-3.5M2 10.5V14h3.5M6 6h4v4H6z',
  enter: 'M2 6V2h4M2 2l4 4M14 6V2h-4M14 2l-4 4M2 10v4h4M2 14l4-4M14 10v4h-4M14 14l-4-4',
  exit: 'M6 2v4H2M6 6 2 2M10 2v4h4M10 6l4-4M6 14v-4H2M6 10l-4 4M10 14v-4h4M10 10l4 4',
};
function tool(name, d, action, extra = '') {
  const control = button('', action, `quiet exam-map-tool ${extra}`.trim());
  const icon = svgNode('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true', focusable: 'false' });
  icon.append(svgNode('path', { d })); control.append(icon);
  control.setAttribute('aria-label', name);
  return control;
}
function legendItem(dashed, text) {
  const sample = svgNode('svg', { viewBox: '0 0 28 10', 'aria-hidden': 'true', focusable: 'false' });
  sample.append(svgNode('path', { d: dashed ? 'M2 5h24' : 'M2 5h20', class: dashed ? 'dashed' : '' }));
  if (!dashed) sample.append(svgNode('path', { d: 'M20 1.5 26 5l-6 3.5z', class: 'head' }));
  return append(node('span', 'exam-map-legend-item'), sample, node('span', '', text));
}

// The semester map: build-time positions, focusable nodes and, for the selection, the same entry
// the cheatsheet list shows, so a student reads the details without leaving the map.
// The smallest scale a map opens at, so 13px card titles stay legible.
const READABLE = 0.75;

export function renderMap(topicKey, conceptKey, tree, leaves, saved) {
  const phone = matchMedia('(max-width: 719px)');
  const map = exam.map;
  const root = node('section', 'exam-map');
  const title = node('h2', '', 'Semester map');
  // The map stays one destination in Contents as its visible topic changes.
  title.dataset.contentsLabel = title.textContent;
  root.setAttribute('aria-label', title.textContent);
  const heading = append(node('div', 'section-heading exam-map-heading'), title);
  root.append(heading);
  if (!map?.nodes?.length) { root.hidden = true; return root; }
  // Small diagrams can show every name at once. Larger diagrams open by topic.
  const clustered = map.nodes.length > 7 || map.regions.length > 2;
  root.classList.toggle('clustered', clustered);
  const links = new Map(map.nodes.map(item => [item.key, []]));
  for (const edge of map.edges) { links.get(edge.start).push({ ...edge, other: edge.end, out: true }); links.get(edge.end).push({ ...edge, other: edge.start, out: false }); }
  const card = node('div', 'exam-map-card'); card.setAttribute('role', 'region'); card.hidden = true;
  // Only the selection is announced, never the whole entry.
  const status = node('p', 'visually-hidden'); status.setAttribute('aria-live', 'polite');
  // Once the student opens an entry, the next selection opens too, so they can browse details.
  let expanded = false;
  const ordered = [...map.nodes].sort((a, b) => a.column - b.column || a.y - b.y || a.x - b.x);
  const elements = new Map();
  // Only following a link in the entry adds a step to Back. Picking a node keeps the centre.
  let selected = null, center = null, scope = tree;
  const trail = [];
  const details = () => card.querySelectorAll(':scope > .exam-entry details, :scope > .exam-relations details');
  const restoreDetails = flags => details().forEach((item, index) => { item.open = !!flags[index]; });
  const selection = () => ({ key: selected, center, framing, flags: [...details()].map(item => item.open) });
  root.snapshot = () => ({
    ...selection(), trail: [...trail],
    view: { ...view }, width: scroller.clientWidth, height: scroller.clientHeight,
  });
  function parentOf(key) {
    const parent = leaves.get(key).parent;
    return parent.count === 1 && parent.parent ? parent.parent : parent;
  }
  function zoomBranch(index) {
    if (selected) deselect(false);
    scope = scope.children[index];
    redraw();
    reset.focus({ preventScroll: true });
  }
  function closeReference() {
    const panel = card.querySelector(':scope > .reference-inline[open]');
    panel?.close();
    return !!panel;
  }
  function up() {
    if (closeReference()) return;
    if (trail.length) restore(trail.pop());
    else if (selected) deselect();
    else if (scope.parent) {
      const previous = scope;
      scope = scope.parent;
      redraw();
      svg.querySelector('[data-branch="' + scope.children.indexOf(previous) + '"]')?.focus({ preventScroll: true });
    }
  }
  function describe(key) {
    const concept = concepts.get(key);
    return [plainTitle(key), conceptBadge(concept), ...links.get(key).map(link => `${relationLabel(link.kind, link.out)} ${plainTitle(link.other)}`)].join('. ');
  }
  function highlightCards(key) {
    const related = new Set(links.get(key).map(link => link.other));
    for (const [other, element] of elements) {
      element.classList.toggle('selected', other === key);
      element.classList.toggle('related', related.has(other) && other !== key);
      element.setAttribute('aria-pressed', String(other === key));
    }
    for (const edge of svg.querySelectorAll('[data-edge]')) edge.classList.toggle('related', edge.dataset.start === key || edge.dataset.end === key);
  }
  // A relation can lead beyond the visible nodes. Move the centre only
  // when necessary, and let Back return to the entry and its reading position.
  function follow(item) {
    if (!clustered) { select(item.key); return; }
    const index = trail.findIndex(step => step.key === item.key);
    if (index >= 0) { restore(trail.splice(index)[0]); return; }
    trail.push({ ...selection(), top: card.scrollTop, related: item.key });
    const visible = item.key === center || links.get(center)?.some(link => link.other === item.key);
    select(item.key, { anchor: visible ? center : selected });
  }
  function restore(step) {
    select(step.key, { anchor: step.center, camera: step.framing });
    restoreDetails(step.flags);
    card.scrollTop = step.top;
    card.querySelector(`[data-related="${CSS.escape(step.related)}"]`)?.focus({ preventScroll: true });
  }
  function select(key, { initial = false, anchor = center, camera } = {}) {
    const closed = closeReference();
    if (camera === undefined && selected === key && center === anchor) {
      askTarget(card.querySelector('[data-ask-concept]'));
      if (closed) return;
      const disclosure = card.querySelector('.exam-entry-details');
      if (disclosure) disclosure.open = !disclosure.open;
      return;
    }
    const nextCenter = clustered && links.get(key).length ? anchor || key : null;
    const changeGraph = nextCenter !== center || !selected;
    center = nextCenter;
    selected = key;
    if (!clustered) highlightCards(key);
    const concept = concepts.get(key);
    // The open state carries over from the entry shown now, read when the selection changes.
    const current = card.querySelector('.exam-entry-details');
    if (current) expanded = current.open;
    const made = mapEntry(concept, leaves, follow);
    if (made.details) made.details.open = expanded;
    card.setAttribute('aria-label', plainTitle(key));
    card.replaceChildren(iconButton('Close', 'close', deselect), made.article, made.actions, made.relations);
    card.scrollTop = 0;
    card.hidden = false;
    if (!initial) askTarget(made.article);
    status.textContent = `Selected: ${plainTitle(key)}`;
    if (inlinePhone() && !initial && view.scale < .89) fit(false);
    if (clustered) {
      if (changeGraph) redraw(initial ? saved?.framing : camera);
      else {
        highlight();
        if (camera !== undefined) fit(true, camera);
      }
      if (!initial) {
        svg.querySelector('.selected')?.focus({ preventScroll: true });
        if (!root.classList.contains('expanded')) {
          const beside = getComputedStyle(root).display === 'grid';
          const preview = expanded ? made.article.querySelector('.exam-entry-row') : card;
          (beside ? frame : preview).scrollIntoView({ block: 'nearest', behavior: 'instant' });
        }
      }
      return;
    }
    // In full screen the details sit beside the map, which narrows: keep the node in view.
    if (root.classList.contains('expanded') || phone.matches) requestAnimationFrame(() => {
      if (disposed || selected !== key) return;
      reveal(position.get(key));
      if (inlinePhone() && !initial) {
        // A long worked answer can fill more than a screen. Reveal the summary
        // and leave the selected node in the visible part of the drawing.
        const summary = made.article.querySelector('.exam-entry-row');
        summary.scrollIntoView({ block: 'nearest', behavior: 'instant' });
        const top = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
        const nodeBox = elements.get(key).getBoundingClientRect();
        if (nodeBox.top < top) scroller.scrollTop -= top - nodeBox.top + 8;
      }
    });
  }
  function deselect(restoreFocus = true) {
    closeReference();
    const key = trail[0]?.center || center || selected;
    trail.length = 0;
    askTarget(null);
    selected = center = null; card.hidden = true; card.replaceChildren(); status.textContent = '';
    if (clustered) {
      redraw();
      if (restoreFocus) {
        const origin = svg.querySelector(`[data-concept="${CSS.escape(key)}"]`);
        (origin || scroller).focus();
      }
      return;
    }
    for (const element of elements.values()) { element.classList.remove('selected', 'related'); element.setAttribute('aria-pressed', 'false'); }
    for (const edge of svg.querySelectorAll('[data-edge]')) edge.classList.remove('related');
    if (key && restoreFocus) elements.get(key)?.focus({ preventScroll: true });
  }
  const scroller = node('div', 'exam-map-scroll'); scroller.tabIndex = 0;
  // The collapsed frame takes the map's shape, so a wide, short map leaves no empty band.
  scroller.style.aspectRatio = `${map.width + 64} / ${map.height + 112}`;
  scroller.setAttribute('aria-label', 'Semester map canvas. Arrow keys move it, plus and minus zoom, 0 fits it.');
  const svg = svgNode('svg', { viewBox: `0 0 ${map.width} ${map.height}`, class: 'exam-map-svg', role: 'group', 'aria-label': 'Semester map of exam-relevant ideas' });
  const position = new Map(map.nodes.map(item => [item.key, item]));
  const draw = clustered ? clusterDiagram(svg, map, links, select, describe, zoomBranch) : null;
  if (!clustered) drawCards();
  function drawCards() {
    // Arrowheads keep one size at every line width and take the colour of their line: the line
    // stops where the head begins, and the last stretch runs straight into it.
    const head = 9, stub = 10, defs = svgNode('defs');
    for (const [id, className] of [['exam-arrow', 'exam-arrow-head'], ['exam-arrow-related', 'exam-arrow-head related']]) {
      const marker = svgNode('marker', { id, viewBox: '0 0 10 10', refX: 0, refY: 5, markerWidth: head, markerHeight: head, markerUnits: 'userSpaceOnUse', orient: 'auto' });
      marker.append(svgNode('path', { d: 'M0 0L10 5L0 10z', class: className })); defs.append(marker);
    }
    svg.append(defs);
    // Each topic is a tinted region with its title centred on top; its tone also marks its cards.
    map.regions.forEach((region, index) => {
      const group = svgNode('g', { class: 'exam-region', 'data-tone': index % 6, 'data-topic': region.topic, 'aria-hidden': 'true' });
      group.append(svgNode('rect', { x: region.x, y: region.y, width: region.width, height: region.height, rx: 14 }));
      const label = svgNode('text', { x: region.x + region.width / 2, y: region.y + map.header / 2 + 5, 'text-anchor': 'middle' });
      label.textContent = plainText(region.title); group.append(label);
      svg.append(group);
    });
    const width = map.node_width, height = map.node_height;
    // A line never crosses a card other than its own two. It takes the simplest route that stays
    // clear: one smooth curve, else rounded corners through the gaps between cards and regions.
    const cards = map.nodes.map(item => [item.x, item.y, item.x + width, item.y + height, item.key]);
    const crosses = (points, own) => points.some(([x, y]) => cards.some(([l, t, r, low, key]) => !own.includes(key) && x > l - 4 && x < r + 4 && y > t - 4 && y < low + 4));
    const lefts = [...new Set(map.nodes.map(item => item.x))].sort((p, q) => p - q);
    const channels = lefts.slice(1).map((x, i) => [lefts[i] + width, x]).filter(([l, r]) => r - l > 12).map(([l, r]) => (l + r) / 2);
    const along = points => points.slice(1).flatMap(([x, y], i) => {
      const [px, py] = points[i], steps = Math.max(1, Math.ceil(Math.hypot(x - px, y - py) / 6));
      return Array.from({ length: steps }, (_, k) => [px + (x - px) * (k + 1) / steps, py + (y - py) * (k + 1) / steps]);
    });
    const sampled = (p0, p1, p2, p3) => Array.from({ length: 24 }, (_, i) => {
      const t = (i + 1) / 25, u = 1 - t;
      return [0, 1].map(k => u * u * u * p0[k] + 3 * u * u * t * p1[k] + 3 * u * t * t * p2[k] + t * t * t * p3[k]);
    });
    const rounded = (points, radius = 10) => points.map(([x, y], i) => {
      if (i === 0) return `M${x} ${y}`;
      if (i === points.length - 1) return `L${x} ${y}`;
      const [px, py] = points[i - 1], [nx, ny] = points[i + 1];
      const before = Math.hypot(x - px, y - py) || 1, after = Math.hypot(nx - x, ny - y) || 1;
      const k1 = Math.min(radius, before / 2), k2 = Math.min(radius, after / 2);
      return `L${x - (x - px) / before * k1} ${y - (y - py) / before * k1}Q${x} ${y} ${x + (nx - x) / after * k2} ${y + (ny - y) / after * k2}`;
    }).join('');
    // Links leaving one card's bottom start apart, ordered by where they go, so no two share a
    // start; links arriving at a card's top land apart the same way.
    const below = map.edges.filter(edge => edge.kind !== 'contrasts' && position.get(edge.end).y > position.get(edge.start).y + height);
    const share = new Map();
    for (const [end, other] of [['start', 'end'], ['end', 'start']]) {
      for (const key of position.keys()) {
        const group = below.filter(edge => edge[end] === key).sort((p, q) => position.get(p[other]).x - position.get(q[other]).x);
        group.forEach((edge, index) => share.set(`${end}:${edge.start}>${edge.end}`, (index + 1) / (group.length + 1)));
      }
    }
    const port = (edge, end) => position.get(edge[end]).x + width * (share.get(`${end}:${edge.start}>${edge.end}`) ?? 0.5);
    // A blocked downward arrow turns into the side of its target. Give converging
    // arrows separate heights there too, and keep the last segment pointing inward.
    const sidePorts = new Map(), tracks = [];
    for (const item of map.nodes) {
      const incoming = map.edges.filter(edge => edge.kind !== 'contrasts' && edge.end === item.key)
        .sort((a, b) => position.get(a.start).y - position.get(b.start).y);
      incoming.forEach((edge, i) => sidePorts.set(edge, item.y + height * (i + 1) / (incoming.length + 1)));
    }
    for (const edge of map.edges) {
      const a = position.get(edge.start), b = position.get(edge.end), own = [edge.start, edge.end];
      // Within a column, a link that would pass behind another card runs beside the column instead:
      // out of its source's free side, along the column, into the same side of its target.
      const lane = arrow => {
        const members = map.nodes.filter(item => item.column === a.column);
        const free = side => [a, b].every(end => !members.some(item => item.y === end.y && (item.x - end.x) * side > 0));
        const side = free(-1) ? -1 : free(1) ? 1 : 0;
        const region = map.regions[a.column];
        const outside = side || (a.x + b.x + width < region.x * 2 + region.width ? -1 : 1);
        const boundary = outside < 0 ? Math.min(...members.map(item => item.x)) : Math.max(...members.map(item => item.x)) + width;
        const y = arrow ? sidePorts.get(edge) : b.y + height / 2;
        const start = a.y + height / 2;
        const top = Math.min(start, y), bottom = Math.max(start, y);
        const offsets = [head + 6, head + 13, head + 20];
        const available = offsets.map(offset => boundary + outside * offset).filter(x => x > 0 && x < map.width);
        const x = available.find(x => !tracks.some(track => track.x === x && top < track.bottom && bottom > track.top)) ?? available[0];
        tracks.push({ x, top, bottom });
        if (!side) {
          // Opposite columns leave no shared free side. Turn in the gaps between
          // rows so the connecting line never passes through a third concept.
          const down = b.y > a.y;
          const x1 = port(edge, 'start'), x2 = port(edge, 'end');
          const y1 = down ? a.y + height : a.y, y2 = down ? b.y : b.y + height;
          const gap = (down ? 1 : -1) * 18;
          return rounded([[x1, y1], [x1, y1 + gap], [x, y1 + gap], [x, y2 - gap],
            [x2, y2 - gap], [x2, y2 - (arrow ? Math.sign(gap) * head : 0)]], 6);
        }
        const out = side < 0 ? a.x : a.x + width, into = (side < 0 ? b.x : b.x + width) + side * (arrow ? head : 0);
        return rounded([[out, start], [x, start], [x, y], [into, y]]);
      };
      // Between rows of regions a link never crosses a region's title or ideas: out of the source's
      // outer side into the gap beside its region, along the gap between the rows, into the
      // target's outer side.
      const between = arrow => {
        const ra = map.regions[a.column], rb = map.regions[b.column], half = map.gap / 2;
        const leftOf = (item, region) => item.x + width / 2 < region.x + region.width / 2;
        const ga = leftOf(a, ra) ? ra.x - half : ra.x + ra.width + half, gb = leftOf(b, rb) ? rb.x - half : rb.x + rb.width + half;
        const out = leftOf(a, ra) ? a.x : a.x + width, side = leftOf(b, rb) ? -1 : 1;
        const into = (side < 0 ? b.x : b.x + width) + side * (arrow ? head : 0);
        const y = arrow ? sidePorts.get(edge) : b.y + height / 2;
        const lane = rb.y > ra.y ? rb.y - half : ra.y - half;
        return rounded([[out, a.y + height / 2], [ga, a.y + height / 2], [ga, lane], [gb, lane], [gb, y], [into, y]]);
      };
      // Down to a later row, the shortest clear route: straight down out of the source, along the
      // gap above the target's row, and into the target's top beside its region's title.
      const drop = () => {
        const rb = map.regions[b.column], x1 = port(edge, 'start'), lane = rb.y - map.gap / 2;
        const clearance = plainText(rb.title).length * 3.9 + 8, centre = rb.x + rb.width / 2;
        const entries = [b.x + width * 0.8, b.x + width * 0.2].filter(x => Math.abs(x - centre) > clearance)
          .sort((p, q) => Math.abs(p - x1) - Math.abs(q - x1));
        const points = entries.length && [[x1, a.y + height], [x1, lane], [entries[0], lane], [entries[0], b.y - head]];
        return points && !crosses(along(points), own) ? rounded(points) : null;
      };
      let path;
      if (edge.kind === 'contrasts' && a.y === b.y && a.column === b.column) {
        // Two confusable neighbours share a dashed bracket under them, which a short dash between
        // the cards would not show.
        const [left, right] = a.x < b.x ? [a, b] : [b, a], low = a.y + height + 12;
        path = rounded([[left.x + width * 0.7, a.y + height], [left.x + width * 0.7, low], [right.x + width * 0.3, low], [right.x + width * 0.3, a.y + height]], 8);
      } else if (edge.kind === 'contrasts') {
        const straight = [[a.x + width / 2, a.y + height / 2], [b.x + width / 2, b.y + height / 2]];
        const blocked = crosses(along(straight), own);
        path = (blocked && a.column === b.column && a.y !== b.y && lane(false))
          || (map.regions[a.column].y !== map.regions[b.column].y && between(false))
          || `M${straight[0][0]} ${straight[0][1]}L${straight[1][0]} ${straight[1][1]}`;
      } else if (a.column !== b.column && map.regions[a.column].y !== map.regions[b.column].y) {
        path = (b.y > a.y && drop()) || between(true);
      } else if (a.column !== b.column) {
        const forward = b.x > a.x, side = forward ? 1 : -1, x1 = forward ? a.x + width : a.x;
        const x2 = (forward ? b.x : b.x + width) - side * head, y1 = a.y + height / 2, y2 = sidePorts.get(edge);
        const x3 = x2 - side * stub, bend = (x3 - x1) / 2;
        if (!crosses(sampled([x1, y1], [x1 + bend, y1], [x3 - bend, y2], [x3, y2]), [edge.start, edge.end])) {
          path = `M${x1} ${y1}C${x1 + bend} ${y1} ${x3 - bend} ${y2} ${x3} ${y2}L${x2} ${y2}`;
        } else {
          const out = x1 + side * 14, into = x3 - side * 14;
          // Two corners: across at the source's height, along a column gap, then into the target.
          const turns = [...channels.filter(x => (x - out) * side > 0 && (into - x) * side > 0)
            .sort((p, q) => Math.abs(p - (x1 + x3) / 2) - Math.abs(q - (x1 + x3) / 2)), into, out]
            .map(x => [[x1, y1], [x, y1], [x, y2], [x2, y2]]).find(points => !crosses(along(points), own));
          // A target in the far column may have a neighbour on the incoming
          // side. Approach it from the row gap instead of cutting through that card.
          const down = y2 > y1, end = down ? b.y : b.y + height;
          const approach = end + (down ? -18 : 18), entry = port(edge, 'end');
          path = rounded(turns || [[x1, y1], [out, y1], [out, approach],
            [entry, approach], [entry, end + (down ? -head : head)]], 6);
        }
      } else if (b.y > a.y + height) {
        const x1 = port(edge, 'start'), y1 = a.y + height, x2 = port(edge, 'end'), y2 = b.y - head, y3 = y2 - stub, middle = (y1 + y3) / 2;
        path = (crosses(sampled([x1, y1], [x1, middle], [x2, middle], [x2, y3]), own) && lane(true))
          || `M${x1} ${y1}C${x1} ${middle} ${x2} ${middle} ${x2} ${y3}L${x2} ${y2}`;
      } else {
        const x1 = a.x + width, y1 = a.y + height / 2, x2 = b.x, y2 = b.y + height / 2, length = Math.hypot(x2 - x1, y2 - y1) || 1;
        path = `M${x1} ${y1}L${x2 - (x2 - x1) * head / length} ${y2 - (y2 - y1) * head / length}`;
      }
      const line = svgNode('path', { d: path, class: `exam-edge ${edge.kind}`, 'data-edge': '', 'data-start': edge.start, 'data-end': edge.end, 'aria-hidden': 'true' });
      if (edge.kind !== 'contrasts') line.setAttribute('marker-end', 'url(#exam-arrow)');
      svg.append(line);
    }
    for (const item of ordered) {
      const concept = concepts.get(item.key);
      const group = svgNode('g', { class: `exam-node ${concept.tier}`, 'data-tone': item.column % 6, transform: `translate(${item.x} ${item.y})`, tabindex: 0, role: 'button', 'aria-pressed': 'false', 'aria-label': describe(item.key), 'data-concept': item.key, 'data-topic': concept.topic });
      group.append(svgNode('rect', { width, height, rx: 8 }));
      const text = svgNode('text', { x: width / 2, y: height / 2, 'text-anchor': 'middle' });
      const rows = lines(plainTitle(item.key));
      rows.forEach((row, index) => { const span = svgNode('tspan', { x: width / 2, dy: index === 0 ? `${(1 - rows.length) * 0.6 + 0.35}em` : '1.2em' }); span.textContent = row; text.append(span); });
      group.append(text);
      group.addEventListener('click', () => select(item.key));
      group.addEventListener('focus', () => reveal(item));
      group.addEventListener('keydown', event => {
        const index = ordered.findIndex(entry => entry.key === item.key);
        const next = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(item.key); }
        else if (next) { event.preventDefault(); elements.get(ordered[(index + next + ordered.length) % ordered.length].key).focus(); }
      });
      elements.set(item.key, group); svg.append(group);
    }
  }
  // The canvas: a viewBox over the build-time layout that the student moves and zooms.
  const lifetime = new AbortController(), signal = lifetime.signal;
  let disposed = false;
  const view = { x: 0, y: 0, scale: 1 };
  const clamp = value => Math.min(3, Math.max(0.2, value));
  const inlinePhone = () => !clustered && phone.matches && !root.classList.contains('expanded');
  let fitted = false, bounds, narrow, short, overviewScale, framing;
  function highlight() {
    picker.value = selected || '';
    for (const item of svg.querySelectorAll('[data-concept]')) {
      const active = item.dataset.concept === selected;
      item.classList.toggle('selected', active);
      item.setAttribute('aria-pressed', String(active));
    }
  }
  function redraw(camera = null) {
    narrow = scroller.clientWidth < 560;
    short = innerHeight < 740;
    bounds = draw(scope, center, narrow, short);
    const deeper = scope !== tree || !!selected;
    title.textContent = deeper ? plainText((leaves.get(center)?.parent || scope).title) : title.dataset.contentsLabel;
    root.classList.toggle('has-scope', deeper);
    root.classList.toggle('has-selection', !!selected);
    highlight();
    reset.hidden = !deeper;
    reset.replaceChildren(iconGlyph('left'), selected || scope.parent !== tree ? 'Back' : 'All topics');
    scroller.style.aspectRatio = bounds.width + ' / ' + bounds.height;
    framing = camera;
    fit(true, camera);
  }
  function apply(manual = false) {
    if (disposed) return;
    // Keep vertical swipes native on a phone. Scroll just the tall drawing,
    // leaving the controls and the selected entry within reach.
    const inline = inlinePhone();
    const height = inline ? Math.ceil(map.height * view.scale + 32) : scroller.clientHeight;
    svg.style.height = inline ? height + 'px' : '';
    const width = scroller.clientWidth;
    const y = inline ? -16 / view.scale : view.y;
    if (width && height) svg.setAttribute('viewBox', `${view.x} ${y} ${width / view.scale} ${height / view.scale}`);
    if (inline) {
      scroller.scrollTop = (view.y - y) * view.scale;
      view.y = y + scroller.scrollTop / view.scale;
    }
    // A wide Recall panel can switch the diagram to its narrower layout. Keep
    // manual zoom and the visible centre relative to the fitted drawing.
    if (clustered && manual) framing = {
      x: (view.x + width / (2 * view.scale)) / bounds.width,
      y: (view.y + height / (2 * view.scale)) / bounds.height,
      zoom: view.scale / overviewScale,
    };
    if (clustered) scroller.classList.toggle('zoomed', view.scale > overviewScale + .001);
    scroller.dataset.scale = String(view.scale);
  }
  scroller.addEventListener('scroll', () => {
    if (inlinePhone()) view.y = (scroller.scrollTop - 16) / view.scale;
  }, { signal });
  // Start with the entire course, then let a selection zoom into its topic.
  function fit(whole = true, camera = null) {
    const width = scroller.clientWidth, height = scroller.clientHeight;
    if (!width || !height) return;
    if (clustered) {
      if (!bounds || narrow !== (width < 560) || short !== (innerHeight < 740)) { redraw(camera); return; }
      framing = camera;
      overviewScale = Math.min(width / bounds.width, height / bounds.height);
      view.scale = camera ? clamp(overviewScale * camera.zoom) : overviewScale;
      view.x = bounds.width * (camera?.x ?? .5) - width / (2 * view.scale);
      view.y = bounds.height * (camera?.y ?? .5) - height / (2 * view.scale);
      fitted = true; apply();
      return;
    }
    const across = (width - 32) / map.width;
    const inline = inlinePhone();
    const active = position.get(selected);
    const topic = active ? concepts.get(active.key).topic : topicKey;
    const region = map.regions.find(item => item.topic === topic) || map.regions[0];
    if (inline) {
      // Keep both columns of the current topic together, trimming outer padding first.
      view.scale = whole ? Math.min(across, (innerHeight * .45 - 32) / map.height, 1.25) : Math.max(0.9, Math.min(1, (width - 4) / (region.width - 32)));
    } else {
      view.scale = clamp(whole ? Math.min(across, (height - 32) / map.height, 1.25) : Math.min(Math.max(across, phone.matches ? 14 / 13 : READABLE), 1.25));
    }
    const start = (size, room) => size * view.scale <= room - 32 ? (size - room / view.scale) / 2 : -16 / view.scale;
    view.x = start(map.width, width); view.y = start(map.height, height);
    if (!whole && phone.matches) {
      const center = !inline && active ? active.x + map.node_width / 2 : region.x + region.width / 2;
      view.x = center - width / (2 * view.scale);
      view.y = active ? active.y + map.node_height / 2 - height / (2 * view.scale) : region.y - 8;
    } else if (!whole && (active || topicKey)) {
      // On a larger canvas preserve the whole width when it fits.
      if (map.width * view.scale > width) view.x = region.x + region.width / 2 - width / (2 * view.scale);
      if (map.height * view.scale > height) view.y = active ? active.y + map.node_height / 2 - height / (2 * view.scale) : region.y - 8;
    }
    fitted = true; apply();
  }
  function zoomAt(factor, cx = scroller.clientWidth / 2, cy = scroller.clientHeight / 2) {
    const wx = view.x + cx / view.scale, wy = view.y + cy / view.scale;
    view.scale = clamp(view.scale * factor); view.x = wx - cx / view.scale; view.y = wy - cy / view.scale; apply(true);
  }
  function pan(dx, dy) {
    if (!dx && !dy) return;
    view.x -= dx / view.scale; view.y -= dy / view.scale; apply(true);
  }
  function reveal(item) {
    const width = scroller.clientWidth / view.scale, height = scroller.clientHeight / view.scale;
    const inside = item.x >= view.x && item.y >= view.y && item.x + map.node_width <= view.x + width && item.y + map.node_height <= view.y + height;
    if (!inside) { view.x = item.x + map.node_width / 2 - width / 2; view.y = item.y + map.node_height / 2 - height / 2; apply(); }
  }
  const pointers = new Map();
  let travelled = 0, pinch = null, suppressClick = false, pressed = null;
  const local = event => { const box = scroller.getBoundingClientRect(); return [event.clientX - box.left, event.clientY - box.top]; };
  const contacts = () => {
    const [[ax, ay], [bx, by]] = pointers.values(), box = scroller.getBoundingClientRect();
    return { distance: Math.hypot(ax - bx, ay - by), x: (ax + bx) / 2 - box.left, y: (ay + by) / 2 - box.top };
  };
  scroller.addEventListener('pointerdown', event => {
    if (event.button > 0) return;
    if (!pointers.size) { suppressClick = false; travelled = 0; pressed = event.target.closest('[data-concept],[data-branch]'); }
    pointers.set(event.pointerId, [event.clientX, event.clientY]);
    scroller.setPointerCapture(event.pointerId);
    if (pointers.size === 2) {
      pinch = contacts(); travelled = Infinity; pressed = null;
      for (const id of pointers.keys()) scroller.setPointerCapture(id);
    }
  }, { signal });
  scroller.addEventListener('pointermove', event => {
    const last = pointers.get(event.pointerId);
    if (!last) return;
    pointers.set(event.pointerId, [event.clientX, event.clientY]);
    if (pointers.size > 2) return;
    if (pointers.size === 2) {
      const current = contacts();
      if (pinch && pinch.distance) {
        const wx = view.x + pinch.x / view.scale, wy = view.y + pinch.y / view.scale;
        view.scale = clamp(view.scale * current.distance / pinch.distance);
        view.x = wx - current.x / view.scale; view.y = wy - current.y / view.scale; apply(true);
      }
      pinch = current; return;
    }
    const dx = event.clientX - last[0], dy = event.clientY - last[1];
    if (!root.classList.contains('expanded') && !scroller.classList.contains('zoomed') && event.pointerType !== 'mouse' && Math.abs(dx) <= Math.abs(dy)) return;
    travelled += Math.abs(dx) + Math.abs(dy);
    if (travelled > 6) {
      if (!scroller.hasPointerCapture(event.pointerId)) scroller.setPointerCapture(event.pointerId);
      scroller.classList.add('panning'); pan(dx, dy);
    }
  }, { signal });
  function release(event) {
    if (!pointers.delete(event.pointerId)) return;
    const tapped = event.type === 'pointerup' && !pointers.size && travelled <= 6 && pressed;
    if (travelled > 6 || tapped) suppressClick = true;
    if (scroller.hasPointerCapture(event.pointerId)) scroller.releasePointerCapture(event.pointerId);
    pinch = null;
    if (tapped && pressed.contains(document.elementFromPoint(event.clientX, event.clientY))) {
      if (pressed.hasAttribute('data-branch')) zoomBranch(Number(pressed.dataset.branch));
      else select(pressed.dataset.concept);
    }
    if (!pointers.size) pressed = null;
    if (!pointers.size) scroller.classList.remove('panning');
  }
  for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) scroller.addEventListener(name, release, { signal });
  scroller.addEventListener('click', event => {
    if (suppressClick) { suppressClick = false; event.stopPropagation(); event.preventDefault(); }
  }, { signal, capture: true });
  scroller.addEventListener('wheel', event => {
    const full = root.classList.contains('expanded');
    if (!(event.ctrlKey || event.metaKey) && !full) return;
    event.preventDefault();
    if (event.ctrlKey || event.metaKey) zoomAt(Math.exp(-event.deltaY * 0.0025), ...local(event)); else pan(-event.deltaX, -event.deltaY);
  }, { passive: false });
  if (clustered) scroller.addEventListener('focusin', event => {
    const label = event.target.closest('.cluster-nodes > g:focus-visible')?.querySelector('.cluster-name');
    if (!label) return;
    const box = label.getBoundingClientRect(), frame = svg.getBoundingClientRect();
    function shift(start, end, low, high) {
      if (end - start > high - low) return (low + high - start - end) / 2;
      return Math.max(0, low - start) + Math.min(0, high - end);
    }
    pan(shift(box.left, box.right, frame.left + 4, frame.right - 4),
      shift(box.top, box.bottom, frame.top + 4, frame.bottom - 4));
  });
  scroller.addEventListener('keydown', event => {
    if (event.target !== scroller) return;
    const step = 48, moves = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (moves[event.key]) pan(...moves[event.key]);
    else if (event.key === '+' || event.key === '=') zoomAt(1.25);
    else if (event.key === '-') zoomAt(0.8);
    else if (event.key === '0') fit();
    else return;
    event.preventDefault();
  });
  const full = tool('Full screen', ICONS.enter, () => toggleFull(), 'exam-map-full');
  const dialog = node('dialog', 'exam-map-modal');
  dialog.setAttribute('aria-label', title.dataset.contentsLabel);
  const placeholder = node('div');
  let reading = null, locks = [];
  function openFallback() {
    reading = { x: scrollX, y: scrollY, main: root.closest('main'), top: root.closest('main')?.scrollTop };
    placeholder.style.height = root.getBoundingClientRect().height + 'px';
    root.before(placeholder); dialog.append(root); document.body.append(dialog);
    locks = [...new Set([document.documentElement, document.body, reading.main].filter(Boolean))]
      .map(element => ({ element, overflow: element.style.overflow }));
    for (const lock of locks) lock.element.style.overflow = 'hidden';
    dialog.showModal(); setExpanded(true); full.focus({ preventScroll: true });
  }
  function closeFallback() {
    if (!dialog.open) return;
    cancelPointers(); dialog.close();
    placeholder.replaceWith(root); dialog.remove();
    for (const lock of locks) lock.element.style.overflow = lock.overflow;
    locks = []; setExpanded(false);
    // The desktop reading pane normally scrolls smoothly. Restore it before returning focus.
    reading.main?.scrollTo({ top: reading.top, behavior: 'instant' });
    window.scrollTo({ left: reading.x, top: reading.y, behavior: 'instant' });
    full.focus({ preventScroll: true });
  }
  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    if (closeReference()) return;
    if (clustered && (selected || scope.parent)) up(); else if (!card.hidden) deselect(); else closeFallback();
  }, { signal });
  function cancelPointers() {
    const captured = [...pointers.keys()]; pointers.clear();
    for (const id of captured) if (scroller.hasPointerCapture(id)) scroller.releasePointerCapture(id);
    pinch = null; travelled = 0; suppressClick = false; pressed = null;
    scroller.classList.remove('panning');
  }
  function toggleFull() {
    if (dialog.open) { closeFallback(); return; }
    if (document.fullscreenElement === root) { document.exitFullscreen(); return; }
    if (root.classList.contains('expanded')) { setExpanded(false); return; }
    if (matchMedia('(max-width: 719px)').matches || !root.requestFullscreen) openFallback();
    else root.requestFullscreen().catch(() => { if (!disposed) openFallback(); });
  }
  function setExpanded(on) {
    if (!on) closeReference();
    card.toggleAttribute('data-reference-host', on);
    cancelPointers(); root.classList.toggle('expanded', on);
    if (!clustered) (on ? frame : heading).append(legend);
    scroller.style.height = '';
    const name = on ? 'Exit full screen' : 'Full screen';
    full.setAttribute('aria-label', name); full.querySelector('path').setAttribute('d', on ? ICONS.exit : ICONS.enter);
    requestAnimationFrame(() => fit(!selected));
  }
  const onFullscreen = () => {
    if (!root.isConnected) { document.removeEventListener('fullscreenchange', onFullscreen); return; }
    setExpanded(document.fullscreenElement === root);
  };
  document.addEventListener('fullscreenchange', onFullscreen);
  root.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    if (closeReference()) { event.preventDefault(); return; }
    // Escape closes the details first, then leaves full screen.
    if (clustered && (selected || scope.parent)) { event.preventDefault(); up(); return; }
    if (!card.hidden) { event.preventDefault(); deselect(); return; }
    // A modal handles Escape through its cancel event and restores the original position.
    if (!dialog.open && root.classList.contains('expanded') && !document.fullscreenElement) { setExpanded(false); full.focus({ preventScroll: true }); }
  });
  const tools = append(node('div', 'exam-map-tools'), tool('Zoom out', ICONS.out, () => zoomAt(0.8)), tool('Zoom in', ICONS.in, () => zoomAt(1.25)), tool('Fit', ICONS.fit, () => fit()), full);
  if (askAvailable) {
    const ask = iconButton('Ask agent', 'sparkle', () => askTarget(null, 'open'));
    ask.classList.add('map-ask');
    tools.prepend(ask);
  }
  tools.setAttribute('role', 'group'); tools.setAttribute('aria-label', 'Map controls');
  const frame = node('div', 'exam-map-frame');
  // At reading size a phone can usually show just one of the two topic columns.
  const picker = node('select', 'exam-concept-picker');
  const reset = button('All topics', up, 'quiet cluster-reset');
  if (clustered) {
    picker.setAttribute('aria-label', 'Choose a concept');
    picker.append(new Option('Find concept', ''));
    for (const region of map.regions) {
      const group = node('optgroup');
      group.label = plainText(region.title);
      for (const item of ordered.filter(item => concepts.get(item.key).topic === region.topic)) {
        group.append(new Option(plainTitle(item.key), item.key));
      }
      picker.append(group);
    }
    picker.addEventListener('change', () => {
      scope = picker.value ? parentOf(picker.value) : tree;
      trail.length = 0;
      selected = center = null;
      if (picker.value) select(picker.value); else deselect(false);
    });
    reset.hidden = true;
    const field = append(node('div', 'exam-picker-field'), iconGlyph('search'), picker, iconGlyph('down'));
    frame.append(append(node('div', 'cluster-picker'), reset, field));
  } else if (map.regions.length > 1) {
    const jump = node('select', 'exam-map-jump');
    jump.setAttribute('aria-label', 'Jump to topic');
    jump.append(new Option('Go to topic', ''));
    jump.options[0].disabled = true;
    for (const region of map.regions) jump.append(new Option(plainText(region.title), region.topic));
    jump.addEventListener('change', () => {
      topicKey = jump.value;
      jump.selectedIndex = 0;
      deselect(false);
      fit(false);
      status.textContent = 'Showing ' + plainText(map.regions.find(item => item.topic === topicKey).title);
    });
    frame.append(jump);
  }
  const legend = append(node('div', 'exam-map-legend'), legendItem(false, 'builds on'), legendItem(true, 'easy to confuse'));
  let measured = 0, resizeFrame = 0;
  // A narrower reading pane can change the map's own aspect ratio.
  function resizeMap() {
    resizeFrame = 0;
    if (disposed || !scroller.isConnected) return;
    if (clustered) {
      if (scroller.clientWidth && scroller.clientHeight) fit(true, framing);
      return;
    }
    // The inline phone map follows the screen's width; its own height change is not a resize.
    if (phone.matches && !root.classList.contains('expanded') && scroller.clientWidth !== measured) { measured = scroller.clientWidth; fit(); return; }
    if (fitted) apply(); else fit();
  }
  const observer = new ResizeObserver(() => {
    if (!scroller.isConnected) { observer.disconnect(); return; }
    if (!fitted) resizeMap();
    else resizeFrame ||= requestAnimationFrame(resizeMap);
  });
  observer.observe(scroller);
  // Restore the camera before the first paint, including browser Back.
  resizeFrame = requestAnimationFrame(resizeMap);
  // Crossing the breakpoint switches between the fitted phone frame and the desktop frame.
  phone.addEventListener('change', () => { measured = 0; if (!root.classList.contains('expanded')) fit(); }, { signal });
  root.dispose = () => {
    cancelAnimationFrame(resizeFrame);
    closeReference(); closeFallback(); disposed = true; lifetime.abort(); observer.disconnect(); cancelPointers();
    document.removeEventListener('fullscreenchange', onFullscreen);
    if (document.fullscreenElement === root) document.exitFullscreen();
    dialog.remove();
  };
  scroller.append(svg);
  // The text alternative groups ideas and links by topic.
  const overview = node('div', 'exam-map-overview');
  overview.append(node('p', 'small', 'Topics and links'));
  for (const topic of clustered ? [] : topics) {
    const members = ordered.filter(item => concepts.get(item.key).topic === topic.key);
    if (!members.length) continue;
    const group = node('details', 'exam-map-topic');
    const crossing = exam.map.overview.links.filter(link => link.start === topic.key || link.end === topic.key).reduce((sum, link) => sum + link.count, 0);
    group.append(append(node('summary'), studyText('span', 'exam-map-topic-title', topic.title), node('span', 'small', `${members.length} idea${members.length === 1 ? '' : 's'}${crossing ? ` · ${crossing} link${crossing === 1 ? '' : 's'} to other topics` : ''}`)));
    const items = node('ul', 'exam-map-topic-list');
    for (const item of members) {
      const control = button('', () => select(item.key), 'quiet exam-map-item');
      control.append(studyText('span', '', concepts.get(item.key).title), node('span', 'small', conceptBadge(concepts.get(item.key))));
      control.setAttribute('aria-label', describe(item.key));
      items.append(append(node('li'), control));
    }
    group.append(items); overview.append(group);
  }
  // The key sits under the heading, where it never covers the map.
  if (!clustered) heading.append(legend);
  root.append(append(frame, scroller, tools), card, ...(clustered ? [] : [overview]), status);
  if (saved && leaves.has(saved.key)) {
    if (clustered) {
      trail.push(...saved.trail.filter(step => leaves.has(step.key) && leaves.has(step.center)));
      scope = parentOf(trail[0]?.center || saved.center || saved.key);
    }
    select(saved.key, { initial: true, anchor: saved.center });
    restoreDetails(saved.flags);
    if (!clustered) requestAnimationFrame(() => {
      if (disposed || selected !== saved.key) return;
      if (scroller.clientWidth === saved.width && scroller.clientHeight === saved.height) {
        Object.assign(view, saved.view);
        apply();
      }
    });
  } else if (conceptKey && position.has(conceptKey)) {
    if (clustered) scope = parentOf(conceptKey);
    select(conceptKey, { initial: true });
  } else if (clustered) redraw();
  return root;
}
