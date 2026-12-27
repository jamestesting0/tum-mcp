// Calls into the tum-mcp package so the website reuses its own logic instead of copying it.
import { execFile } from 'node:child_process';
import { constants } from 'node:fs';
import { access } from 'node:fs/promises';
import path from 'node:path';
import { promisify } from 'node:util';

const run = promisify(execFile);

async function python({ repo, code, args = [] }) {
  const venv = path.join(repo, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
  const options = { cwd: repo, maxBuffer: 64 * 1024 * 1024 };
  if (await access(venv, constants.X_OK).then(() => true, () => false)) {
    const { stdout } = await run(venv, ['-c', code, ...args], options);
    return stdout;
  }
  const { stdout } = await run('uv', ['run', '--no-sync', '--project', repo, '--quiet', 'python', '-c', code, ...args], options);
  return stdout;
}

/** Media indexes and compiled inline math in a single Python invocation. */
export async function appPreviewData({ project, repo, mathText }) {
  const code = [
    'import json, sys',
    'from pathlib import Path',
    'from tum_mcp.course.app.build import _inline_math',
    'from tum_mcp.course.media.audio_app import preview_index as audio',
    'from tum_mcp.course.media.video_project import preview_index as videos',
    'project = Path(sys.argv[1])',
    "print(json.dumps({'indexes': {'audio': audio(project), 'videos': videos(project)}, 'math': _inline_math(sys.argv[2])}))",
  ].join('\n');
  return JSON.parse(await python({ repo, code, args: [project, mathText] }));
}

/** MathML for the inline math in a text, as `tum-mcp study build` compiles it into `inlineMath`. */
export async function inlineMath({ repo, text }) {
  const code = [
    'import json, sys',
    'from tum_mcp.course.app.build import _inline_math',
    'print(json.dumps(_inline_math(sys.argv[1])))',
  ].join('\n');
  return JSON.parse(await python({ repo, code, args: [text] }));
}

/** The media indexes the local preview (`tum-mcp study`) serves for a course project. */
export async function previewIndexes({ project, repo }) {
  const code = [
    'import json, sys',
    'from pathlib import Path',
    'from tum_mcp.course.media.audio_app import preview_index as audio',
    'from tum_mcp.course.media.video_project import preview_index as videos',
    'project = Path(sys.argv[1])',
    "print(json.dumps({'audio': audio(project), 'videos': videos(project)}))",
  ].join('\n');
  return JSON.parse(await python({ repo, code, args: [project] }));
}

export async function mediaDrift({ project, repo }) {
  const code = [
    'import json, sys',
    'from pathlib import Path',
    'from tum_mcp.course.app.build import load_state, read_content',
    'from tum_mcp.course.media.inventory import discover',
    'root = Path(sys.argv[1])',
    'inventory = discover(root, load_state(root), read_content(root))',
    'print(json.dumps({row.item: row.stale for row in inventory.items if row.stale}))',
  ].join('\n');
  return JSON.parse(await python({ repo, code, args: [project] }));
}
