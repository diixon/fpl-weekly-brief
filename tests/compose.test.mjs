import assert from 'node:assert/strict';
import test from 'node:test';
import { loadSnippet } from './harness.mjs';

const { compose, templateBrief, validateBrief } = loadSnippet('compose.js');
const { splitForSlack, SLACK_SECTION_LIMIT } = loadSnippet('slack_payload.js');

const metrics = {
  season: '2026/27', gameweek: 16, gameweek_name: 'Gameweek 16',
  official_average_score: 68, squad_size: 691, players_with_event_row: 686,
  players_with_minutes: 310, players_blanked: 381, points_total: 921,
  points_average: 3, points_best: 18, notable_price_moves: 1,
  thresholds: { notable_price_move: 0.2 },
  top_scorers: [{ name: 'Barnes', team: 'Newcastle', position: 'MID', points: 18, price: 6.7, minutes: 90 }],
  price_risers: [{ name: 'Joao Pedro', team: 'Chelsea', price: 7.7, change: 0.2 }],
  price_fallers: [], most_transferred_in: [], most_transferred_out: [], flagged_players: [],
  data_quality: { price_delta_comparable: 0, price_delta_mismatched: 0, price_delta_mismatch_pct: 0, alert: false },
};

test('the fallback brief carries the measured numbers and no placeholder', () => {
  const result = compose({ metrics, mode: 'fallback', maxWords: 180 });
  assert.equal(result.model_mode, 'fallback');
  assert.match(result.body_md, /691 players/);
  assert.match(result.body_md, /Barnes/);
  assert.match(result.body_md, /3\.0 per player/);
  assert.doesNotMatch(result.body_md, /undefined|NaN|\[object Object\]/);
});

test('with no earlier gameweek the price check is reported as not applicable, not as zero', () => {
  const body = templateBrief(metrics);
  assert.match(body, /No earlier gameweek is staged/);
});

test('a model answer passes through unchanged', () => {
  const item = { choices: [{ message: { content: 'Gameweek 16 produced 921 points.' } }] };
  const result = compose({ metrics, mode: 'live', modelName: 'test-model', item, maxWords: 180 });
  assert.equal(result.model_mode, 'live');
  assert.equal(result.body_md, 'Gameweek 16 produced 921 points.');
});

test('a failed model call falls back and says why', () => {
  const result = compose({
    metrics, mode: 'live', modelName: 'test-model', maxWords: 180,
    item: { error: { message: 'HTTP 429' } },
  });
  assert.equal(result.model_mode, 'fallback_after_model_error');
  assert.match(result.fallback_reason, /HTTP 429/);
  assert.match(result.body_md, /691 players/);
});

test('a model answer containing an unresolved value is rejected', () => {
  const item = { choices: [{ message: { content: 'Barnes scored undefined points.' } }] };
  const result = compose({ metrics, mode: 'live', item, maxWords: 180 });
  assert.equal(result.model_mode, 'fallback_after_model_error');
  assert.match(result.fallback_reason, /unresolved value/);
});

test('the validator rejects an empty brief', () => {
  assert.equal(validateBrief('   ', 180).ok, false);
});

test('slack sections stay under the limit and nothing is dropped', () => {
  const paragraph = 'x'.repeat(1000);
  const chunks = splitForSlack([paragraph, paragraph, paragraph, paragraph].join('\n\n'));
  assert.ok(chunks.length > 1);
  for (const chunk of chunks) assert.ok(chunk.length <= SLACK_SECTION_LIMIT);
  assert.equal(chunks.join('\n\n'), [paragraph, paragraph, paragraph, paragraph].join('\n\n'));
});
