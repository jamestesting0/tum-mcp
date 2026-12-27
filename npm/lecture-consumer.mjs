import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export function lectureLifecycle(root, command) {
  const installed = JSON.parse(command(['install', 'lecture', '--no-asr', '--json']));
  assert.equal(installed.enabled, true);
  const destination = join(root, 'lecture-export');
  command(['skills', 'export', destination]);
  const installedSkills = readdirSync(destination).length;
  assert.equal(installedSkills, 8);
  for (const name of ['SKILL.md', 'agents/openai.yaml', 'references/sources.md', 'references/authoring.md', 'references/content.md', 'references/verification.md']) {
    assert.ok(existsSync(join(destination, 'prepare-lecture', name)));
  }
  const project = join(root, 'optional-lecture-course');
  command(['study', 'demo', project, '--lectures']);
  const indexPath = join(project, 'app/lectures/lectures.json');
  const index = JSON.parse(readFileSync(indexPath, 'utf8'));
  const notes = new Map([
    indexPath,
    ...index.lectures.map(key => join(project, 'app/lectures/lectures', `${key}.json`)),
  ].map(path => [path, readFileSync(path)]));
  const payload = JSON.parse(readFileSync(join(project, 'app/data.mjs'), 'utf8').slice('export default '.length).trim().replace(/;$/, ''));
  assert.deepEqual(payload.workspaces, ['study', 'exercises', 'lectures', 'exam']);
  const image = join(project, 'app', payload.lectures.lectures[0].highlights[0].thumbnail.asset);
  assert.ok(readFileSync(image).subarray(0, 8).equals(Buffer.from([137,80,78,71,13,10,26,10])));
  const customized = command(['skills', 'customize', 'prepare-lecture']).trim();
  const entry = join(customized, 'SKILL.md');
  writeFileSync(entry, readFileSync(entry, 'utf8') + '\nPersonal lecture preference.\n');
  // All three independently optional extensions survive updates and exports together.
  command(['install', 'audio-notes']);
  command(['install', 'video-notes']);
  command(['update', '--local']);
  const all = JSON.parse(command(['skills', 'validate', '--json']));
  assert.equal(all.checked_skills.length, 10);
  assert.deepEqual(all.errors, []);
  const doctor = JSON.parse(command(['doctor', '--static', '--json']));
  assert.equal(doctor.extensions.find(row => row.label === 'Video Notes').state, 'Enabled');
  const customExport = join(root, 'lecture-custom-export');
  command(['skills', 'export', customExport]);
  assert.match(readFileSync(join(customExport, 'prepare-lecture/SKILL.md'), 'utf8'), /Personal lecture preference/);
  // Removing each optional extension leaves the remaining extensions, notes and customizations intact.
  command(['uninstall', 'video-notes']);
  command(['uninstall', 'audio-notes']);
  const removed = JSON.parse(command(['uninstall', 'lecture', '--json']));
  assert.equal(removed.enabled, false);
  const after = JSON.parse(command(['skills', 'validate', '--json']));
  assert.equal(after.checked_skills.length, 7);
  assert.deepEqual(after.errors, []);
  for (const [path, before] of notes) assert.ok(readFileSync(path).equals(before));
  assert.ok(existsSync(image));
  assert.match(readFileSync(entry, 'utf8'), /Personal lecture preference/);
  return { base_skills: after.checked_skills.length, installed_skills: installedSkills, all_extensions_skills: all.checked_skills.length, update_preserved: true, notes_and_customization_preserved: true };
}
