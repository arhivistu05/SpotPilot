#!/usr/bin/env node
'use strict';

const { launch } = require('../lib/run');
launch('cli', ['uninstall', ...process.argv.slice(2)]);
