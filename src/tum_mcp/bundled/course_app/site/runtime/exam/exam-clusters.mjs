import { plainText, svgNode } from '../shell/dom.mjs';
import { concepts } from './exam-state.mjs';

// Keep dots stable when revisiting a group. Start the most connected concept at
// its centre, then gently draw neighbours together without overlapping dots.
function pack(members, edges, degree) {
  const size = members.length;
  const points = new Map(members.map(({ key }, i) => {
    const radius = Math.sqrt(i / size), angle = i * 2.4;
    return [key, { key, x: radius * Math.cos(angle), y: radius * Math.sin(angle) }];
  }));
  const dots = [...points.values()];
  const pairs = edges.map(({ start, end }) => [points.get(start), points.get(end)]);
  const gap = 1.48 / Math.sqrt(size);
  function separate(a, b, weight) {
    const dx = a.x - b.x, dy = a.y - b.y;
    const distance = Math.hypot(dx, dy) || 0.001;
    const pull = (gap - distance) / distance;
    const force = pull * (pull > 0 ? 0.45 : weight);
    a.x += dx * force; a.y += dy * force;
    b.x -= dx * force; b.y -= dy * force;
  }
  // Large groups keep the initial sunflower packing rather than paying a quadratic cost.
  if (size <= 80) for (let step = 0; step < 60; step++) {
    for (const [a, b] of pairs) separate(a, b, 0.12 * (1 - step / 60));
    for (const [i, a] of dots.entries()) {
      a.x *= .985; a.y *= .985;
      for (let j = 0; j < i; j++) separate(a, dots[j], 0);
    }
  }
  const scale = Math.max(.4, ...dots.map(dot => Math.hypot(dot.x, dot.y)));
  for (const dot of dots) {
    dot.x /= scale; dot.y /= scale;
    dot.r = 3.1 + Math.min(3, degree(dot.key) * .6);
  }
  return dots;
}

function wrap(title, width, font) {
  const rows = [];
  let row = '';
  for (const word of title.split(/\s+/)) {
    const next = row + word;
    if (row && font.measureText(next).width > width) { rows.push(row); row = ''; }
    for (const char of word) {
      if (font.measureText(row + char).width > width) { rows.push(row); row = ''; }
      row += char;
    }
    row += ' ';
  }
  rows.push(row.trim());
  return rows;
}

function caption(group, text, y, width, font, line = 16) {
  const rows = wrap(text, width, font);
  const title = svgNode('text', { 'text-anchor': 'middle', class: 'cluster-name' });
  rows.forEach((value, i) => {
    const part = svgNode('tspan', { x: 0, y: y + line * i });
    part.textContent = value.trim(); title.append(part);
  });
  group.append(title);
}

