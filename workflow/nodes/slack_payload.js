// Slack incoming-webhook payload for the brief.
// Slack rejects a section over 3000 characters, so long text is split on blank lines
// rather than truncated: a cut-off number is worse than two messages.

const SLACK_SECTION_LIMIT = 2900;

function splitForSlack(bodyMd) {
  const paragraphs = String(bodyMd || '').split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
  const chunks = [];
  let current = '';
  for (const paragraph of paragraphs) {
    const candidate = current ? `${current}\n\n${paragraph}` : paragraph;
    if (candidate.length > SLACK_SECTION_LIMIT && current) {
      chunks.push(current);
      current = paragraph;
    } else {
      current = candidate;
    }
  }
  if (current) chunks.push(current);
  return chunks;
}

function slackPayload(args) {
  const chunks = splitForSlack(args.bodyMd);
  const header = args.header || 'FPL weekly brief';
  const blocks = [{ type: 'header', text: { type: 'plain_text', text: header } }];
  for (const chunk of chunks) {
    blocks.push({ type: 'section', text: { type: 'mrkdwn', text: chunk } });
  }
  blocks.push({
    type: 'context',
    elements: [{
      type: 'mrkdwn',
      text: `source: ${args.source || 'fpl-weekly-brief'} · mode: ${args.modelMode} · gameweek ${args.gameweek}`,
    }],
  });
  return { text: `${header} - ${args.gameweek}`, blocks };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { slackPayload, splitForSlack, SLACK_SECTION_LIMIT };
}
