// Builds a course project's study app into one HTML document for an iframe `srcdoc`.
//
// The app is the real bundled course app that `tum-mcp study build` installed into the
// project; this module only packs it. Its ES modules become one bundle, fonts and images
// become data URIs, and what the local preview serves (`tum-mcp study`: media indexes,
// media files, comments) is answered in the frame by a small shim.
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, readdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { build, transform } from 'esbuild';
import { appPreviewData } from './python.mjs';

const run = promisify(execFile);

// The page embeds smaller copies of the course's published media; the course keeps its own files.
const COMPACT = {
  '.mp4': ['-vf', 'scale=-2:720', '-c:v', 'libx264', '-preset', 'slow', '-crf', '30', '-c:a', 'aac', '-b:a', '64k', '-ac', '1', '-movflags', '+faststart'],
  '.m4a': ['-vn', '-c:a', 'aac', '-b:a', '64k', '-ac', '1', '-map_chapters', '0'],
};
const inflightMedia = new Map();

async function compactMedia(file) {
  const ext = path.extname(file);
  const args = COMPACT[ext];
  if (!args) return file;
  const bytes = await readFile(file);
  const key = createHash('sha256').update(bytes).update(args.join(' ')).digest('hex').slice(0, 24);
  const target = path.join(tmpdir(), 'tum-mcp-walkthrough-media', `${key}${ext}`);
  if (await stat(target).then(() => true, () => false)) return target;
  if (inflightMedia.has(target)) return inflightMedia.get(target);
  const job = (async () => {
    await mkdir(path.dirname(target), { recursive: true });
    const temp = `${target}.${process.pid}.${Math.random().toString(36).slice(2)}.tmp${ext}`;
    try {
      await run('ffmpeg', ['-y', '-loglevel', 'error', '-i', file, ...args, temp], { maxBuffer: 16 * 1024 * 1024 });
      await rename(temp, target);
      return target;
    } catch (error) {
      await rm(temp, { force: true }).catch(() => {});
      throw error;
    } finally {
      inflightMedia.delete(target);
    }
  })();
  inflightMedia.set(target, job);
  return job;
}

const MIME = {
  '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2', '.mp4': 'video/mp4', '.m4a': 'audio/mp4', '.vtt': 'text/vtt',
  '.txt': 'text/plain', '.json': 'application/json',
};
const mime = file => MIME[path.extname(file).toLowerCase()] ?? 'application/octet-stream';

async function dataUri(file) {
  return `data:${mime(file)};base64,${(await readFile(file)).toString('base64')}`;
}

// Inline every `url(...)` that names a local file next to the stylesheet.
async function inlineUrls(css, directory) {
  const references = [...new Set([...css.matchAll(/url\((['"]?)([^'")#][^'")]*)\1\)/g)].map(match => match[2]))]
    .filter(reference => !/^(data:|https?:)/.test(reference));
  const pairs = await Promise.all(references.map(async reference => [reference, await dataUri(path.join(directory, reference))]));
  for (const [reference, uri] of pairs) css = css.replaceAll(reference, uri);
  return css;
}

