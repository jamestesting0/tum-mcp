// Geometry for `diagram` blocks. The author places each node in a lattice cell (row, col); this
// module sizes nodes from their labels, spaces rows and columns from their widest member, bends
// edges around nodes, separates two-way pairs, draws self-loops, and places every edge label
// where it touches no node, line or other label. The drawing is cropped to what it shows.
import { plainText, studyText, svgNode, measureTextWidth } from '../shell/dom.mjs';

export const SIZES = { circle: 18, box: 16, label: 14 };
const LINE = 20, PAD = 12;
// Spacing steps tried from roomy to tight until the drawing fits the reading column.
const STEPS = [{ gap: 56, wrap: 176 }, { gap: 44, wrap: 150 }, { gap: 32, wrap: 128 }, { gap: 22, wrap: 108 }];

export function textWidth(text, size) {
  return measureTextWidth(text, size, 500) || text.length * size * 0.56;
}

const hasMath = text => /\\\(.+?\\\)/s.test(text);

const MATH_METRICS_LIMIT = 1000;
const mathMetricsCache = new Map();
let mathFontsHooked = false, rootFontSize = '';
document.fonts?.addEventListener?.('loadingdone', () => { mathMetricsCache.clear(); rootFontSize = ''; });
addEventListener('resize', () => { rootFontSize = ''; });
function ensureMathFontHook() {
  if (!mathFontsHooked && document.fonts?.status === 'loading') {
    mathFontsHooked = true;
    document.fonts.ready.then(() => { mathFontsHooked = false; mathMetricsCache.clear(); rootFontSize = ''; });
  }
}
function currentRem() {
  return rootFontSize || (rootFontSize = getComputedStyle(document.documentElement).fontSize || '16px');
}
function cacheMathMetric(key, value) {
  if (mathMetricsCache.size >= MATH_METRICS_LIMIT) mathMetricsCache.delete(mathMetricsCache.keys().next().value);
  mathMetricsCache.set(key, value);
}
function premeasureMath(pairs, rem) {
  ensureMathFontHook();
  const missing = new Map();
  for (const [text, size] of pairs) {
    if (!text || !hasMath(text)) continue;
    const key = `${rem}:${size}:${text}`;
    if (!mathMetricsCache.has(key) && !missing.has(key)) missing.set(key, [text, size]);
  }
  if (!missing.size) return;
  const container = document.createElement('div');
  container.className = 'graph-measure';
  container.style.cssText = 'top:0;left:0;display:flex;flex-direction:column;align-items:flex-start;';
  const samples = [];
  for (const [key, [text, size]] of missing) {
    const sample = studyText('span', 'graph-math-text', text);
    sample.style.fontSize = `${size}px`;
    container.append(sample);
    samples.push([key, sample]);
  }
  document.body.append(container);
  for (const [key, sample] of samples) {
    const { width, height } = sample.getBoundingClientRect();
    cacheMathMetric(key, { width: Math.ceil(width) + 2, height: Math.ceil(height) + 2 });
  }
  container.remove();
}

function labelMetrics(rem = null) {
  return (text, size) => {
    if (!hasMath(text)) return { width: textWidth(text, size), height: LINE };
    const unitRem = rem || currentRem();
    const key = `${unitRem}:${size}:${text}`;
    if (!mathMetricsCache.has(key)) premeasureMath([[text, size]], unitRem);
    return mathMetricsCache.get(key);
  };
}
const sharedLabelSize = labelMetrics();

// A box label wraps at word boundaries into at most two lines.
function wrap(text, size, limit = 176) {
  if (textWidth(text, size) <= limit) return [text];
  const words = text.split(/\s+/);
  let best = [text];
  for (let cut = 1; cut < words.length; cut++) {
    const lines = [words.slice(0, cut).join(' '), words.slice(cut).join(' ')];
    const widest = Math.max(...lines.map(line => textWidth(line, size)));
    if (best.length === 1 || widest < Math.max(...best.map(line => textWidth(line, size)))) best = lines;
  }
  return best;
}

