export const katexGroups = '.katex-html > .katex-base';

export function mathSizeFloor(element, rem) {
  // Graphs already keep their smallest label at 12px when the drawing has to scale.
  if (element.closest('foreignObject')) return .75 * rem;
  if (element.closest('td, th')) return .875 * rem;
  return rem;
}

const observed = new Set();
let fontsQueued = false;

function fit(elements) {
  const rows = [];
  for (const element of elements) {
    if (!element.isConnected) { fitter.unobserve(element); observed.delete(element); continue; }
    const expression = element.localName === 'study-inline-math' ? element.firstElementChild : element;
    if (!expression) continue;
    if (expression.style.fontSize) expression.style.fontSize = '';
    rows.push({ element, expression });
  }
  if (!rows.length) return;
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const sizes = rows.map(({ element, expression }) => {
    const style = getComputedStyle(element);
    const width = element.getBoundingClientRect().width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    if (width <= 0) return '';
    const groups = [...expression.querySelectorAll(katexGroups)];
    const ink = groups[0] || (expression.matches('math') ? expression : expression.querySelector('math'));
    if (!ink) return '';
    const widest = groups.length
      ? Math.max(...groups.map(group => group.getBoundingClientRect().width))
      : ink.getBoundingClientRect().width;
    const size = parseFloat(getComputedStyle(expression).fontSize);
    const rendered = parseFloat(getComputedStyle(ink).fontSize);
    const minimum = mathSizeFloor(element, rem) * size / rendered;
    const fitted = widest > width ? size * (width - .5) / widest : size;
    const target = Math.max(minimum, fitted);
    return target === size ? '' : `${target}px`;
  });
  rows.forEach(({ expression }, index) => {
    if (expression.style.fontSize !== sizes[index]) expression.style.fontSize = sizes[index];
  });
}

function flushFonts() {
  fontsQueued = false;
  const pending = [...observed];
  observed.clear();
  const connected = pending.filter(element => element.isConnected);
  if (connected.length) fit(connected);
}

export function fitMathElements(elements) {
  fit(elements);
}

const fitter = new ResizeObserver(entries => fit(entries.map(entry => entry.target)));
export function fitMath(element) {
  fitter.observe(element);
  if (document.fonts?.status === 'loading') {
    observed.add(element);
    if (!fontsQueued) {
      fontsQueued = true;
      document.fonts.ready.then(flushFonts);
    }
  }
}

customElements.define('study-inline-math', class extends HTMLElement {
  connectedCallback() { fitMath(this); }
  disconnectedCallback() { fitter.unobserve(this); observed.delete(this); }
});
