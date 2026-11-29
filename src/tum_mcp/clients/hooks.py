"""Package native course completion guards with the pinned backend."""

import base64
import json

from tum_mcp.clients.hosts import StdioLaunch


def script_command(path: str) -> str:
    """Keep user paths out of shell interpolation on POSIX, cmd and PowerShell."""
    encoded = base64.b64encode(path.encode()).decode("ascii")
    return (
        "node -e \"process.argv.splice(1,0,'course-task');"
        "import('node:url').then(m=>import(m.pathToFileURL("
        f"Buffer.from('{encoded}','base64').toString()).href))\" --"
    )


# Answers a completion event without starting Python when no workspace (or folder directly
# inside one) holds a course task; that is what the backend would answer. Roots resolve like
# Python's Path.resolve(). Only plain absolute POSIX roots with no arguments or one
# `--event NAME` pair qualify; Windows, a backend in WSL and every other shape go to the backend.
QUIET = """
function quiet(input) {
  if (host === 'antigravity' || !local || process.platform === 'win32') return false;
  const given = process.argv.slice(2);
  if (given.length && !(given.length === 2 && given[0] === '--event')) return false;
  // Leave anything Python's json.loads may reject to it: long digit runs (over 4,300 digits),
  // a byte-order mark (kept by the decoder), large input and deep nesting.
  if (input.length > 65536 || /[0-9]{4000}/.test(input)) return false;
  if ((input.match(/[[{]/g) || []).length > 64) return false;
  let payload;
  try { payload = JSON.parse(input); } catch { return false; }
  if (!payload || typeof payload !== 'object') return false;
  const event = given[1] || payload.hook_event_name || 'Stop';
  // Python cannot encode a lone surrogate in a path; JavaScript would silently replace it.
  const whole = text => typeof text === 'string' && text.isWellFormed();
  if (!whole(event)) return false;
  if (['SessionStart', 'sessionStart', 'UserPromptSubmit'].includes(event)) return false;
  const roots = host === 'cursor' ? payload.workspace_roots : [payload.cwd];
  if (!Array.isArray(roots) || !roots.length || !roots.every(whole)) {
    return false;
  }
  const missing = path => {
    try { lstatSync(path); return false; } catch (error) {
      return ['ENOENT', 'ENOTDIR'].includes(error.code);
    }
  };
  // A folder is clear when it has no .tum-mcp entry, or a real .tum-mcp folder without task.json.
  const clear = folder => {
    const state = join(folder, '.tum-mcp');
    if (missing(state)) return true;
    let entry;
    try { entry = lstatSync(state); } catch { return false; }
    return entry.isDirectory() && !entry.isSymbolicLink() && missing(join(state, 'task.json'));
  };
  for (const path of roots) {
    if (!path.startsWith('/') || path.startsWith('//')) return false;
    let root;
    try { root = realpathSync.native(path); } catch { return false; }
    if (!clear(root)) return false;
    let names;
    try { names = readdirSync(root); } catch { return false; }
    if (!names.every(name => clear(join(root, name)))) return false;
  }
  return true;
}
"""


def launcher(launch: StdioLaunch, host: str) -> bytes:
    return (
        "import { spawn } from 'node:child_process';\n"
        "import { lstatSync, readdirSync, realpathSync } from 'node:fs';\n"
        "import { join } from 'node:path';\n"
        f"const host = {json.dumps(host)};\n"
        f"const local = {json.dumps(launch.command != 'wsl.exe')};\n"
        f"{QUIET}"
        "const chunks = [];\n"
        "for await (const chunk of process.stdin) chunks.push(chunk);\n"
        "const input = Buffer.concat(chunks);\n"
        # Only plain ASCII reads the same in Python under every locale; other bytes go to Python.
        "const plain = byte => (byte > 0x1f && byte < 0x7f) || [9, 10, 13].includes(byte);\n"
        "const text = input.every(plain) ? input.toString('ascii') : null;\n"
        "if (text !== null && quiet(text)) { process.stdout.write('{}\\n'); process.exit(0); }\n"
        "const env = { ...process.env }; delete env.PYTHONPATH; delete env.PYTHONHOME;\n"
        f"Object.assign(env, {json.dumps(dict(launch.environment))});\n"
        f"const child = spawn({json.dumps(launch.command)}, "
        f"[...{json.dumps([*launch.arguments[:-1], 'study', 'task', 'hook', '--host', host])}, "
        "...process.argv.slice(2)], "
        "{ env, stdio: ['pipe', 'inherit', 'inherit'], shell: false });\n"
        "child.stdin.on('error', () => {});\n"
        "child.stdin.end(input);\n"
        "for (const signal of ['SIGINT', 'SIGTERM']) "
        "process.on(signal, () => child.kill(signal));\n"
        "child.on('error', () => { console.error('Course task guard could not start.'); "
        "process.exitCode = 2; });\n"
        "child.on('exit', code => { process.exitCode = code ?? 1; });\n"
    ).encode()
