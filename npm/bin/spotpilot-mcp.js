#!/usr/bin/env node
'use strict';

const { launch } = require('../lib/run');
launch('mcp', process.argv.slice(2));
