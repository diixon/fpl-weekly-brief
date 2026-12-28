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

test('a snapshot that changed values says how many, and rebuilds from the corrected one', () => {
    const corrected = { ...metrics, corrections: { total: 3, players: 2, by_field: { total_points: 2, minutes: 1 } } };
  const { body_md: body } = compose({ metrics: corrected, mode: 'fallback', maxWords: 180 });
  assert.match(body, /changed 3 values on 2 players/);
  assert.match(body, /total_points \(2\)/);
  assert.match(body, /ops\.correction/);
  assert.doesNotMatch(body, /rebuilt from the corrected snapshot/);
});

test('a snapshot with nothing changed says so instead of omitting the section', () => {
    const quiet = { ...metrics, corrections: { total: 0, players: 0, by_field: {} } };
  const { body_md: body } = compose({ metrics: quiet, mode: 'fallback', maxWords: 180 });
  assert.match(body, /Nothing moved/);
  assert.doesNotMatch(body, /changed 0 values/);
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

test('a model answer that states a figure the metrics do not contain is rejected', () => {
  // A real qwen2.5:0.5b answer invented "a coverage percentage of 99.3%".
  const invented = 'Gameweek 16 produced 921 points, with a coverage percentage of 99.3%.';
  const result = compose({ metrics, mode: 'live', maxWords: 180,
    item: { choices: [{ message: { content: invented } }] } });
  assert.equal(result.model_mode, 'fallback_after_model_error');
  assert.match(result.fallback_reason, /figure the metrics do not contain: 99\.3/);
  assert.doesNotMatch(result.body_md, /99\.3/);
});

test('a model answer that names a month is rejected, because the metrics carry no dates', () => {
  const dated = 'The season started on 16th December and Barnes scored 18 points.';
  const result = compose({ metrics, mode: 'live', maxWords: 180,
    item: { choices: [{ message: { content: dated } }] } });
  assert.equal(result.model_mode, 'fallback_after_model_error');
  assert.match(result.fallback_reason, /names a month \(December\)/);
});

test('a model answer that only restates measured figures is accepted', () => {
  const honest = 'Gameweek 16 produced 921 points across 691 players, and Barnes led with 18.';
  const result = compose({ metrics, mode: 'live', maxWords: 180,
    item: { choices: [{ message: { content: honest } }] } });
  assert.equal(result.model_mode, 'live');
  assert.equal(result.body_md, honest);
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