function measure(item, limit, labelSize) {
  // A node that shows a value (g, h, f, a domain) is a box with the value on a line under its
  // name, sized for the widest value any step writes, so steps never move the drawing.
  if (item.values?.length) {
    const lines = hasMath(item.label) ? [item.label] : wrap(item.label, SIZES.box, limit);
    const named = hasMath(item.label) ? labelSize(item.label, SIZES.box) : { width: Math.max(...lines.map(line => textWidth(line, SIZES.box))), height: lines.length * LINE };
    const sizes = item.values.map(value => labelSize(value, SIZES.label));
    const valueHeight = Math.max(LINE, ...sizes.map(size => size.height));
    return { shape: 'box', lines, nameHeight: named.height, valueHeight,
      w: Math.max(96, Math.ceil(named.width) + 32, ...sizes.map(size => Math.ceil(size.width) + 24)),
      h: Math.ceil(named.height + valueHeight + 24) };
  }
  if (hasMath(item.label)) {
    const { width, height } = labelSize(item.label, item.shape === 'box' ? SIZES.box : SIZES.circle);
    if (item.shape === 'box') return { lines: [item.label], w: Math.max(96, width + 32), h: Math.max(44, height + 16) };
    const r = Math.max(24, Math.ceil(Math.hypot(width, height) / 2) + 8);
    return { lines: [item.label], w: 2 * r, h: 2 * r, r };
  }
  if (item.shape === 'box') {
    const lines = wrap(item.label, SIZES.box, limit), widest = Math.max(...lines.map(line => textWidth(line, SIZES.box)));
    return { lines, w: Math.max(96, Math.ceil(widest) + 32), h: lines.length > 1 ? 64 : 44 };
  }
  const r = Math.max(24, Math.ceil(textWidth(item.label, SIZES.circle) / 2) + 12);
  return { lines: [item.label], w: 2 * r, h: 2 * r, r };
}

