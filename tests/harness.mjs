// Loads a workflow snippet into a VM the way n8n does: the file body runs, then the
// exported function is called with a `this` that provides the node helpers.
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const NODES = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'workflow', 'nodes');

export function loadSnippet(file) {
  const code = fs.readFileSync(path.join(NODES, file), 'utf8');
  const context = vm.createContext({
    module: { exports: {} },
    console,
    Date,
    JSON,
    Math,
    Number,
    String,
    Boolean,
    Array,
    Object,
    Error,
    Intl,
    Promise,
    setTimeout,
    clearTimeout,
  });
  vm.runInContext(code, context, { filename: file });
  return context.module.exports;
}
