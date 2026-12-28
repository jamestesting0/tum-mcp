import { createAppEmbed } from './app/embed.js';
import { cliFrames } from './content/cli.js';
import { PACE, chatAt, stepPlan } from './story/play.js';
import { terminalView } from './ui/terminal.js';
import { createTerminalApp } from './hosts/terminal-app.js';
import { createSignin } from './hosts/signin.js';
import { createWorkbench } from './hosts/workbench.js';
import { h, replace, slice } from './ui/dom.js';
import { stroke } from './ui/icons.js';

const DESK = { width: 1280, height: 800 };
const PRELOAD_CHAPTER = 3;
const mobileQuery = matchMedia('(max-width: 760px)');

export function stepGuide(step) {
  const all = step.app ? step.guide ?? [] : [];
  if (!mobileQuery.matches || !all.length) return { beats: all, start: step.app ? step.appStart ?? null : null };
  // On phones the sidebar is a full-screen drawer: skip leading drawer/list navigation clicks so
  // every swipe lands straight on the workspace's features instead of an open menu.
  let skip = 0;
  while (skip < all.length - 1 && (all[skip].opens || all[skip].route)) skip += 1;
  if (!skip) return { beats: all, start: step.appStart ?? null };
  const kept = all.slice(skip).map(beat => {
    // On phones the Exam sidebar is hidden behind the menu button; instead of circling the generic
    // menu icon for Exam patterns, follow the open Relaxation entry's pattern link (or Next card)
    // straight into the Trace Dijkstra exam pattern page.
    if (step.key === 'open-exam' && beat.label === 'Exam patterns') {
      return {
        ...beat,
        target: [
          { css: 'main details[open] a[data-route^="#exam/patterns/trace-dijkstra"]' },
          { css: 'main .next-step a[data-route^="#exam/patterns/"]' },
        ],
        click: true,
        route: '#exam/patterns/trace-dijkstra',
      };
    }
    return beat;
  });
  const firstAt = 0.06;
  const lastAt = kept.length > 1 ? 0.74 : 0.45;
  const beats = kept.map((beat, index) => ({
    ...beat,
    at: kept.length === 1 ? firstAt : firstAt + ((lastAt - firstAt) * index) / (kept.length - 1),
  }));
  return { beats, start: step.app };
}

const leading = beats => {
  let index = -1;
  while (beats[index + 1] && (beats[index + 1].opens || beats[index + 1].route)) index += 1;
  return index;
};