const centre = n => [n.x, n.y];
function rim(n, toward) {
  const dx = toward[0] - n.x, dy = toward[1] - n.y, length = Math.hypot(dx, dy) || 1, ux = dx / length, uy = dy / length;
  const t = n.r ?? Math.min(n.w / 2 / (Math.abs(ux) || 1e-9), n.h / 2 / (Math.abs(uy) || 1e-9));
  return [n.x + ux * (t + 1), n.y + uy * (t + 1)];
}
const quad = (a, c, b, t) => [(1 - t) ** 2 * a[0] + 2 * (1 - t) * t * c[0] + t * t * b[0], (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * c[1] + t * t * b[1]];
const cubic = (a, c1, c2, b, t) => [0, 1].map(i => (1 - t) ** 3 * a[i] + 3 * (1 - t) ** 2 * t * c1[i] + 3 * (1 - t) * t * t * c2[i] + t ** 3 * b[i]);
const boxOf = (n, pad = 0) => ({ l: n.x - n.w / 2 - pad, r: n.x + n.w / 2 + pad, t: n.y - n.h / 2 - pad, b: n.y + n.h / 2 + pad });
const inside = (p, box) => p[0] > box.l && p[0] < box.r && p[1] > box.t && p[1] < box.b;
const overlaps = (a, b) => a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b;
const grow = (box, by) => ({ l: box.l - by, r: box.r + by, t: box.t - by, b: box.b + by });
function crosses(p, q, r, s) {
  const turn = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  // A sample landing exactly on the other line still counts, as symmetric layouts often do.
  return turn(p, q, r) * turn(p, q, s) < 0 && turn(r, s, p) * turn(r, s, q) <= 0;
}
function segmentHits(a, b, box) {
  let t0 = 0, t1 = 1; const dx = b[0] - a[0], dy = b[1] - a[1];
  for (const [p, q] of [[-dx, a[0] - box.l], [dx, box.r - a[0]], [-dy, a[1] - box.t], [dy, box.b - a[1]]]) {
    if (p === 0) { if (q < 0) return false; continue; }
    const t = q / p; if (p < 0) { if (t > t1) return false; if (t > t0) t0 = t; } else { if (t < t0) return false; if (t < t1) t1 = t; }
  }
  return t0 < t1;
}

// The roomiest layout that fits `maxWidth`, or the tightest one when none does.
// A label that finds no free spot first gets more room between rows.
export function layoutGraph(block, maxWidth = Infinity, labelSize = labelMetrics()) {
  let laid = null;
  for (const step of STEPS) {
    for (let extra = 0; extra <= 72; extra += 24) {
      laid = layoutWith(block, { ...step, extra }, labelSize);
      if (!laid.edges.some(edge => edge.labelBox?.onLine)) break;
    }
    if (laid.width <= maxWidth) break;
  }
  return laid;
}

function layoutWith(block, { gap: GAP, wrap: limit, extra }, labelSize) {
  const nodes = block.nodes.map(item => ({ ...item, ...measure(item, limit, labelSize) }));
  const byKey = new Map(nodes.map(item => [item.key, item]));
  if (block.layout === 'tree') placeTree(nodes, block.edges, byKey, GAP, GAP + extra);
  else placeLattice(nodes, block.edges, byKey, GAP, extra, labelSize);
  return routeAndLabel(block, nodes, byKey, labelSize);
}

// A tree keeps the lecture's shape: one level per depth, children left to right in the order
// their edges are given, each subtree packed against its left neighbour at every level and
// each parent centred over its children.
function placeTree(nodes, edges, byKey, gap, vgap) {
  const children = new Map(nodes.map(item => [item.key, []]));
  const parent = new Set(edges.map(edge => edge.end));
  for (const edge of edges) children.get(edge.start).push(edge.end);
  const root = nodes.find(item => !parent.has(item.key)).key;
  const depth = new Map([[root, 0]]), order = [root];
  for (let index = 0; index < order.length; index++) for (const child of children.get(order[index])) { depth.set(child, depth.get(order[index]) + 1); order.push(child); }
  // Each subtree returns its nodes' offsets from its root and its left and right edge per level.
  const shape = key => {
    const own = byKey.get(key), half = own.w / 2;
    const kids = children.get(key).map(shape);
    if (!kids.length) return { offsets: new Map([[key, 0]]), contour: [[-half, half]] };
    const offsets = new Map(), contour = [], starts = [];
    for (const kid of kids) {
      const shift = contour.length ? Math.max(...kid.contour.slice(0, contour.length).map(([left], level) => contour[level][1] + gap - left)) : 0;
      starts.push(shift);
      for (const [member, x] of kid.offsets) offsets.set(member, x + shift);
      kid.contour.forEach(([left, right], level) => {
        contour[level] = contour[level] ? [Math.min(contour[level][0], left + shift), Math.max(contour[level][1], right + shift)] : [left + shift, right + shift];
      });
    }
    const centre = (starts[0] + starts.at(-1)) / 2;
    for (const [member, x] of offsets) offsets.set(member, x - centre);
    offsets.set(key, 0);
    return { offsets, contour: [[-half, half], ...contour.map(([left, right]) => [left - centre, right - centre])] };
  };
  const { offsets } = shape(root);
  const levels = Math.max(...depth.values()) + 1;
  const rowH = Array.from({ length: levels }, (_, level) => Math.max(0, ...nodes.filter(item => depth.get(item.key) === level).map(item => item.h)));
  const ys = [];
  rowH.forEach((h, level) => ys.push(level ? ys[level - 1] + rowH[level - 1] / 2 + vgap + h / 2 : h / 2));
  for (const item of nodes) { item.x = offsets.get(item.key); item.y = ys[depth.get(item.key)]; }
}

function placeLattice(nodes, edges, byKey, GAP, extra, labelSize) {
  const block = { edges };
  const cols = Math.max(...nodes.map(item => item.col)) + 1, rows = Math.max(...nodes.map(item => item.row)) + 1;
  const colW = Array.from({ length: cols }, (_, c) => Math.max(0, ...nodes.filter(item => item.col === c).map(item => item.w)));
  const rowH = Array.from({ length: rows }, (_, r) => Math.max(0, ...nodes.filter(item => item.row === r).map(item => item.h)));
  // A worded edge between neighbouring columns of one row widens that gap to fit its label.
  const hgap = Array.from({ length: cols }, () => GAP), vgap = Array.from({ length: rows }, () => GAP + extra);
  for (const edge of block.edges) {
    const a = byKey.get(edge.start), b = byKey.get(edge.end);
    if (!edge.label || a === b) continue;
    const { width, height } = labelSize(edge.label, SIZES.label);
    if (a.row === b.row && Math.abs(a.col - b.col) === 1) hgap[Math.min(a.col, b.col)] = Math.max(hgap[Math.min(a.col, b.col)], width + 28);
    if (a.col === b.col && Math.abs(a.row - b.row) === 1) vgap[Math.min(a.row, b.row)] = Math.max(vgap[Math.min(a.row, b.row)], height + 28);
  }
  const xs = [], ys = [];
  colW.forEach((w, c) => xs.push(c ? xs[c - 1] + colW[c - 1] / 2 + hgap[c - 1] + w / 2 : w / 2));
  rowH.forEach((h, r) => ys.push(r ? ys[r - 1] + rowH[r - 1] / 2 + vgap[r - 1] + h / 2 : h / 2));
  for (const item of nodes) { item.x = xs[item.col]; item.y = ys[item.row]; }
}

function routeAndLabel(block, nodes, byKey, labelSize) {
  const pairs = new Set(block.edges.map(edge => `${edge.start}>${edge.end}`));
  const chords = block.edges.filter(edge => edge.start !== edge.end).map(edge => [byKey.get(edge.start), byKey.get(edge.end)]);
  // 1. Route: straight when the centre line is clear; otherwise a curve around the blocking nodes.
  const routes = block.edges.map(edge => {
    const a = byKey.get(edge.start), b = byKey.get(edge.end), result = { ...edge, key: `${edge.start}--${edge.end}`, a, b };
    if (a === b) return { ...result, ...selfLoop(a, nodes, block.edges) };
    const others = nodes.filter(item => item !== a && item !== b).map(item => boxOf(item, 8));
    const two = edge.directed && pairs.has(`${edge.end}>${edge.start}`);
    const length = Math.hypot(b.x - a.x, b.y - a.y) || 1, nx = -(b.y - a.y) / length, ny = (b.x - a.x) / length;
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2, ends = [[a.x, a.y], [b.x, b.y]];
    const clear = c => { for (let t = 0.04; t < 0.97; t += 0.02) { const p = c ? quad(ends[0], c, ends[1], t) : [a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t]; if (others.some(box => inside(p, box))) return false; } return true; };
    const crossings = c => {
      const points = Array.from({ length: 25 }, (_, i) => quad(ends[0], c, ends[1], i / 24));
      return chords.filter(([p, q]) => ![p, q].some(n => n === a || n === b))
        .reduce((sum, [p, q]) => sum + points.slice(1).filter((point, i) => crosses(points[i], point, [p.x, p.y], [q.x, q.y])).length, 0);
    };
    // The two arrows of a two-way pair bow apart, each to its own right, so each keeps its label.
    // A tree's edges run straight from a parent's bottom to a child's top, between level bands
    // no box can occupy, so they never need to bend.
    if (block.layout === 'tree') return { ...result, ctrl: null, bowed: false };
    const bowed = two && clear([mx + nx * 26, my + ny * 26]);
    let ctrl = bowed ? [mx + nx * 26, my + ny * 26] : null;
    if (!ctrl && (two || !clear(null))) {
      // A blocked edge bends around the nodes in its way, to the side where it crosses fewest edges.
      let best = null;
      for (const offset of two ? [56, 84, 120, 160] : [56, -56, 84, -84, 120, -120, 160, -160]) {
        const c = [mx + nx * offset, my + ny * offset];
        if (!clear(c)) continue;
        const cost = crossings(c);
        if (!best || cost < best.cost) best = { c, cost };
        if (!cost) break;
      }
      ctrl = best?.c || [mx + nx * 56, my + ny * 56];
    }
    return { ...result, ctrl, bowed };
  });
  // 2. Attach: a box takes each edge on the side that faces it, spread along that side when
  //    several edges share it, so lines meet sides rather than corners; a circle takes it on its rim.
  const sideOf = (n, toward) => {
    const dx = toward[0] - n.x, dy = toward[1] - n.y;
    return Math.abs(dx) / n.w > Math.abs(dy) / n.h ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'bottom' : 'top');
  };
  const slots = new Map();
  for (const route of routes.filter(item => !item.loop)) for (const [n, other, end] of [[route.a, route.b, 'start'], [route.b, route.a, 'end']]) {
    if (n.r) continue;
    // A bowed pair leaves through the sides that face each other, each arrow on its own half.
    const toward = route.ctrl || [other.x, other.y];
    const side = block.layout === 'tree' ? (end === 'start' ? 'bottom' : 'top') : sideOf(n, route.bowed ? [other.x, other.y] : toward);
    const key = `${n.key}:${side}`, along = side === 'top' || side === 'bottom' ? toward[0] : toward[1];
    (slots.get(key) || slots.set(key, []).get(key)).push({ route, end, along, side, n });
  }
  for (const list of slots.values()) {
    list.sort((p, q) => p.along - q.along);
    const n = list[0].n, horizontal = list[0].side === 'top' || list[0].side === 'bottom', span = (horizontal ? n.w : n.h) - 24, step = Math.min(22, span / Math.max(1, list.length - 1));
    list.forEach((slot, index) => {
      const offset = (index - (list.length - 1) / 2) * step;
      const point = horizontal ? [n.x + offset, n.y + (slot.side === 'top' ? -1 : 1) * (n.h / 2 + 1)] : [n.x + (slot.side === 'left' ? -1 : 1) * (n.w / 2 + 1), n.y + offset];
      slot.route[slot.end === 'start' ? 'startPoint' : 'endPoint'] = point;
    });
  }
  const edges = routes.map(route => {
    const { a, b, ctrl, bowed, ...edge } = route;
    if (route.loop) return edge;
    const start = route.startPoint || rim(a, ctrl || [b.x, b.y]);
    const end = route.endPoint || rim(b, ctrl || [a.x, a.y]);
    delete edge.startPoint; delete edge.endPoint;
    const points = ctrl ? Array.from({ length: 25 }, (_, i) => quad(start, ctrl, end, i / 24)) : [start, end];
    // The side a curve bows to; its label sits on the outside of the bow.
    const bend = ctrl ? Math.sign(-(end[1] - start[1]) * (ctrl[0] - (start[0] + end[0]) / 2) + (end[0] - start[0]) * (ctrl[1] - (start[1] + end[1]) / 2)) : 0;
    return { ...edge, path: ctrl ? `M${start} Q${ctrl} ${end}` : `M${start} L${end}`, points, tip: end, from: ctrl || start, bend };
  });
  placeLabels(nodes, edges, labelSize);
  return { nodes, edges, ...crop(nodes, edges) };
}

