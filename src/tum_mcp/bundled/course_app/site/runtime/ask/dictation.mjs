import { append, button, node } from '../shell/dom.mjs';
import { iconButton } from '../shell/navigation.mjs';

const rate = 16000;

// Only a forced cut has shared audio. A repeated word across a deliberate pause is real.
function joinSpeech(before, after, overlap) {
  if (!before || !after) return before || after;
  const left = before.split(/\s+/), right = after.split(/\s+/);
  const key = words => words.join(' ').toLowerCase().replace(/[^\p{L}\p{N} ]/gu, '');
  if (overlap) {
    for (let n = Math.min(8, left.length, right.length); n > 0; n--) {
      if (key(left.slice(-n)) === key(right.slice(0, n))) { right.splice(0, n); break; }
    }
  }
  return [...left, ...right].join(' ');
}

// Keep a single unfinished phrase in memory. Prefer quiet boundaries and send in order.
export function phrases(call, signal, fail) {
  const pcm = new Int16Array(rate * 25);
  let length = 0, quiet = 0, voiced = 0, overlap = false, transcript = '';
  let pending = call('dictation/warm', {}, signal).catch(fail);
  function flush(cut) {
    const shared = overlap;
    if (voiced >= rate / 10) {
      const part = pcm.slice(0, length);
      pending = pending.then(async () => {
        if (signal.aborted) return;
        const { text } = await call('dictation', part, signal);
        transcript = joinSpeech(transcript, text, shared);
      }).catch(fail);
    }
    const keep = cut ? rate : 0;
    if (keep) pcm.copyWithin(0, length - keep, length);
    length = keep; voiced = quiet = 0; overlap = cut;
  }
  return {
    add(chunk) {
      let energy = 0;
      for (const sample of chunk) energy += sample * sample;
      const rms = Math.sqrt(energy / chunk.length);
      if (rms > 90) { voiced += chunk.length; quiet = 0; }
      else quiet += chunk.length;
      pcm.set(chunk, length); length += chunk.length;
      if (length >= rate * 15 && quiet >= rate * .35) flush(false);
      else if (length >= rate * 24) flush(true);
      return rms;
    },
    async finish() { flush(false); await pending; return transcript; },
  };
}

function pausePlayers(players, signal) {
  const paused = [];
  for (const player of players) {
    if (player.paused || player.ended) continue;
    const source = player.currentSrc, time = player.currentTime;
    let changed = false;
    for (const event of ['play', 'seeking', 'emptied']) {
      player.addEventListener(event, () => { changed = true; }, { signal });
    }
    player.pause();
    paused.push(() => {
      if (!changed && players.has(player) && player.paused && player.currentSrc === source
        && Math.abs(player.currentTime - time) < .25) player.play().catch(() => {});
    });
  }
  return () => { if (!document.hidden) for (const resume of paused.splice(0)) resume(); };
}

// Keep a local mask aligned to textarea offsets. A typed edit preserves the origin of
// untouched words, while replacing or undoing an entire utterance removes its hint.
export function updateDraft(previous, text, selection, spoken, inputType) {
  if (!spoken && !previous?.speech && !previous?.redo) return { text };
  const old = previous?.text || '';
  if (inputType === 'historyUndo' && previous?.undo?.text === text) {
    return { ...previous.undo, redo: previous };
  }
  if (inputType === 'historyRedo' && previous?.redo?.text === text) return previous.redo;
  if (!text) return { text };
  const [from, to] = selection || [old.length, 0];
  let left = 0, right = 0;
  while (left < Math.min(from, old.length) && old[left] === text[left]) left++;
  while (right < old.length - Math.max(to, left) && right < text.length - left
    && old.at(-1 - right) === text.at(-1 - right)) right++;
  const mask = previous?.speech || '0'.repeat(old.length);
  const added = text.slice(left, text.length - right);
  const marks = spoken
    ? added.replace(/./gsu, c => (/[\p{L}\p{N}]/u.test(c) ? '1' : '0').repeat(c.length))
    : '0'.repeat(added.length);
  const speech = mask.slice(0, left) + marks + mask.slice(old.length - right);
  const draft = { text, speech: speech.includes('1') ? speech : '' };
  if (spoken) draft.undo = { text: old, speech: previous?.speech };
  return draft;
}

