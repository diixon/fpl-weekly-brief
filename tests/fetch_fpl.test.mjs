import assert from 'node:assert/strict';
import test from 'node:test';
import { loadSnippet } from './harness.mjs';

const { fetchFpl, retryDelay, ApiUnavailableError } = loadSnippet('fetch_fpl.js');
const payload = { elements: [{ id: 1 }], events: [{ id: 1 }], teams: [{ id: 1 }] };

test('retryDelay stays under the exponential ceiling and inside the cap', () => {
  const cfg = { baseDelayMs: 500, capDelayMs: 8000 };
  assert.equal(retryDelay(1, cfg, () => 0), 0);
  assert.equal(retryDelay(1, cfg, () => 0.999), 499);
  assert.equal(retryDelay(2, cfg, () => 0.5), 500);
  assert.equal(retryDelay(9, cfg, () => 0.999), 7992);
});

test('a transient failure is retried and the attempt count is reported', async () => {
  let calls = 0;
  const sleeps = [];
  const result = await fetchFpl({
    url: 'https://example.invalid',
    timeoutMs: 1000,
    retry: { maxAttempts: 3, baseDelayMs: 100, capDelayMs: 1000 },
    random: () => 0.5,
    sleep: async (ms) => sleeps.push(ms),
    request: async () => {
      calls += 1;
      if (calls < 3) throw new Error('ECONNRESET');
      return { body: payload, statusCode: 200 };
    },
  });
  assert.equal(result.attempts, 3);
  assert.equal(calls, 3);
  assert.deepEqual(sleeps, [50, 100]);
});

test('every attempt failing raises ApiUnavailableError with the attempt count', async () => {
  await assert.rejects(
    fetchFpl({
      url: 'https://example.invalid',
      retry: { maxAttempts: 2, baseDelayMs: 10, capDelayMs: 10 },
      random: () => 0,
      sleep: async () => {},
      request: async () => { throw new Error('503'); },
    }),
    (error) => error instanceof ApiUnavailableError && error.attempts === 2,
  );
});

test('a response without elements is a failure, not a silent empty run', async () => {
  await assert.rejects(
    fetchFpl({
      url: 'https://example.invalid',
      retry: { maxAttempts: 1 },
      sleep: async () => {},
      request: async () => ({ body: { events: [], teams: [] }, statusCode: 200 }),
    }),
    /no elements array/,
  );
});