// A self-loop leaves and re-enters the side of its node that the fewest edges use.
function selfLoop(n, nodes, allEdges) {
  const sides = [[0, -1], [1, 0], [0, 1], [-1, 0]];
  const used = side => allEdges.filter(edge => edge.start !== edge.end && (edge.start === n.key || edge.end === n.key)).map(edge => {
    const other = nodes.find(item => item.key === (edge.start === n.key ? edge.end : edge.start));
    const dx = other.x - n.x, dy = other.y - n.y, length = Math.hypot(dx, dy) || 1;
    return (dx * side[0] + dy * side[1]) / length;
  }).reduce((sum, value) => sum + Math.max(0, value), 0) + nodes.filter(item => item !== n && inside([n.x + side[0] * (n.w / 2 + 40), n.y + side[1] * (n.h / 2 + 40)], boxOf(item, 30))).length * 5;
  const [sx, sy] = sides.reduce((best, side) => used(side) < used(best) - 1e-6 ? side : best);
  const px = -sy, py = sx, reach = (sx ? n.w : n.h) / 2;
  const spread = n.r ? n.r * 0.7 : Math.min(18, (sx ? n.h : n.w) / 3);
  const start = [n.x + sx * reach + px * spread, n.y + sy * reach + py * spread];
  const end = [n.x + sx * reach - px * spread, n.y + sy * reach - py * spread];
  if (n.r) { // on a circle, start and end sit on the rim
    for (const point of [start, end]) { const dx = point[0] - n.x, dy = point[1] - n.y, length = Math.hypot(dx, dy); point[0] = n.x + dx / length * (n.r + 1); point[1] = n.y + dy / length * (n.r + 1); }
  }
  const out = Math.max(48, (n.r || 24) * 1.9), wide = (n.r ? n.r * 0.9 : 20), c1 = [start[0] + sx * out + px * wide, start[1] + sy * out + py * wide], c2 = [end[0] + sx * out - px * wide, end[1] + sy * out - py * wide];
  const points = Array.from({ length: 25 }, (_, i) => cubic(start, c1, c2, end, i / 24));
  return { path: `M${start} C${c1} ${c2} ${end}`, points, tip: end, from: c2, loop: [sx, sy] };
}

