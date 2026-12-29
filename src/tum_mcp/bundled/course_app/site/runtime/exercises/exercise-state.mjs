import data from '../../data.mjs';

export const exercisePrefix = `course-exercises:${data.course.identity}:`;
const object = value => value && typeof value === 'object' && !Array.isArray(value) ? value : {};
const text = value => typeof value === 'string' ? value.slice(0, 64000) : '';

// Acquire the writer while the page is idle so even a click immediately followed
// by Reload persists synchronously. A second tab asks for the lock only on edit.
function writer(name) {
  if (!navigator.locks || !globalThis.BroadcastChannel) return action => action();
  const channel = new BroadcastChannel(name);
  let release, waiting = false;
  const queue = [];
  function yieldLock() {
    release?.();
    release = null;
  }
  channel.onmessage = event => {
    if (event.data === 'write') yieldLock();
    // Two tabs may both have queued requests before the first lock was granted.
    if (event.data === 'held' && queue.length) channel.postMessage('write');
  };
  function acquire(idle) {
    if (release || waiting) return;
    waiting = true;
    if (!idle) channel.postMessage('write');
    navigator.locks.request(name, { ifAvailable: idle }, lock => {
      waiting = false;
      if (!lock) {
        if (queue.length) acquire(false);
        return;
      }
      const held = new Promise(resolve => { release = resolve; });
      channel.postMessage('held');
      for (const action of queue.splice(0)) action();
      if (document.hidden) yieldLock();
      return held;
    });
  }
  addEventListener('pagehide', yieldLock);
  document.addEventListener('visibilitychange', () => document.hidden ? yieldLock() : acquire(true));
  acquire(true);
  return action => {
    if (release) action();
    else {
      queue.push(action);
      acquire(false);
    }
  };
}

// The page and inline references share the same drafts and storage writer.
export let exercises;
export function initExercises(read, write) {
  exercises = exerciseState(read, write);
  return exercises;
}

export function exerciseState(read, write, prefix = exercisePrefix) {
  const cache = new Map(), pending = new Map();
  const generation = 'course-app:' + prefix + 'reset';
  const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);
  const keyOf = exercise => prefix + exercise.key + ':' + exercise.revision;
  const uniqueId = () => crypto.getRandomValues(new Uint32Array(4)).join('-');
  const serial = writer(prefix);

  function load(exercise, key, current) {
    const previousKey = exercise.progressFrom && `${prefix}${exercise.key}:${exercise.progressFrom}`;
    const saved = object(current ?? (previousKey ? read(previousKey, {}) : {})), steps = {};
    for (const step of exercise.steps) {
      const previous = object(object(saved.steps)[step.key]);
      steps[step.key] = { draft: text(previous.draft),
        hints: Number.isInteger(previous.hints) ? Math.max(0, Math.min(step.hints.length, previous.hints)) : 0,
        checked: typeof previous.checked === 'string' ? text(previous.checked) : null,
        compared: previous.compared === true, skipped: previous.skipped === true,
        first: object(previous.first), latest: object(previous.latest) };
    }
    const partSolutions = Object.fromEntries((exercise.parts || []).map(part => {
      const previous = object(object(saved.partSolutions)[part]);
      return [part, { open: previous.open === true, viewed: previous.viewed === true }];
    }));
    return { key, revision: exercise.revision, steps, partSolutions,
      helpOpen: saved.helpOpen === true, solutionOpen: saved.solutionOpen === true,
      solutionViewed: saved.solutionViewed === true, lastStep: saved.lastStep || exercise.steps[0].key };
  }
  function open(exercise) {
    const key = keyOf(exercise);
    if (!pending.has(key)) {
      const current = read(key, null), epoch = read(generation, null);
      const old = cache.get(key);
      // A blocked write leaves the only usable copy in memory.
      if (!old || old.epoch !== epoch || !old.memory) {
        const value = load(exercise, key, current);
        cache.set(key, { value, base: structuredClone(value), epoch });
      }
    }
    return cache.get(key).value;
  }
  function get(exercise) {
    return cache.get(keyOf(exercise))?.value || open(exercise);
  }
  function save(exercise, notify, finish) {
    const key = keyOf(exercise), entry = cache.get(key);
    if (pending.has(key)) {
      if (finish) pending.get(key).finish = finish;
      return;
    }
    const job = { finish };
    pending.set(key, job);
    serial(() => {
      pending.delete(key);
      if (entry.epoch !== read(generation, null)) {
        notify('Progress was reset in another tab. Reload before continuing.');
        return;
      }
      const { value, base } = entry;
      const current = read(key, null);
      const merged = load(exercise, key, current);
      merged.alternatives = { ...object(current?.alternatives) };
      let conflict = false;
      for (const [id, step] of Object.entries(value.steps)) {
        if (same(base.steps[id], step)) continue;
        if (!same(merged.steps[id], base.steps[id]) && !same(merged.steps[id], step)) {
          // Keep the first writer in place. Further typing updates only this tab's copy.
          entry.writer ||= uniqueId();
          merged.alternatives[id] = { ...object(merged.alternatives[id]), [entry.writer]: step };
          conflict = true;
        } else {
          merged.steps[id] = step;
        }
      }
      for (const [id, part] of Object.entries(value.partSolutions)) {
        if (!same(part, base.partSolutions[id])) merged.partSolutions[id] = part;
      }
      for (const flag of ['helpOpen', 'solutionOpen', 'solutionViewed', 'lastStep']) {
        if (value[flag] !== base[flag]) merged[flag] = value[flag];
      }
      entry.memory = write(key, merged) === false;
      if (entry.memory) { job.finish?.(); return; }
      const latestKey = prefix + exercise.key + ':latest';
      const latest = read(latestKey, null);
      if (latest !== exercise.revision) {
        if (typeof latest === 'string' && /^[a-f0-9]{64}$/.test(latest)) write(prefix + exercise.key + ':previous', latest);
        write(latestKey, exercise.revision);
      }
      if (conflict) {
        notify('Another tab changed this step. Both responses are saved. Reopen this step to choose one.');
        return;
      }
      entry.base = structuredClone(value);
      job.finish?.();
    });
  }
  function alternatives(exercise, step) {
    const key = keyOf(exercise);
    const current = read(key, null);
    return Object.entries(object(current?.alternatives?.[step.key])).map(([id, other]) => ({
      draft: text(other?.draft),
      resolve(useOther, notify) {
        serial(() => {
          const latest = read(key, null);
          if (!same(current, latest)) {
            notify('Progress changed in another tab. Reload to see both responses.');
            return;
          }
          if (useOther) latest.steps[step.key] = other;
          delete latest.alternatives[step.key][id];
          if (write(key, latest) !== false) location.reload();
        });
      },
    }));
  }
  function reset(remove) {
    return serial(() => {
      write(generation, uniqueId());
      cache.clear();
      remove();
    });
  }
  function attempt(exercise, step, correct = null) {
    const value = get(exercise), state = value.steps[step.key];
    const viewed = step.part && exercise.part_blocks?.[step.part]
      ? value.partSolutions[step.part].viewed : value.solutionViewed;
    const summary = { value: state.draft, correct, hints: state.hints, solutionViewed: viewed };
    if (!Object.keys(state.first).length) state.first = summary;
    state.latest = summary;
  }
  return { get: open, save, attempt, alternatives, reset };
}