export function createStage({ root, story, timeline, marks, appDocument }) {
  const desk = h('div.desk');
  const hostSlot = h('div.host-slot');
  const address = h('span.bw-address', {}, h('span', { text: '127.0.0.1:8765' }));
  const browser = h('div.bw', { 'aria-hidden': 'true' },
    h('div.bw-bar', {}, h('span.traffic', {}, h('i'), h('i'), h('i')),
      h('span.bw-nav', {}, stroke('back', 16), stroke('forward', 16)), address, h('span.bw-nav', {}, stroke('reload', 15))));
  const embed = createAppEmbed({
    documentText: appDocument,
    stage: root,
    onEngage: engaged => {
      browser.setAttribute('aria-hidden', String(!engaged && !browser.classList.contains('is-open')));
      if (!engaged && lastRender) render(...lastRender);
    },
  });
  browser.append(embed.element);
  const signin = createSignin();
  desk.append(hostSlot, signin.element, browser);
  replace(root, desk);
  root.tabIndex = -1;

  const hosts = new Map();
  let hostKey = story.hosts[0].key;
  let current = null;
  let lastRender = null;
  let preloadTimer = 0;
  let closedAt = 0;

  function prewarm(step) {
    const upcoming = timeline.steps.slice(step.index + 1).find(item => item.state.app != null);
    if (!upcoming) return;
    const { beats, start } = stepGuide(upcoming);
    embed.show(upcoming.state.app, {
      key: upcoming.key,
      start,
      scroll: upcoming.app ? upcoming.appScroll ?? null : null,
      beats,
      beat: -1,
    });
  }

  function instance(key) {
    if (!hosts.has(key)) hosts.set(key, key === 'claude' ? createTerminalApp({ marks }) : createWorkbench(key, { marks }));
    return hosts.get(key);
  }

  function setHost(key) {
    hostKey = key;
    current = instance(key);
    replace(hostSlot, current.element);
    root.dataset.host = key;
    if (lastRender) render(...lastRender);
  }

  const framesFor = new Map();
  const frames = () => {
    if (!framesFor.has(hostKey)) framesFor.set(hostKey, cliFrames(hostKey));
    return framesFor.get(hostKey);
  };
  const plan = step => stepPlan(step, frames());

  // `ms` is how far the step has played by itself; `beat` is the guide beat the scroll asks for.
  function render(step, ms, beat = -1) {
    lastRender = [step, ms, beat];
    const steps = plan(step);
    const played = step.chat ? chatAt(step, steps, ms) : { chatCount: step.state.chat.length, filesCount: step.state.files.length, composeFraction: 1 };
    const compose = step.chat?.compose ?? null;
    const command = story.hosts.find(host => host.key === hostKey).command;
    const files = step.state.files.slice(0, played.filesCount);
    const previousFiles = new Set(step.previous.files);
    const view = {
      course: story.course,
      command,
      focus: step.focus,
      folder: step.state.folder,
      terminal: step.state.terminal ? terminalView(step.state.terminal.blocks, frames(), step.terminal ? ms : Number.POSITIVE_INFINITY) : null,
      terminalKey: `${step.index}`,
      terminalStep: Boolean(step.terminal),
      chat: step.state.chat.slice(0, played.chatCount),
      chatCount: played.chatCount,
      compose: compose ? { text: slice(compose.replace('{command}', command), played.composeFraction), caret: true } : { text: '', caret: false },
      files,
      fresh: new Set(files.filter(path => !previousFiles.has(path))),
      editor: step.editor && files.includes(step.editor) ? step.editor : step.previous.editor,
    };
    current.update(view);
    root.dataset.focus = step.focus;
    const browsing = steps.browser ? (ms - steps.browser.at) / steps.browser.duration : -1;
    const signinOpen = browsing >= 0 && browsing < 1;
    signin.update(signinOpen ? browsing : null);

    const appOpen = step.state.app != null && ms >= steps.appAt;
    const wasOpen = browser.classList.contains('is-open');
    if (wasOpen && !appOpen) {
      closedAt = performance.now();
      embed.hideGuide();
    }
    if (appOpen && preloadTimer) {
      clearTimeout(preloadTimer);
      preloadTimer = 0;
    }
    browser.classList.toggle('is-open', appOpen);
    root.classList.toggle('has-overlay', appOpen || signinOpen);
    if (!embed.engaged) browser.setAttribute('aria-hidden', String(!appOpen));
    if (step.chapterIndex >= PRELOAD_CHAPTER) embed.load();
    // Wait until a closing browser window has faded out (~240 ms) before switching its page behind
    // the scenes, so the visitor never sees the app reflow or close panels inside a fading window.
    const fadedOut = performance.now() - closedAt >= 260;
    const hiddenReady = !appOpen && (fadedOut || (steps.appAt > 0 && ms >= 250));
    if (step.state.app != null && step.chapterIndex >= PRELOAD_CHAPTER && (appOpen || hiddenReady)) {
      const { beats, start } = stepGuide(step);
      const ready = appOpen && ms >= steps.appAt + (steps.appAt ? PACE.appOpen : 0);
      embed.show(step.state.app, {
        key: step.key,
        start,
        scroll: step.app ? step.appScroll ?? null : null,
        beats,
        // The switch into the scene's page (its leading menu and page-change clicks) plays by itself
        // once the app is ready; the scroll paces only the beats that show the page.
        beat: ready ? Math.min(Math.max(beat, leading(beats)), beats.length - 1) : -1,
      });
    } else if (step.state.app == null && step.state.appSince != null && step.chapterIndex >= PRELOAD_CHAPTER) {
      // While the browser is closed for a chat step after Open (such as Extensions' combined
      // request), close any panel from the previous app step and pre-navigate to the next app
      // route once the fade-out completes, so opening the showcase has zero flash.
      if (fadedOut) {
        if (preloadTimer) { clearTimeout(preloadTimer); preloadTimer = 0; }
        prewarm(step);
      } else if (!preloadTimer) {
        const wait = Math.max(0, 260 - (performance.now() - closedAt));
        preloadTimer = setTimeout(() => {
          preloadTimer = 0;
          if (!browser.classList.contains('is-open') && lastRender?.[0]?.key === step.key) prewarm(step);
        }, wait);
      }
    }
  }

  function layout() {
    const box = root.getBoundingClientRect();
    const scale = Math.min(box.width / DESK.width, box.height / DESK.height);
    root.style.setProperty('--desk-scale', String(scale));
  }

  addEventListener('resize', layout);
  new ResizeObserver(layout).observe(root);
  setHost(hostKey);
  layout();

  return { setHost, render, embed, plan, preload: () => embed.load() };
}
