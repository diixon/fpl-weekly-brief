// Turns the metrics document into the brief text.
// Two producers, one validator: the model when it is configured and answered, the
// template below otherwise. The template reads only fields that exist in
// sql/40_metrics.sql, so a fallback brief is as traceable as a model-written one.

function money(value) {
  return value === null || value === undefined ? 'n/a' : `${Number(value).toFixed(1)}m`;
}

function signed(value) {
  const n = Number(value);
  return `${n > 0 ? '+' : ''}${n.toFixed(1)}`;
}

function count(value) {
  return Number(value || 0).toLocaleString('en-GB');
}

function first(list, fallback) {
  return Array.isArray(list) && list.length > 0 ? list[0] : fallback;
}

function listNames(list, mapper, limit) {
  if (!Array.isArray(list) || list.length === 0) return 'none';
  return list.slice(0, limit).map(mapper).join(', ');
}

function plural(value, singular, pluralForm) {
  const n = Number(value || 0);
  return `${count(n)} ${n === 1 ? singular : pluralForm || `${singular}s`}`;
}

function templateBrief(metrics) {
  const gw = metrics.gameweek;
  const top = first(metrics.top_scorers, null);
  const riser = first(metrics.price_risers, null);
  const faller = first(metrics.price_fallers, null);
  const bought = first(metrics.most_transferred_in, null);
  const sold = first(metrics.most_transferred_out, null);
  const flagged = first(metrics.flagged_players, null);
  const dq = metrics.data_quality || {};
  const officialAverage = metrics.official_average_score;

  const lines = [];
  lines.push(`**${metrics.gameweek_name || `Gameweek ${gw}`}.** ` +
    `${plural(metrics.squad_size, 'player')} are on the books, ${count(metrics.players_with_event_row)} of them ` +
    `have a row for the week, and ${count(metrics.players_with_minutes)} played. ` +
    `The week's ${count(metrics.points_total)} points work out at ${Number(metrics.points_average).toFixed(1)} per player who ` +
    `played${officialAverage === null || officialAverage === undefined ? '' : `, against an official average entry score of ${officialAverage}`}.`);

  if (top) {
    lines.push(`**Top of the pile.** ${top.name} (${top.team}, ${top.position}) led the week with ` +
      `${plural(top.points, 'point')} in ${count(top.minutes)} minutes at ${money(top.price)}. ` +
      `Next: ${listNames(metrics.top_scorers.slice(1), (p) => `${p.name} ${p.points}`, 3)}.`);
  } else {
    lines.push('**Top of the pile.** No player has a points row for this gameweek.');
  }

  if (riser || faller) {
    const riserText = riser ? `${riser.name} ${signed(riser.change)} to ${money(riser.price)}` : 'nobody rose';
    const fallerText = faller ? `${faller.name} ${signed(faller.change)} to ${money(faller.price)}` : 'nobody fell';
    lines.push(`**Prices.** ${plural(metrics.notable_price_moves, 'player')} moved by at least ` +
      `${metrics.thresholds ? metrics.thresholds.notable_price_move : ''}m. Biggest riser: ${riserText}. ` +
      `Biggest faller: ${fallerText}.`);
  }

  if (bought || sold) {
    const boughtText = bought ? `${bought.name} (net ${count(bought.net_managers)})` : 'nobody';
    const soldText = sold ? `${sold.name} (net ${count(sold.net_managers)})` : 'nobody';
    lines.push(`**Managers.** Most bought: ${boughtText}. Most sold: ${soldText}.`);
  }

  if (flagged) {
    const chance = flagged.chance_next === null || flagged.chance_next === undefined
      ? flagged.status
      : `${flagged.status}, ${flagged.chance_next}% chance next round`;
    lines.push(`**Watch.** ${listNames(metrics.flagged_players, (p) => p.name, 3)} are flagged. ` +
      `${flagged.name} is the most owned of them (${chance}).`);
  }

  const corr = metrics.corrections || {};
  if (Number(corr.total || 0) > 0) {
    const fields = Object.entries(corr.by_field || {})
      .map(([field, n]) => `${field} (${count(n)})`)
      .join(', ');
    lines.push(`**Corrections.** The API changed ${plural(corr.total, 'value')} on ` +
      `${plural(corr.players, 'player')} after this gameweek was first recorded: ${fields || 'fields not broken out'}. ` +
      `Each change is kept in ops.correction with its old and new value, so a later run reports the ` +
      `corrected number instead of the one this gameweek first carried.`);
  } else if (corr.total !== undefined && corr.total !== null) {
    lines.push(`**Corrections.** Nothing moved: this snapshot agrees with the previous one for gameweek ${gw} ` +
      `on every field the correction pass checks.`);
  }

  if (dq.price_delta_comparable > 0) {
    lines.push(`**Data note.** The API's published price change and the change between snapshots agree for ` +
      `${count(dq.price_delta_comparable - dq.price_delta_mismatched)} of ${count(dq.price_delta_comparable)} ` +
      `players (${(100 - dq.price_delta_mismatch_pct).toFixed(1)}%). The rest are flagged in marts.gw_delta, ` +
      `because a snapshot taken after the price cycle has moved cannot reproduce the published change.`);
  } else {
    lines.push(`**Data note.** No earlier gameweek is staged, so the snapshot-to-snapshot price check has ` +
      `nothing to compare and is reported as not applicable rather than as zero.`);
  }

  return lines.join('\n\n');
}

