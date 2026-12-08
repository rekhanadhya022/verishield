// Formalise FRETish requirements with NASA FRET's own semantics code.
//
// Input  (stdin): JSON array of FRETish strings.
// Output (stdout): JSON array, one object per input:
//   { ok: true,  pt: "...", ft: "...", ftInf: "...", variables: [...] }
//   { ok: false, error: "..." }
//
// FRET source is loaded unchanged from ../tools/fret (pinned in tools/VERSIONS.md).

const path = require('path');

// antlr4@4.8.0 triggers harmless "circular dependency" warnings on new Node versions.
process.removeAllListeners('warning');

const FRET_APP = path.resolve(__dirname, '..', 'tools', 'fret', 'fret-electron', 'app');

require('@babel/register')({
  cwd: __dirname,
  babelrc: false,
  configFile: false,
  only: [(file) => file.startsWith(FRET_APP)],
  presets: [
    [require.resolve('@babel/preset-env'), { modules: 'commonjs', targets: { node: 'current' } }],
    require.resolve('@babel/preset-flow'),
  ],
  plugins: [require.resolve('babel-plugin-add-module-exports')],
  cache: false,
});

// FRET's code resolves its npm packages from its own folder; point Node at ours.
const Module = require('module');
const ownModules = path.join(__dirname, 'node_modules');
const origResolve = Module._resolveFilename;
Module._resolveFilename = function (request, parent, ...rest) {
  try {
    return origResolve.call(this, request, parent, ...rest);
  } catch (err) {
    if (request.startsWith('.') || path.isAbsolute(request)) throw err;
    return origResolve.call(this, request, { ...parent, paths: [ownModules] }, ...rest);
  }
};

const { compile } = require(path.join(FRET_APP, 'parser', 'FretSemantics.js'));

function formalize(text) {
  try {
    const res = compile(text);
    const s = res.collectedSemantics;
    if (!s) {
      return { ok: false, error: String(res.parseErrors || 'parse failed') };
    }
    return {
      ok: true,
      pt: s.ptExpanded,
      ft: s.ftExpanded,
      ftInf: s.ftInfAUExpanded,
      variables: s.variables || [],
    };
  } catch (err) {
    return { ok: false, error: String(err && err.message ? err.message : err) };
  }
}

let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => { input += chunk; });
process.stdin.on('end', () => {
  const texts = JSON.parse(input.replace(/^﻿/, '') || '[]');
  process.stdout.write(JSON.stringify(texts.map(formalize)));
});
