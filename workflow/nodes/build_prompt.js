// Builds the chat completion request body from the metrics document.
// The model receives numbers only: no names of private users exist in this pipeline,
// and the instruction forbids inventing anything the document does not contain.

const SYSTEM_PROMPT = [
  'You write a short weekly briefing for Fantasy Premier League managers.',
  'You are given one JSON document of measured facts for a single gameweek.',
  'Rules: use only numbers and names present in the JSON; never estimate, never round differently,',
  'never add a player or a figure that is not there. If a list is empty, say there is nothing to report.',
  'Write 90 to 150 words of plain Markdown with no heading, no emoji, and no marketing tone.',
  'Mention the gameweek, the headline scoring number, the top performer, the biggest price move,',
  'and the data-quality figure when price_delta_comparable is above zero.',
].join(' ');

function buildPrompt(args) {
  const metrics = args.metrics || {};
  const maxWords = args.maxWords || 180;
  return {
    model: args.model,
    temperature: 0.2,
    max_tokens: 400,
    messages: [
      { role: 'system', content: `${SYSTEM_PROMPT} Keep it under ${maxWords} words.` },
      { role: 'user', content: JSON.stringify(metrics) },
    ],
  };
}

function parseCompletion(args) {
  const item = args.item || {};
  const choice = item.choices && item.choices[0];
  const text = choice && choice.message && choice.message.content ? String(choice.message.content).trim() : '';
  if (!text) {
    return { ok: false, text: '', reason: 'model returned no content' };
  }
  return { ok: true, text, reason: 'model returned text' };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { buildPrompt, parseCompletion, SYSTEM_PROMPT };
}
