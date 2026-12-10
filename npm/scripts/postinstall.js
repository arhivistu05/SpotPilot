#!/usr/bin/env node
'use strict';

const { spawnSync } = require('child_process');
const { findPython, INSTALL, SPEC } = require('../lib/run');

const log = (message) => process.stderr.write(`[spotpilot-mcp] ${message}\n`);

function available(cmd) {
  const result = spawnSync(cmd, ['--version'], { windowsHide: true });
  return !result.error && result.status === 0;
}

function main() {
  const py = findPython();
  const forced = process.env.SPOTPILOT_FORCE_INSTALL === '1';

  if (py && py.hasModule && !forced) {
    log('pachetul Python spotpilot e deja instalat. Urmatorul pas: spotpilot login');
    return;
  }
  if (!py) {
    log('nu gasesc Python 3.10+. Instaleaza-l si apoi ruleaza: npm rebuild -g spotpilot-mcp');
    return;
  }

  if (available('pipx')) {
    const res = spawnSync('pipx', ['install', '--force', SPEC], { stdio: 'inherit', windowsHide: true });
    if (res.status === 0) {
      log('gata. Ruleaza: spotpilot login && spotpilot install');
      return;
    }
  }
  log(`poti instala pachetul Python manual cu: ${INSTALL}`);
}

main();
