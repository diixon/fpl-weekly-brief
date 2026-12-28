import assert from 'node:assert/strict';
import test from 'node:test';
import { loadSnippet } from './harness.mjs';

const { pickGameweek, shouldPublish } = loadSnippet('pick_gameweek.js');
const events = [
  { id: 15, finished: true, deadline_time: '2026-12-12T11:00:00Z' },
  { id: 16, finished: true, deadline_time: '2026-12-19T11:00:00Z' },
  { id: 17, finished: false, deadline_time: '2026-12-26T11:00:00Z' },
];

test('picks the newest finished gameweek', () => {
  const picked = pickGameweek({ payload: { events }, now: '2026-12-28T00:00:00Z' });
  assert.equal(picked.gameweek, 16);
});

test('ignores a gameweek whose deadline has not passed', () => {
  const picked = pickGameweek({ payload: { events }, now: '2026-12-18T00:00:00Z' });
  assert.equal(picked.gameweek, 15);
});

test('reports nothing when no gameweek has finished', () => {
  const picked = pickGameweek({ payload: { events: [] }, now: '2026-12-28T00:00:00Z' });
  assert.equal(picked.gameweek, null);
  assert.match(picked.reason, /no finished gameweek/);
});

test('a gameweek already published is not published again', () => {
  assert.equal(shouldPublish({ gameweek: 16, lastPublishedGameweek: 16 }).publish, false);
  assert.equal(shouldPublish({ gameweek: 16, lastPublishedGameweek: 15 }).publish, true);
  assert.equal(shouldPublish({ gameweek: null, lastPublishedGameweek: 15 }).publish, false);
});
