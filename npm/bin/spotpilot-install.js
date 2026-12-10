#!/usr/bin/env node
'use strict';

const { launch } = require('../lib/run');
launch('cli', ['install', ...process.argv.slice(2)]);
