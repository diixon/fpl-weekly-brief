#!/usr/bin/env node
// Runs a workflow snippet outside n8n.
// scripts/run_local.py calls this, so the SQL harness exercises the same JavaScript
// the workflow runs. Without it the two paths would drift and the local numbers would
// stop meaning anything about the deployed workflow.
//
// stdin:  {"fn": "fetchFpl", "args": {...}}  or  {"steps": [{"fn": ..., "args": ...}, ...]}
// stdout: {"result": ...}                    or  {"results": [...]}
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const NODES = path.join(HERE, '..', 'workflow', 'nodes');

const FILES = {
  fetchFpl: 'fetch_fpl.js',
  pickGameweek: 'pick_gameweek.js',
  shouldPublish: 'pick_gameweek.js',
  buildPrompt: 'build_prompt.js',
  parseCompletion: 'build_prompt.js',
  compose: 'compose.js',
  slackPayload: 'slack_payload.js',
};

async function httpRequest(options) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeout || 30000);
  try {
    const response = await fetch(options.url, {
      method: options.method || 'GET',
      headers: options.headers || {},
      body: options.body,
      signal: controller.signal,
    });
    const text = await response.text();
    let body;
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
    if (!response.ok) {
      const error = new Error(`HTTP ${response.status} from ${options.url}`);
      error.statusCode = response.status;
      throw error;
    }
    return { body, statusCode: response.status };
  } finally {
    clearTimeout(timer);
  }
}

function loadSnippet(file) {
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

async function runStep(step) {
  const file = FILES[step.fn];
  if (!file) {
    throw new Error(`unknown snippet ${step.fn}; known: ${Object.keys(FILES).join(', ')}`);
  }
  const exports = loadSnippet(file);
  const fn = exports[step.fn];
  if (typeof fn !== 'function') {
    throw new Error(`${file} does not export ${step.fn}`);
  }
  return fn.call({ helpers: { httpRequest } }, step.args || {});
}

async function main() {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  if (Array.isArray(input.steps)) {
    const results = [];
    for (const step of input.steps) {
      results.push(await runStep(step));
    }
    process.stdout.write(JSON.stringify({ results }));
    return;
  }
  const result = await runStep(input);
  process.stdout.write(JSON.stringify({ result }));
}

main().catch((error) => {
  process.stderr.write(`${error.name}: ${error.message}\n`);
  process.exit(1);
});