// Each label tries spots beside its own line, nearest the middle first, and takes the first
// that is clear of every node, every line (its own included) and every earlier label.
function placeLabels(nodes, edges, labelSize) {
  const placed = [], blocks = nodes.map(item => boxOf(item, 4));
  const cx = nodes.reduce((sum, item) => sum + item.x, 0) / nodes.length, cy = nodes.reduce((sum, item) => sum + item.y, 0) / nodes.length;
  const segments = edges.flatMap(edge => edge.points.slice(1).map((p, i) => [edge.points[i], p]));
  const free = box => !blocks.some(other => overlaps(box, other)) && !placed.some(other => overlaps(grow(box, 6), other)) && !segments.some(([a, b]) => segmentHits(a, b, box));
  for (const edge of edges.filter(item => item.label)) {
    const { width, height: h } = labelSize(edge.label, SIZES.label);
    const w = width + 8, pts = edge.points;
    let chosen = null;
    const at = (t, side, d) => {
      const i = Math.min(pts.length - 2, Math.floor(t * (pts.length - 1))), a = pts[i], b = pts[i + 1];
      const dx = b[0] - a[0], dy = b[1] - a[1], length = Math.hypot(dx, dy) || 1;
      let nx = -dy / length * side, ny = dx / length * side;
      if (edge.loop) { nx = edge.loop[0]; ny = edge.loop[1]; }
      const p = edge.loop ? pts[12] : [a[0] + dx * ((t * (pts.length - 1)) % 1), a[1] + dy * ((t * (pts.length - 1)) % 1)];
      const reach = Math.abs(nx) * w / 2 + Math.abs(ny) * h / 2 + d;
      const cx = p[0] + nx * reach, cy = p[1] + ny * reach;
      return { l: cx - w / 2, r: cx + w / 2, t: cy - h / 2, b: cy + h / 2, cx, cy };
    };
    // Prefer the side of the line that faces away from the drawing's middle, so labels sit
    // outside a ring or a pair of curves rather than inside it.
    const mid = pts[Math.floor(pts.length / 2)] || pts[0], [a0, b0] = [pts[0], pts.at(-1)];
    const dx0 = b0[0] - a0[0], dy0 = b0[1] - a0[1], outward = (-dy0) * (mid[0] - cx) + dx0 * (mid[1] - cy);
    const firstSide = edge.bend || (Math.abs(outward) < 1 ? ((dx0 >= 0) ? -1 : 1) : outward > 0 ? 1 : -1);
    search: for (const side of [firstSide, -firstSide]) for (const d of [6, 12, 20, 32]) for (const t of edge.loop ? [0.5] : [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74]) {
      const box = at(t, side, d);
      if (free(box)) { chosen = box; break search; }
    }
    chosen ||= { ...at(0.5, firstSide, 6), onLine: true };
    placed.push(chosen); edge.labelBox = chosen;
  }
}

