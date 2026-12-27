import assert from 'node:assert/strict';
import test from 'node:test';
import { requireWindowsJourney } from '../package-fixtures.mjs';

test('WSL requires all Windows journey evidence on one browser', () => {
  const full = { windowsHost: true, platform: 'Win32', studyCoverage: 'full', pipeTransport: true,
    encryptedSession: true, savedProfile: true, studyWebsite: { passed: true } };
  const smoke = { ...full, studyCoverage: 'smoke' };
  const check = browsers => requireWindowsJourney({ wsl: true, browsers });
  assert.throws(() => requireWindowsJourney(null));
  assert.throws(() => requireWindowsJourney({ wsl: false, browsers: [full] }));
  for (const key of Object.keys(full)) assert.throws(() => check([smoke, { ...full, [key]: null }]));
  assert.throws(() => check([{ ...full, windowsHost: false, platform: 'Linux' }]));
  assert.throws(() => check([{ ...full, studyWebsite: { passed: false } }]));
  check([full, smoke]);
});
