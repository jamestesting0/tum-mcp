import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { packageName, packedRelease, releaseVersion } from '../npm-command.mjs';

const { version } = JSON.parse(readFileSync(new URL('../../package.json', import.meta.url)));

test('npm view must identify one version for the latest tag', () => {
  assert.equal(releaseVersion(version), version);
  assert.equal(releaseVersion([version]), version);
  for (const bad of [null, {}, [], [null], [[version]], [version, version]]) {
    assert.throws(() => releaseVersion(bad), /invalid package version/);
  }
});

test('pack metadata must identify exactly one matching local archive', () => {
  const entry = { name: packageName, version, filename: 'release.tgz' };
  assert.equal(packedRelease([entry], version), entry);
  assert.equal(packedRelease({ [packageName]: entry }, version), entry);
  for (const bad of [null, [], [entry, entry], { other: entry }, { [packageName]: entry, other: entry },
    [{ ...entry, name: 'other' }], { [packageName]: { ...entry, version: 'wrong' } },
    ...[undefined, '../release.tgz', '..\\release.tgz', 'C:release.tgz', ''].map(filename => [{ ...entry, filename }])]) {
    assert.throws(() => packedRelease(bad, version), /metadata/);
  }
});

test('package file selection includes the backend and excludes private workspace data', () => {
  const directory = mkdtempSync(join(tmpdir(), 'tum-mcp-pack-'));
  try {
    assert.ok(process.env.npm_execpath, 'Run through npm test to locate npm portably.');
    const result = spawnSync(process.execPath, [process.env.npm_execpath, 'pack', '--dry-run', '--ignore-scripts', '--pack-destination', directory, '--json'], { encoding: 'utf8' });
    assert.equal(result.status, 0, result.stderr);
    const packed = packedRelease(JSON.parse(result.stdout), version);
    const paths = packed.files.map(item => item.path);
    for (const name of ['lock.mjs', 'npm-command.mjs', 'package-manager.mjs']) assert.ok(paths.includes(`npm/${name}`));
    assert.ok(paths.includes('npm/backend/manifest.json'));
    assert.ok(paths.includes('npm/backend/requirements.txt'));
    assert.equal(paths.filter(path => /^npm\/backend\/.+\.whl$/.test(path)).length, 1);
    assert.ok(paths.includes('docs/tum-mcp.md'));
    assert.ok(paths.includes('docs/setup.md'));
    assert.ok(!paths.includes('docs/DESIGN.md'));
    assert.ok(!paths.some(path => path.startsWith('docs/local/')));
    assert.ok(!paths.includes('AGENTS.md') && !paths.includes('docs/tum-mcp-handoff.md'), 'Local agent notes must not enter the npm artifact.');
    assert.ok(!paths.includes('docs/credential-storage-options.md') && !paths.includes('docs/release-workflow.yml.example'), 'Background notes and draft workflows must not enter the npm artifact.');
    assert.ok(paths.every(path => !/(^|\/)(?:\.env|\.npmrc|\.tum-mcp|\.study|session\.enc|credentials|output|tmp|node_modules)(?:\/|$)/.test(path)));
    assert.ok(!paths.some(path => path.startsWith('src/') || path.startsWith('tests/')));
  } finally { rmSync(directory, { recursive: true, force: true }); }
});