function crop(nodes, edges) {
  const xs = [], ys = [];
  for (const item of nodes) { xs.push(item.x - item.w / 2, item.x + item.w / 2); ys.push(item.y - item.h / 2, item.y + item.h / 2); }
  for (const edge of edges) {
    for (const p of edge.points) { xs.push(p[0]); ys.push(p[1]); }
    if (edge.labelBox) { xs.push(edge.labelBox.l, edge.labelBox.r); ys.push(edge.labelBox.t, edge.labelBox.b); }
  }
  const left = Math.min(...xs) - PAD, top = Math.min(...ys) - PAD;
  return { left, top, width: Math.max(...xs) + PAD - left, height: Math.max(...ys) + PAD - top };
}

function arrow([x, y], [fx, fy]) {
  const dx = x - fx, dy = y - fy, length = Math.hypot(dx, dy) || 1, ux = dx / length, uy = dy / length;
  return `M${x - 10 * ux + 5 * uy},${y - 10 * uy - 5 * ux} L${x},${y} L${x - 10 * ux - 5 * uy},${y - 10 * uy + 5 * ux}`;
}

// The drawing at its natural size: 1 unit = 1 CSS pixel.
export function drawGraph(block, label = '', values = {}) {
  const maths = [...block.nodes, ...block.edges].map(item => item.label || '').filter(hasMath);
  const name = [label, ...new Set(maths.map(plainText))].filter(Boolean).join('. ');
  const graph = svgNode('svg', { class: 'graph', role: 'img', 'aria-label': name });
  const groups = new Map();
  const draw = () => {
    // The reading column is about 600 px wide; on a phone it is the viewport less its margins.
    rootFontSize = getComputedStyle(document.documentElement).fontSize || '16px';
    const sized = { ...block, nodes: block.nodes.map(item => ({ ...item, values: values[item.key] })) };
    const mathPairs = [];
    for (const item of sized.nodes) {
      if (item.values?.length) {
        if (hasMath(item.label)) mathPairs.push([item.label, SIZES.box]);
        for (const v of item.values) if (hasMath(v)) mathPairs.push([v, SIZES.label]);
      } else if (hasMath(item.label)) {
        mathPairs.push([item.label, item.shape === 'box' ? SIZES.box : SIZES.circle]);
      }
    }
    for (const edge of sized.edges) if (edge.label && hasMath(edge.label)) mathPairs.push([edge.label, SIZES.label]);
    premeasureMath(mathPairs, rootFontSize);
    const labelSize = labelMetrics(rootFontSize);
    const laid = layoutGraph(sized, Math.min(620, (globalThis.innerWidth || 1280) - 72), labelSize);
    const smallest = Math.min(
      ...sized.nodes.map(item => item.values?.length || item.shape === 'box' ? SIZES.box : SIZES.circle),
      ...(sized.nodes.some(item => item.values?.length) || sized.edges.some(item => item.label) ? [SIZES.label] : [])
    );
    paintGraph(graph, groups, laid, labelSize, smallest);
    // A walkthrough re-applies its current step after a redraw (fonts loaded, resize).
    graph.dispatchEvent(new Event('graphdraw'));
    return laid;
  };
  const laid = draw();
  requestAnimationFrame(() => {
    const region = graph.closest('.graph-region'), reading = graph.closest('.reading');
    if (!region || !reading) return;
    // A diagram drawn in a card widens the whole card, so the drawing stays centred inside
    // its border, caption and state rows instead of spilling out of one side.
    const box = region.closest('.surface') ?? region;
    const layout = reading.parentElement;
    const fit = () => {
      box.style.width = ''; box.style.marginLeft = ''; box.style.marginRight = '';
      graph.style.minWidth = `${Math.ceil(Number(graph.dataset.naturalWidth) * 12 / (innerWidth < 1200 ? SIZES.label : Number(graph.dataset.smallestText)))}px`;
      if (innerWidth < 1200) return;
      const column = box.getBoundingClientRect(), area = layout.getBoundingClientRect();
      // A hidden diagram (an unopened example tab) has no width to fit; it fits when shown.
      if (!column.width) return;
      const inset = column.width - region.getBoundingClientRect().width;
      const outline = layout.querySelector('.page-outline');
      const outlineBox = outline?.getClientRects().length ? outline.getBoundingClientRect() : null;
      const right = Math.min(area.right, outlineBox?.left ?? area.right);
      const available = Math.max(column.width, right - area.left);
      const width = Math.min(parseFloat(graph.style.minWidth) + inset, available);
      if (width <= column.width) return;
      const left = Math.max(area.left, Math.min(column.left - (width - column.width) / 2, right - width));
      box.style.width = `${width}px`;
      box.style.marginLeft = `${left - column.left}px`;
      box.style.marginRight = `${column.width - width - (left - column.left)}px`;
    };
    let fitFrame = 0;
    const refit = () => {
      if (!graph.isConnected) {
        cancelAnimationFrame(fitFrame); fitFrame = 0;
        removeEventListener('resize', refit); changes.disconnect(); geometry.disconnect(); return;
      }
      fitFrame ||= requestAnimationFrame(() => { fitFrame = 0; if (graph.isConnected) fit(); });
    };
    const changes = new MutationObserver(refit);
    const geometry = new ResizeObserver(refit);
    geometry.observe(box.parentElement);
    const main = reading.closest('main');
    if (main) geometry.observe(main);
    addEventListener('resize', refit);
    changes.observe(document.documentElement, { attributeFilter: ['data-contents'] });
    graph.addEventListener('graphdraw', fit);
    fit();
  });
  if (maths.length && document.fonts?.status === 'loading') {
    document.fonts.ready.then(() => { if (graph.isConnected) draw(); });
  }
  return { graph, groups, laid };
}

