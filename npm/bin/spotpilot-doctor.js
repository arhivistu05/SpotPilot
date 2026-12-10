#!/usr/bin/env node
'use strict';

const { launch } = require('../lib/run');
launch('cli', ['doctor', ...process.argv.slice(2)]);
