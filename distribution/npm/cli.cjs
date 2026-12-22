#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const pkg = require('./package.json');

function fail(message) {
  console.error('libresbx: ' + message);
  process.exit(1);
}

if (typeof process.execve !== 'function') {
  fail('Use Node.js 22.15+ or 24+ with process.execve support.');
}
let target = process.platform + '-' + process.arch;
if (process.platform === 'linux') {
  const glibc = process.report.getReport().header.glibcVersionRuntime;
  const [major, minor] = (glibc || '0.0').split('.').map(Number);
  if (!(major > 2 || (major === 2 && minor >= 28))) {
    fail('Linux requires glibc 2.28 or newer.');
  }
  target += '-gnu';
}
const name = '@lirazsiri/libresbx-' + target;
if (!Object.hasOwn(pkg.optionalDependencies, name)) {
  fail('Use an Apple silicon Mac or x64/ARM64 Linux with KVM.');
}

let manifest;
try {
  manifest = require.resolve(name + '/package.json');
} catch {
  fail('Missing ' + name + '. Reinstall LibreSBX with optional dependencies enabled.');
}
const platform = JSON.parse(fs.readFileSync(manifest, 'utf8'));
if (platform.name !== name || platform.version !== pkg.version) {
  fail('Platform package and launcher versions differ. Reinstall LibreSBX.');
}

const python = path.join(path.dirname(manifest), 'python', 'bin', 'python3');
const code = 'from libresbx.cli import main; raise SystemExit(main())';
try {
  process.execve(python, [python, '-I', '-c', code, ...process.argv.slice(2)], process.env);
} catch (error) {
  fail('Cannot start the packaged Python runtime. ' + error.message);
}
