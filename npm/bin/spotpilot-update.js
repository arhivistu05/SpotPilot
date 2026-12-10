#!/usr/bin/env node
'use strict';

const { launch } = require('../lib/run');
launch('cli', ['update', ...process.argv.slice(2)]);