function mathLabel(value, x, y, size, labelSize, attributes = {}) {
  const { width, height } = labelSize(value, size);
  const box = svgNode('foreignObject', {
    x: x - width / 2, y: y - height / 2, width, height,
    'data-graph-math': value, ...attributes,
  });
  const contents = studyText('span', 'graph-math-text', value);
  contents.style.fontSize = size + 'px';
  box.append(contents);
  return box;
}

function paintGraph(graph, groups, laid, labelSize, smallest) {
  const activeEdges = new Set([...graph.querySelectorAll('.edge.active')].map(path => path.dataset.edgeKey));
  const classes = new Map([...groups].map(([key, group]) => [key, group.getAttribute('class')]));
  graph.replaceChildren();
  graph.setAttribute('viewBox', `${laid.left} ${laid.top} ${laid.width} ${laid.height}`);
  graph.setAttribute('width', Math.round(laid.width));
  graph.setAttribute('height', Math.round(laid.height));
  graph.dataset.naturalWidth = laid.width;
  graph.dataset.smallestText = smallest;
  graph.style.minWidth = `${Math.ceil(laid.width * 12 / (innerWidth < 1200 ? SIZES.label : smallest))}px`;
  for (const edge of laid.edges) {
    const active = activeEdges.has(edge.key) ? ' active' : '';
    graph.append(svgNode('path', { d: edge.path, class: 'edge' + active, 'data-edge-key': edge.key }));
    if (edge.directed) graph.append(svgNode('path', { d: arrow(edge.tip, edge.from), class: 'arrow' + active, 'data-arrow-key': edge.key }));
  }
  for (const item of laid.nodes) {
    const group = svgNode('g', { class: classes.get(item.key) || (item.shape === 'box' ? 'node-box' : 'node-circle'), 'data-node-key': item.key, 'data-cx': item.x, 'data-cy': item.y, 'data-reach': Math.max(item.w, item.h) / 2 + 10 });
    group.append(item.shape === 'box' ? svgNode('rect', { x: item.x - item.w / 2, y: item.y - item.h / 2, width: item.w, height: item.h, rx: 6 }) : svgNode('circle', { cx: item.x, cy: item.y, r: item.r }));
    groups.set(item.key, group); graph.append(group);
    // With a value line the name sits in the upper part of the box and the value under it.
    const nameY = item.valueHeight ? item.y - item.h / 2 + 12 + item.nameHeight / 2 : item.y;
    if (item.valueHeight) { group.dataset.valueX = item.x; group.dataset.valueY = item.y + item.h / 2 - 12 - item.valueHeight / 2; group.dataset.valueW = item.w - 16; }
    if (hasMath(item.label)) {
      group.append(mathLabel(item.label, item.x, nameY, item.shape === 'box' ? SIZES.box : SIZES.circle, labelSize));
      continue;
    }
    const text = svgNode('text', { x: item.x, y: nameY });
    item.lines.forEach((line, index) => {
      const span = svgNode('tspan', { x: item.x, y: nameY + (index - (item.lines.length - 1) / 2) * LINE, 'dominant-baseline': 'central' });
      span.textContent = line; text.append(span);
    });
    group.append(text);
  }
  for (const edge of laid.edges.filter(item => item.labelBox)) {
    if (hasMath(edge.label)) {
      graph.append(mathLabel(edge.label, edge.labelBox.cx, edge.labelBox.cy, SIZES.label, labelSize, { class: 'edge-label', 'data-label-edge': edge.key }));
      continue;
    }
    const text = svgNode('text', { x: edge.labelBox.cx, y: edge.labelBox.cy, class: 'edge-label', 'dominant-baseline': 'central', 'data-label-edge': edge.key });
    text.textContent = edge.label; graph.append(text);
  }
}

// The value a step writes under a node, in the line the layout reserved for it.
export function setNodeValue(group, value) {
  const next = value ?? '';
  if (group.dataset.currentValue === next) return;
  group.dataset.currentValue = next;
  group.querySelector('.node-value')?.remove();
  if (!next || group.dataset.valueY === undefined) return;
  const x = Number(group.dataset.valueX), y = Number(group.dataset.valueY);
  // The value line spans the box, which was sized for the widest value with room to spare.
  const room = (text, size) => ({ width: Number(group.dataset.valueW), height: sharedLabelSize(text, size).height + 8 });
  if (hasMath(next)) { group.append(mathLabel(next, x, y, SIZES.label, room, { class: 'node-value' })); return; }
  const text = svgNode('text', { x, y, class: 'node-value', 'dominant-baseline': 'central' });
  text.textContent = next; group.append(text);
}