function insert(input, text, start, end) {
  input.focus({ preventScroll: true });
  const left = input.value.slice(0, start), right = input.value.slice(end);
  if (/\S$/.test(left) && !/^[.,?!]/.test(text)) text = ' ' + text;
  if (right && !/^[\s.,?!]/.test(right)) text += ' ';
  input.setSelectionRange(start, end);
  // Native insertion puts the entire utterance on the editor's undo stack.
  if (!document.execCommand('insertText', false, text)) {
    input.setRangeText(text, start, end, 'end');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }
}

export function dictation({ form, input, send, call, players, capture, clock }) {
  const tools = send.parentElement;
  const info = node('div', 'dictation-info'), label = node('span', 'small');
  label.setAttribute('role', 'status');
  const mic = iconButton('Dictate', 'mic', begin);
  mic.classList.add('ask-mic');
  const cancel = iconButton('Cancel dictation', 'close', dismiss);
  const finish = iconButton('Finish dictation', 'stop', stop);
  finish.classList.add('dictation-finish');
  const timer = node('span', 'dictation-time');
  timer.tabIndex = -1;
  const meter = node('span', 'dictation-meter');
  meter.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < 15; i++) meter.append(node('span'));
  const controls = append(node('div', 'dictation-controls'), timer, meter, cancel, finish);
  tools.before(info); send.before(mic, controls);
  info.hidden = controls.hidden = true;
  let active, stopCapture, running = false, blocked = false;
  function dismiss() {
    reset();
    input.focus({ preventScroll: true });
  }
  function reset() {
    active?.abort();
    active = stopCapture = null;
    info.hidden = controls.hidden = true;
    tools.hidden = false;
    info.replaceChildren();
    blocked = send.disabled = false;
    mic.hidden = running;
    tools.classList.remove('dictating');
  }
  function notice(text, action, handler) {
    label.textContent = text;
    info.hidden = false;
    info.replaceChildren(label);
    if (action) info.append(button(action, handler, 'quiet'));
  }
  function error(message) {
    reset(); notice(message);
  }
  function stop() {
    if (!stopCapture) return;
    finish.disabled = true;
    timer.focus({ preventScroll: true });
    stopCapture(); stopCapture = null;
  }

  async function begin() {
    if (running || active) return;
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
      error('Open the local preview in a browser with microphone support.'); return;
    }
    active = new AbortController();
    const { signal } = active;
    const target = capture(signal);
    const selection = { start: input.selectionStart, end: input.selectionEnd, draft: input.value };
    mic.hidden = true;
    const close = iconButton('Dismiss dictation setup', 'close', dismiss);

    const prepare = async setup => {
      try {
        let state = await call(setup ? 'dictation/setup' : 'dictation', setup ? {} : undefined, signal);
        while (!signal.aborted && state.state === 'installing') {
          if (!info.contains(close)) { notice(''); info.append(close); }
          label.textContent = state.message + (state.percent ? ' · ' + state.percent + '%' : '');
          await new Promise(resolve => setTimeout(resolve, 600));
          if (!signal.aborted) state = await call('dictation', undefined, signal);
        }
        if (signal.aborted) return;
        if (state.state !== 'ready') {
          const retry = state.state === 'error';
          tools.hidden = true;
          notice(retry ? state.message : 'Dictate in English on this computer. Your mic starts after a one-time download of about 540 MB.');
          const accept = button(retry ? 'Retry setup' : 'Set up dictation', () => {
            tools.hidden = false;
            notice('Preparing dictation…'); info.append(close); close.focus({ preventScroll: true });
            prepare(true);
          }, 'primary');
          info.append(append(node('div', 'dictation-consent'), accept, close));
          accept.focus({ preventScroll: true });
          return;
        }
        if (document.hidden || !input.isConnected || !target.valid()) { reset(); return; }
        await record(signal, target, selection);
      } catch {
        if (!signal.aborted) error(blocked ? 'Couldn’t start the microphone. Try again.'
          : 'Couldn’t reach dictation. Check the preview and try again.');
      }
    };
    for (const event of ['pagehide', 'hashchange', 'course-data']) {
      window.addEventListener(event, reset, { signal });
    }
    document.addEventListener('visibilitychange', () => { if (document.hidden) reset(); }, { signal });
    await prepare(false);
  }

  async function record(signal, target, { start, end, draft }) {
    blocked = send.disabled = true;
    controls.hidden = false;
    timer.textContent = 'Starting…';
    meter.hidden = finish.hidden = true;
    cancel.hidden = false;
    cancel.focus({ preventScroll: true });
    tools.classList.add('dictating');
    info.hidden = true;
    const ctx = new AudioContext({ sampleRate: rate });
    const resume = pausePlayers(players, signal);
    let stream, source, recorder, timeout, released = false;
    const release = () => {
      if (released) return;
      released = true;
      clearTimeout(timeout);
      stream?.getTracks().forEach(track => track.stop());
      source?.disconnect(); recorder?.disconnect();
      if (ctx.state !== 'closed') ctx.close().catch(() => {});
      resume();
    };
    signal.addEventListener('abort', release, { once: true });
    const fail = err => {
      if (!signal.aborted) error(err instanceof TypeError ? 'Couldn’t reach dictation. Try again.' : err.message);
    };
    const speech = phrases(call, signal, fail);
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true } });
    } catch (e) {
      if (!signal.aborted) error(e.name === 'NotAllowedError'
        ? 'Allow microphone access in your browser’s site settings, then try again.'
        : 'No microphone available. Check your input device and try again.');
      return;
    }
    if (signal.aborted) { stream.getTracks().forEach(track => track.stop()); return; }
    const lost = () => { if (!signal.aborted) error('Microphone disconnected. Try again.'); };
    const [track] = stream.getAudioTracks();
    if (track?.readyState !== 'live') { lost(); return; }
    track.addEventListener('ended', lost, { signal });
    await ctx.audioWorklet.addModule(new URL('./microphone.mjs', import.meta.url));
    if (signal.aborted) return;
    source = ctx.createMediaStreamSource(stream);
    recorder = new AudioWorkletNode(ctx, 'ask-microphone', { numberOfOutputs: 0, channelCount: 1, channelCountMode: 'explicit' });
    recorder.onprocessorerror = lost;
    source.connect(recorder);
    await ctx.resume();
    if (signal.aborted) return;
    cancel.hidden = true;
    meter.hidden = finish.hidden = finish.disabled = false;
    for (const bar of meter.children) bar.style.height = '3px';
    timer.textContent = clock(0);
    finish.focus({ preventScroll: true });
    stopCapture = () => {
      recorder.port.postMessage('finish');
      timeout = setTimeout(lost, 2000);
    };
    let samples = 0;
    recorder.port.onmessage = async ({ data }) => {
      if (signal.aborted) return;
      if (data) {
        const volume = speech.add(data);
        samples += data.length;
        timer.textContent = clock(samples / rate);
        const bar = meter.firstChild;
        bar.style.height = Math.min(24, 3 + Math.sqrt(volume) * .25) + 'px';
        meter.append(bar);
        if (samples >= rate * 300) stop();
        return;
      }
      release();
      timer.textContent = 'Transcribing…';
      finish.hidden = meter.hidden = true;
      const text = await speech.finish();
      if (signal.aborted) return;
      if (!target.valid()) { reset(); return; }
      if (!text) { error('No speech detected. Try again.'); return; }
      const apply = (from, to) => {
        if (!target.valid()) return;
        if (input.value.length + text.length - (to - from) + 2 > 8000) {
          error('This dictation is too long for one message.'); return;
        }
        reset();
        target.insert(from, to, () => insert(input, text, from, to));
      };
      if (draft === input.value) apply(start, end);
      else {
        reset();
        notice('Your draft changed while dictating.', 'Insert at cursor', () => apply(input.selectionStart, input.selectionEnd));
      }
    };
  }

  input.addEventListener('input', () => { if (tools.hidden) reset(); });
  form.addEventListener('submit', event => {
    if (blocked) { event.preventDefault(); event.stopImmediatePropagation(); }
    else if (active || !info.hidden) reset();
  }, true);
  form.addEventListener('keydown', event => {
    if (event.key === 'Escape' && (active || !info.hidden)) {
      event.preventDefault(); event.stopPropagation(); dismiss();
    }
  });
  form.addEventListener('dictation-end', reset);
  return on => { running = on; mic.hidden = on || Boolean(active); };
}