// `data.mjs` names lecture frames and figures by app-relative path; the frame has no files.
function inlineDataImages(app, onIdentity) {
  return {
    name: 'inline-data-images',
    setup(pluginBuild) {
      pluginBuild.onLoad({ filter: /[\\/]data\.mjs$/ }, async ({ path: file }) => {
        let source = await readFile(file, 'utf8');
        onIdentity?.(JSON.parse(source.match(/"identity":("[^"]+")/)[1]));
        const images = [...new Set([...source.matchAll(/"([\w./-]+\.(?:png|jpe?g|webp|svg))"/g)].map(match => match[1]))];
        const pairs = await Promise.all(images.map(async image => [image, JSON.stringify(await dataUri(path.join(app, image)))]));
        for (const [image, uri] of pairs) source = source.replaceAll(`"${image}"`, uri);
        // The Ask agent demo serves an edited copy of the course, so the frame keeps the object.
        source = source.replace(/^export default /, 'const course = ').replace(/;\s*$/, ';\nglobalThis.__walkthroughData = course;\nexport default course;\n');
        return { contents: source, loader: 'js' };
      });
    },
  };
}

// Media named by the preview indexes, keyed by the path the app requests.
async function mediaFiles(project, indexes) {
  const names = new Set();
  const visit = value => {
    if (typeof value === 'string' && /^(videos|audio)\/[\w-]+\/[\w.-]+$/.test(value)) names.add(value);
    else if (value && typeof value === 'object') Object.values(value).forEach(visit);
  };
  visit(indexes);
  const entries = await Promise.all([...names].map(async name => [
    name,
    [mime(name), (await readFile(await compactMedia(path.join(project, name)))).toString('base64')],
  ]));
  return Object.fromEntries(entries);
}

// Runs before the app: answers the local preview's requests from memory.
const SHIM = `(() => {
  // WebKit / iOS Safari srcdoc iframes and non-HTTPS LAN origins are not secure contexts, so
  // crypto.randomUUID can be undefined. Polyfill it before the demo shim and study app run.
  if (globalThis.crypto && typeof globalThis.crypto.randomUUID !== 'function') {
    const fallbackUUID = () => {
      const bytes = new Uint8Array(16);
      if (typeof globalThis.crypto.getRandomValues === 'function') globalThis.crypto.getRandomValues(bytes);
      else for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256);
      bytes[6] = (bytes[6] & 0x0f) | 0x40;
      bytes[8] = (bytes[8] & 0x3f) | 0x80;
      const hex = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
      return hex.slice(0, 8) + '-' + hex.slice(8, 12) + '-' + hex.slice(12, 16) + '-' + hex.slice(16, 20) + '-' + hex.slice(20);
    };
    try { Object.defineProperty(globalThis.crypto, 'randomUUID', { value: fallbackUUID, configurable: true, writable: true }); }
    catch {
      try { Object.defineProperty(Object.getPrototypeOf(globalThis.crypto), 'randomUUID', { value: fallbackUUID, configurable: true, writable: true }); } catch {}
    }
  }
  // Keep scrollIntoView inside this iframe so the study app never scrolls the outer tour page.
  Element.prototype.scrollIntoView = function scrollIntoView(arg) {
    const opts = typeof arg === 'object' && arg ? arg : { block: arg === false ? 'end' : 'start' };
    const block = opts.block || 'start';
    const behavior = opts.behavior === 'smooth' ? 'smooth' : 'instant';
    let box = null;
    for (let parent = this.parentElement; parent; parent = parent.parentElement) {
      if (parent.scrollHeight > parent.clientHeight && /auto|scroll/.test(getComputedStyle(parent).overflowY)) { box = parent; break; }
      if (parent.matches('dialog')) break;
    }
    box ||= document.scrollingElement;
    if (!box) return;
    const rect = this.getBoundingClientRect();
    const view = box === document.scrollingElement ? { top: 0, height: innerHeight } : box.getBoundingClientRect();
    let top = box.scrollTop;
    if (block === 'center') top += rect.top - view.top - (view.height - rect.height) / 2;
    else if (block === 'end') top += rect.bottom - (view.top + view.height);
    else if (block === 'nearest') {
      if (rect.top < view.top) top += rect.top - view.top;
      else if (rect.bottom > view.top + view.height) top += rect.bottom - (view.top + view.height);
      else return;
    } else top += rect.top - view.top - (parseFloat(getComputedStyle(this).scrollMarginTop) || 0);
    box.scrollTo({ top: Math.max(0, Math.min(top, box.scrollHeight - box.clientHeight)), behavior });
  };
  // The tour's app keeps progress for this visit only. A local file shares storage with every
  // other local page, where a stale or unreadable value makes the app warn that progress cannot
  // be saved, and earlier answers would change what the tour shows. Items stay own enumerable
  // properties, as on a real Storage, so Object.keys(localStorage) still lists them.
  const storage = Object.create({
    get length() { return Object.keys(this).length; },
    key(index) { return Object.keys(this)[index] ?? null; },
    getItem(key) { return Object.hasOwn(this, key) ? this[key] : null; },
    setItem(key, value) { this[String(key)] = String(value); },
    removeItem(key) { delete this[String(key)]; },
    clear() { for (const key of Object.keys(this)) delete this[key]; },
  });
  Object.defineProperty(window, 'localStorage', { configurable: true, get: () => storage });
  const read = id => JSON.parse(document.getElementById(id).textContent);
  const files = read('app-files'), indexes = read('app-indexes'), identity = read('app-identity');
  const decodeBase64 = typeof Uint8Array.fromBase64 === 'function'
    ? base64 => Uint8Array.fromBase64(base64)
    : base64 => {
        const bin = atob(base64);
        const n = bin.length;
        const bytes = new Uint8Array(n);
        for (let i = 0; i < n; i += 1) bytes[i] = bin.charCodeAt(i);
        return bytes;
      };
  const urls = new Map();
  const url = name => {
    if (!urls.has(name)) {
      const [type, base64] = files[name];
      urls.set(name, URL.createObjectURL(new Blob([decodeBase64(base64)], { type })));
    }
    return urls.get(name);
  };
  const local = value => JSON.parse(JSON.stringify(value), (key, item) => typeof item === 'string' && item in files ? url(item) : item);
  const json = (value, status = 200) => Promise.resolve(new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } }));
  const comments = { course_identity: identity, comments: [], revision: 'walkthrough' };
  const preview = fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const route = new URL(typeof input === 'string' ? input : input.url, 'https://app.invalid/').pathname;
    if (route === '/videos/index.json') return json(local(indexes.videos));
    if (route === '/audio/index.json') return json({ ...local(indexes.audio), download: false });
    if (route === '/_study/comments') {
      return (init.method || 'GET') === 'GET' ? json(comments) : json({ error: 'Comments are saved in your local app.' }, 503);
    }
    return preview(input, init);
  };
})();`;

const scriptJson = text => text.replaceAll('</', '<\\/');
const script = value => scriptJson(JSON.stringify(value));
const inlineScript = code => code.replaceAll('</script', '<\\/script');

async function walkFiles(directory, skipDirs = new Set()) {
  const entries = await readdir(directory, { withFileTypes: true }).catch(() => []);
  entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  const nested = await Promise.all(entries.map(async entry => {
    if (skipDirs.has(entry.name)) return [];
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) return walkFiles(full, skipDirs);
    return entry.isFile() ? [full] : [];
  }));
  return nested.flat();
}

async function fingerprint({ project, repo, here }) {
  const direct = [
    path.join(here, 'app-document.mjs'),
    path.join(here, 'python.mjs'),
    path.join(here, 'ask-demo-frame.js'),
    path.join(here, '../../src/content/ask-demo.json'),
    path.join(repo, 'src/tum_mcp/course/app/build.py'),
    path.join(repo, 'src/tum_mcp/course/media/audio_app.py'),
    path.join(repo, 'src/tum_mcp/course/media/video_project.py'),
  ];
  const [courseTree, bundledTree] = await Promise.all([
    walkFiles(project, new Set(['.build'])),
    walkFiles(path.join(repo, 'src/tum_mcp/bundled/course_app')),
  ]);
  const allFiles = [...direct, ...courseTree, ...bundledTree];
  const contents = await Promise.all(allFiles.map(async file => [file, await readFile(file).catch(() => null)]));
  const hash = createHash('sha256').update('app-document-v1\0');
  for (const [file, bytes] of contents) {
    if (!bytes) continue;
    hash.update(file).update('\0').update(bytes).update('\0');
  }
  return hash.digest('hex').slice(0, 32);
}

/** Returns the complete app document and its size details. */
export async function appDocument({ project, repo, cache = false }) {
  const here = path.dirname(fileURLToPath(import.meta.url));
  let cacheFile = null;
  if (cache) {
    const key = await fingerprint({ project, repo, here });
    cacheFile = path.join(tmpdir(), 'tum-mcp-walkthrough-app', `${key}.json`);
    const cached = await readFile(cacheFile, 'utf8').then(JSON.parse, () => null);
    if (cached?.html && cached?.sizes) return cached;
  }

  const app = path.join(project, 'app');
  const demo = JSON.parse(await readFile(path.join(here, '../../src/content/ask-demo.json'), 'utf8'));
  let identity = null;

  const previewAndMedia = appPreviewData({ project, repo, mathText: demo.step }).then(async ({ indexes, math }) => {
    const files = await mediaFiles(project, indexes);
    return { indexes, math, files };
  });

  const [bundle, katexCss, appCss, katexJs, template, shimMin, askMin, preview] = await Promise.all([
    build({
      entryPoints: [path.join(app, 'runtime/shell/start.mjs')], bundle: true, format: 'esm', write: false,
      minify: true, target: 'es2022', legalComments: 'none',
      plugins: [inlineDataImages(app, value => { identity = value; })], logLevel: 'silent',
    }),
    readFile(path.join(app, 'assets/katex/katex.min.css'), 'utf8').then(css => inlineUrls(css, path.join(app, 'assets/katex'))),
    readFile(path.join(app, 'styles.css'), 'utf8')
      .then(css => transform(css, { loader: 'css', minify: true, logLevel: 'silent' }))
      .then(({ code }) => inlineUrls(code, app)),
    readFile(path.join(app, 'assets/katex/katex.min.js'), 'utf8'),
    readFile(path.join(app, 'index.html'), 'utf8'),
    transform(SHIM, { loader: 'js', minify: true, target: 'es2022', legalComments: 'none', logLevel: 'silent' }),
    readFile(path.join(here, 'ask-demo-frame.js'), 'utf8')
      .then(code => transform(code, { loader: 'js', minify: true, target: 'es2022', legalComments: 'none', logLevel: 'silent' })),
    previewAndMedia,
  ]);

  const { indexes, math, files } = preview;
  demo.math = math;
  if (identity == null) {
    identity = JSON.parse((await readFile(path.join(app, 'data.mjs'), 'utf8')).match(/"identity":("[^"]+")/)[1]);
  }
  const css = katexCss + appCss;
  const body = template.slice(template.indexOf('<body>') + 6, template.indexOf('</body>'));
  const js = bundle.outputFiles[0].text;
  const filesJson = JSON.stringify(files);
  // A srcdoc page otherwise inherits the tour page's base URL: its '#' links would load the tour
  // into the frame and history.replaceState('#...') would throw.
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><base href="about:srcdoc">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light dark">
<title>Course</title><style>${css}</style>
<script type="application/json" id="app-files">${scriptJson(filesJson)}</script>
<script type="application/json" id="app-indexes">${script(indexes)}</script>
<script type="application/json" id="app-identity">${script(identity)}</script>
<script type="application/json" id="ask-demo">${script(demo)}</script>
<script>${inlineScript(shimMin.code)}</script><script>${inlineScript(askMin.code)}</script><script>${inlineScript(katexJs)}</script>
<script type="module">${inlineScript(js)}</script>
</head><body>${body}</body></html>`;
  const result = { html, sizes: { total: html.length, script: js.length, css: css.length, media: filesJson.length } };

  if (cacheFile) {
    await mkdir(path.dirname(cacheFile), { recursive: true });
    const temp = `${cacheFile}.${process.pid}.${Math.random().toString(36).slice(2)}.tmp`;
    await writeFile(temp, JSON.stringify(result)).then(() => rename(temp, cacheFile)).catch(() => rm(temp, { force: true }).catch(() => {}));
  }
  return result;
}
