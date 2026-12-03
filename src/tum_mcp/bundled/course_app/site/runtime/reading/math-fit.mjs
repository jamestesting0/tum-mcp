// The pieces a line may not break inside: KaTeX's groups, or a whole relation.
export const katexGroups = '.tex-part:not(.whole) .katex-html > .katex-base, .tex-part.whole';

export function mathSizeFloor(element, rem) {
  // Graphs already keep their smallest label at 12px when the drawing has to scale.
  if (element.closest('foreignObject')) return .75 * rem;
  if (element.closest('td, th')) return .875 * rem;
  return rem;
}

function fit(elements) {
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const rows = elements.filter(element => element.isConnected).map(element => {
    const expression = element.localName === 'study-inline-math' ? element.firstElementChild : element;
    expression.style.fontSize = '';
    return { element, expression };
  });
  const sizes = rows.map(({ element, expression }) => {
    const style = getComputedStyle(element);
    const width = element.getBoundingClientRect().width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    if (width <= 0) return '';
    // A relation stays on one line unless even the smallest size cannot fit it there; then it
    // breaks at KaTeX's own breaks rather than push the page sideways.
    const relations = [...expression.querySelectorAll('.tex-part.relation')];
    for (const part of relations) part.classList.add('whole');
    let groups = [...expression.querySelectorAll(katexGroups)];
    const ink = expression.querySelector('.katex-html > .katex-base') || (expression.matches('math') ? expression : expression.querySelector('math'));
    if (!ink) return '';
    const size = parseFloat(getComputedStyle(expression).fontSize);
    const rendered = parseFloat(getComputedStyle(ink).fontSize);
    const minimum = mathSizeFloor(element, rem) * size / rendered;
    const cramped = relations.filter(part => part.getBoundingClientRect().width * minimum / size > width - .5);
    for (const part of cramped) part.classList.remove('whole');
    if (cramped.length) groups = [...expression.querySelectorAll(katexGroups)];
    const widest = groups.length
      ? Math.max(...groups.map(group => group.getBoundingClientRect().width))
      : ink.getBoundingClientRect().width;
    const fitted = widest > width ? size * (width - .5) / widest : size;
    const target = Math.max(minimum, fitted);
    return target === size ? '' : `${target}px`;
  });
  rows.forEach(({ expression }, index) => { expression.style.fontSize = sizes[index]; });
}

const fitter = new ResizeObserver(entries => fit(entries.map(entry => entry.target)));
export function fitMath(element) {
  fitter.observe(element);
  document.fonts.ready.then(() => fit([element]));
}

customElements.define('study-inline-math', class extends HTMLElement {
  connectedCallback() { fitMath(this); }
  disconnectedCallback() { fitter.unobserve(this); }
});