// Every number a brief states has to exist in the metrics document. A small local model
// wrote "a coverage percentage of 99.3%" for a gameweek whose data-quality block had no
// such figure; the text read fluently and was wrong. Checking the figures is cheap and it
// is the difference between a brief a reader can trust and one they have to re-derive.
function metricNumbers(value, into) {
  if (value === null || value === undefined) return into;
  if (typeof value === 'number') { into.add(Number(value.toFixed(2))); return into; }
  if (typeof value === 'string') {
    for (const token of value.match(/\d+(?:\.\d+)?/g) || []) into.add(Number(Number(token).toFixed(2)));
    return into;
  }
  if (Array.isArray(value)) { value.forEach((item) => metricNumbers(item, into)); return into; }
  if (typeof value === 'object') { Object.values(value).forEach((item) => metricNumbers(item, into)); }
  return into;
}

function unsupportedFigures(text, metrics) {
  const known = metricNumbers(metrics, new Set());
  const unknown = [];
  for (const token of text.match(/\d+(?:\.\d+)?/g) || []) {
    const value = Number(Number(token).toFixed(2));
    if (!known.has(value)) unknown.push(token);
  }
  return unknown;
}

// A brief is rejected when it is empty, when a template placeholder leaked, when it states
// a figure the metrics do not contain, or when it is so long it would be cut off.
function validateBrief(text, maxWords, metrics) {
  const trimmed = (text || '').trim();
  if (trimmed.length === 0) {
    return { ok: false, reason: 'brief is empty' };
  }
  const bad = ['undefined', 'NaN', '[object Object]', '{{'].find((token) => trimmed.includes(token));
  if (bad) {
    return { ok: false, reason: `brief contains an unresolved value: ${bad}` };
  }
  if (metrics) {
    // The metrics document carries no dates at all, so any month name is written, not read.
    // A second qwen2.5:0.5b answer claimed the season "started on 16th December and ended on
    // 19th December"; every number in it was real, the sentence was still invented.
    const month = trimmed.match(/\b(January|February|March|April|May|June|July|August|September|October|November|December)\b/);
    if (month) {
      return { ok: false, reason: `brief names a month (${month[1]}), and the metrics contain no dates` };
    }
    const unknown = unsupportedFigures(trimmed, metrics);
    if (unknown.length > 0) {
      return { ok: false, reason: `brief states a figure the metrics do not contain: ${unknown.slice(0, 3).join(', ')}` };
    }
  }

  const words = trimmed.split(/\s+/).filter(Boolean).length;
  if (words > maxWords * 2) {
    return { ok: false, reason: `brief is ${words} words, over the ${maxWords * 2} word ceiling` };
  }
  return { ok: true, reason: `${words} words`, words };
}

function compose(args) {
  const metrics = args.metrics || {};
  const maxWords = args.maxWords || 180;
  const item = args.item || null;

  if (args.mode === 'live') {
    const hasError = item && item.error;
    const content = item && item.choices && item.choices[0] && item.choices[0].message
      ? String(item.choices[0].message.content || '').trim()
      : '';
    if (!hasError && content) {
      const check = validateBrief(content, maxWords, metrics);
      if (check.ok) {
        return {
          body_md: content,
          model_mode: 'live',
          model_name: args.modelName || null,
          word_count: check.words,
          fallback_reason: null,
        };
      }
      const fallbackBody = templateBrief(metrics);
      return {
        body_md: fallbackBody,
        model_mode: 'fallback_after_model_error',
        model_name: args.modelName || null,
        word_count: validateBrief(fallbackBody, maxWords).words,
        fallback_reason: `model text rejected: ${check.reason}`,
      };
    }
    const reason = hasError
      ? `model call failed: ${item.error.message || item.error.code || 'unknown error'}`
      : 'model returned no usable content';
    const body = templateBrief(metrics);
    return {
      body_md: body,
      model_mode: 'fallback_after_model_error',
      model_name: args.modelName || null,
      word_count: validateBrief(body, maxWords).words,
      fallback_reason: reason,
    };
  }

  const body = templateBrief(metrics);
  const check = validateBrief(body, maxWords);
  return {
    body_md: body,
    model_mode: 'fallback',
    model_name: null,
    word_count: check.words,
    fallback_reason: args.mode === 'fallback' ? 'model step disabled by configuration' : null,
  };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { compose, templateBrief, validateBrief, money, signed, count, plural };
}