export function clusterDiagram(svg, map, links, select, describe, zoomBranch) {
  const font = document.createElement('canvas').getContext('2d');
  font.font = '600 14px "Atkinson Hyperlegible Next", sans-serif';
  const degree = key => links.get(key).length;
  const tone = key => map.regions.findIndex(region => region.topic === concepts.get(key).topic) % 8;
  const layouts = new WeakMap();
  function groupLayout(scope) {
    if (!layouts.has(scope)) layouts.set(scope, scope.children.map((branch, index) => {
      const members = (branch.key ? [branch.key] : branch.members).map(key => ({ key }));
      const keys = new Set(members.map(n => n.key));
      const edges = map.edges.filter(e => keys.has(e.start) && keys.has(e.end));
      return { title: plainText(branch.title), key: branch.key, tone: scope.parent ? index % 8 : tone(members[0].key), dots: pack(members, edges, degree) };
    }));
    return layouts.get(scope);
  }
  const nodes = svgNode('g', { class: 'cluster-nodes' });
  const paths = svgNode('g', { class: 'cluster-links', 'aria-hidden': 'true' });
  svg.append(paths, nodes);
  function target(key, x, y, label, color, name, branch) {
    const g = svgNode('g', { transform: `translate(${x} ${y})`, class: name, 'data-tone': color, tabindex: 0, role: 'button', 'aria-label': label });
    if (key) g.dataset.concept = key; else g.dataset.branch = branch;
    const activate = () => key ? select(key) : zoomBranch(branch);
    g.addEventListener('click', activate);
    g.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); activate(); }
    });
    nodes.append(g);
    return g;
  }
  function overview(scope, narrow, short) {
    const groups = groupLayout(scope);
    const count = groups.length;
    const cols = Math.min(count, (narrow || count === 4) ? 2 : Math.max(3, Math.ceil(Math.sqrt(count))));
    const w = narrow ? 174 : 194;
    const compact = narrow && count >= 7;
    const gap = count === 4 ? 170 : narrow ? (compact ? 96 : 116) : 156;
    const points = new Map(), slots = [];
    let height = 0, y = 0;
    // Stagger the clusters, measuring the longest title on each row before
    // placing the next. Keep both the visible labels and their hit areas clear.
    for (let row = 0; slots.length < count; row++) {
      const n = Math.min(count - slots.length, count === 4 || (compact && short) ? 2 : Math.max(1, cols - row % 2));
      const items = groups.slice(slots.length, slots.length + n).map(group => {
        const radius = group.key ? 11 : Math.min(narrow ? (compact ? (short ? 25 : 32) : 37) : 53,
          12 + Math.sqrt(group.dots.length) * (narrow ? 7 : 9));
        const lines = wrap(group.title, w - 12, font).length;
        return { radius, bottom: radius + 14 + lines * 16 };
      });
      const top = Math.max(...items.map(item => item.radius)) + 12;
      y = Math.max(row ? y + gap : 0, height + top);
      for (const [j, item] of items.entries()) {
        slots.push({ ...item, x: w * ((cols - n) / 2 + j + .5), y });
        height = Math.max(height, y + item.bottom + 5);
      }
    }
    for (const [i, group] of groups.entries()) {
      const { x, y, radius, bottom } = slots[i];
      const label = group.key ? describe(group.key) : group.title + ', ' + group.dots.length + ' concepts';
      const g = target(group.key, x, y, label, group.tone, 'exam-cluster', i);
      g.append(svgNode('rect', { x: -w / 2 + 6, y: -radius - 7, width: w - 12, height: bottom + radius + 10, rx: 14, class: 'cluster-hit' }));
      g.append(svgNode('circle', { r: radius + 8, class: 'cluster-halo' }));
      for (const dot of group.dots) {
        const cx = dot.x * radius, cy = dot.y * radius;
        points.set(dot.key, { x: x + cx, y: y + cy, tone: group.tone });
        const circle = svgNode('circle', { cx, cy, r: group.key ? 7 : dot.r, 'data-dot': dot.key });
        const hint = svgNode('title'); hint.textContent = plainText(concepts.get(dot.key).title);
        circle.append(hint); g.append(circle);
      }
      caption(g, group.title, radius + 23, w - 12, font);
    }
    for (const edge of map.edges) {
      const a = points.get(edge.start), b = points.get(edge.end);
      if (!a || !b) continue;
      const path = svgNode('path', { d: `M${a.x} ${a.y}L${b.x} ${b.y}`, 'data-tone': a.tone, class: edge.kind, 'data-edge': '', 'data-start': edge.start, 'data-end': edge.end });
      paths.append(path);
    }
    return { width: w * cols, height: height + 7 };
  }
  // Each relationship is relative to the centre.
  function focus(key, narrow) {
    const list = links.get(key);
    const width = narrow ? 344 : 522;
    const cx = width / 2;
    const neighbors = [];
    function measure(id, main = false) {
      const w = main ? 178 : narrow ? 150 : 188;
      const title = plainText(concepts.get(id).title);
      const rows = wrap(title, w - 14, font).length;
      return { w, title, rows, h: Math.max(52, rows * 16 + (main ? 24 : 38)) };
    }
    const center = measure(key, true);
    // Expand above and below the centre in pairs, keeping entire labels
    // inside the canvas even if the course uses long names.
    const gap = narrow ? 28 : 40;
    const half = Math.ceil(list.length / 2);
    function branch(items, direction) {
      let distance = center.h / 2;
      for (let i = 0; i < items.length; i += 2) {
        const pair = items.slice(i, i + 2);
        const h = Math.max(...pair.map(item => measure(item.other).h));
        distance += gap + h / 2;
        pair.forEach((item, index) => {
          const side = pair.length === 1 ? 0 : (index ? 1 : -1);
          neighbors.push({ item, dx: side * width / 4, dy: direction * distance });
        });
        distance += h / 2;
      }
      return distance + 16;
    }
    const cy = branch(list.slice(0, half), -1);
    const height = cy + branch(list.slice(half), 1);
    function box(id, x, y, relation) {
      const current = !relation, { w, title, rows, h } = measure(id, current);
      const g = target(id, x, y, describe(id), tone(id), current ? 'cluster-focus selected' : 'cluster-focus');
      g.append(svgNode('rect', { x: -w / 2, y: -h / 2, width: w, height: h, rx: 12 }));
      if (relation) {
        const note = svgNode('text', { class: 'cluster-kind', y: -h / 2 + 19, 'text-anchor': 'middle' });
        note.textContent = relation; g.append(note);
      }
      caption(g, title, (current ? 5 : 15) - (rows - 1) * 8, w - 14, font);
    }
    neighbors.forEach(({ item: link, dx, dy }) => {
      const x = cx + dx, y = cy + dy;
      const label = link.kind === 'contrasts' ? 'Compare with' : link.kind === 'derives'
        ? (link.out ? 'Leads to' : 'Derived from') : (link.out ? 'Needed for' : 'Builds on');
      paths.append(svgNode('path', { d: `M${cx} ${cy}L${x} ${y}`, 'data-tone': tone(key), class: link.kind }));
      box(link.other, x, y, label);
    });
    box(key, cx, cy);
    return { width, height };
  }
  return (scope, key, narrow, short) => {
    nodes.replaceChildren(); paths.replaceChildren();
    return key ? focus(key, narrow) : overview(scope, narrow, short);
  };
}

// A tile previews the same concepts and links as the full diagram.
export function previewCluster(keys, graph) {
  const members = new Set(keys);
  const edges = graph.edges.filter(edge => members.has(edge.start) && members.has(edge.end));
  const svg = svgNode('svg', { viewBox: '-40 -25 80 50', class: 'exam-spark', 'aria-hidden': 'true' });
  const degree = key => edges.filter(edge => edge.start === key || edge.end === key).length;
  const dots = pack(keys.map(key => ({ key })), edges, degree);
  // Centre the visible ink, including groups where all the nodes sit to one side.
  const extent = axis => dots.map(dot => dot[axis]);
  const middle = axis => (Math.max(...extent(axis)) + Math.min(...extent(axis))) / 2;
  const x = middle('x'), y = middle('y');
  const byKey = new Map(dots.map(dot => [dot.key, { x: (dot.x - x) * 32, y: (dot.y - y) * 20 }]));
  for (const { start, end } of edges) {
    const a = byKey.get(start), b = byKey.get(end);
    svg.append(svgNode('line', { x1: a.x, y1: a.y, x2: b.x, y2: b.y }));
  }
  for (const dot of dots) {
    const { x, y } = byKey.get(dot.key);
    svg.append(svgNode('circle', { cx: x, cy: y, r: dot.r * .72 }));
  }
  return svg;
}
