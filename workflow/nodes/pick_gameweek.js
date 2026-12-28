// Chooses which gameweek the run reports on: the newest gameweek the API marks
// finished whose deadline has passed. The schedule only decides when we look; this
// rule decides what is reportable, which is why a missed run catches up instead of
// reporting the wrong week.

function pickGameweek(args) {
  const events = args.payload && Array.isArray(args.payload.events) ? args.payload.events : [];
  const now = args.now ? new Date(args.now) : new Date();
  const candidates = events
    .filter((e) => e && e.finished === true && e.deadline_time && new Date(e.deadline_time) <= now)
    .sort((a, b) => b.id - a.id);

  if (candidates.length === 0) {
    return { gameweek: null, reason: 'no finished gameweek with a past deadline' };
  }
  const target = candidates[0];
  return {
    gameweek: target.id,
    name: target.name || null,
    deadline: target.deadline_time || null,
  };
}

// A run is worth doing only for a gameweek that has not been published yet.
// Without this, a retry or a manual run would produce a second brief for the same week.
function shouldPublish(args) {
  const target = args.gameweek;
  const last = args.lastPublishedGameweek;
  if (target === null || target === undefined) {
    return { publish: false, reason: 'no reportable gameweek' };
  }
  if (last !== null && last !== undefined && target <= last) {
    return { publish: false, reason: `gameweek ${target} already published (latest is ${last})` };
  }
  return { publish: true, reason: 'new gameweek' };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { pickGameweek, shouldPublish };
}
