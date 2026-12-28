// FPL API client: bounded retries, full jitter, explicit timeout.
// Returns the parsed body and the attempt count so ops.run_log records how hard the
// API had to be pushed. Throws ApiUnavailableError when every attempt fails; the
// workflow's error branch records that against the circuit breaker.
// Injected verbatim into the "2 fetch" Code node by src/build_workflow.py, and loaded
// directly by scripts/run_snippet.mjs and tests/fetch_fpl.test.mjs.

const RETRY_DEFAULTS = { maxAttempts: 4, baseDelayMs: 500, capDelayMs: 8000 };

class ApiUnavailableError extends Error {
  constructor(message, details) {
    super(message);
    this.name = 'ApiUnavailableError';
    this.attempts = details.attempts;
    this.delays_ms = details.delays_ms;
  }
}

function retryCeiling(attempt, cfg) {
  return Math.min(cfg.capDelayMs, cfg.baseDelayMs * Math.pow(2, attempt - 1));
}

// Full jitter: a uniform draw between 0 and the exponential ceiling. Correlated
// retries from several runs would otherwise hit the API in lockstep.
function retryDelay(attempt, cfg, random) {
  return Math.floor(random() * retryCeiling(attempt, cfg));
}

// The two endpoints this client calls have different contracts: bootstrap-static
// returns elements, events and teams; /event/{gw}/live/ returns elements only. The
// caller states which fields it needs, so a truncated response fails here rather than
// three nodes later.
const BOOTSTRAP_FIELDS = ['elements', 'events', 'teams'];

function assertFplPayload(body, required) {
  if (!body || typeof body !== 'object') {
    throw new Error('response was not a JSON object');
  }
  for (const field of required) {
    if (!Array.isArray(body[field])) {
      throw new Error(`response has no ${field} array`);
    }
  }
  if (required.includes('elements') && body.elements.length === 0) {
    throw new Error('response has an empty elements array');
  }
}

async function fetchFpl(args) {
  const cfg = Object.assign({}, RETRY_DEFAULTS, args.retry || {});
  const random = args.random || Math.random;
  const sleep = args.sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  const request = args.request || ((opts) => this.helpers.httpRequest(opts));
  const delays = [];
  let lastError;

  for (let attempt = 1; attempt <= cfg.maxAttempts; attempt += 1) {
    try {
      const response = await request({
        method: 'GET',
        url: args.url,
        json: true,
        timeout: args.timeoutMs,
        returnFullResponse: true,
      });
      const body = response && response.body !== undefined ? response.body : response;
      const status = response && response.statusCode ? response.statusCode : 200;
      assertFplPayload(body, args.required || BOOTSTRAP_FIELDS);
      return {
        payload: body,
        attempts: attempt,
        delays_ms: delays,
        http_status: status,
        fetched_at: new Date().toISOString(),
      };
    } catch (err) {
      lastError = err;
      if (attempt === cfg.maxAttempts) break;
      const wait = retryDelay(attempt, cfg, random);
      delays.push(wait);
      await sleep(wait);
    }
  }

  const reason = lastError && lastError.message ? lastError.message : String(lastError);
  throw new ApiUnavailableError(
    `FPL API unavailable after ${cfg.maxAttempts} attempts: ${reason}`,
    { attempts: cfg.maxAttempts, delays_ms: delays },
  );
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { fetchFpl, retryDelay, retryCeiling, assertFplPayload, ApiUnavailableError, RETRY_DEFAULTS, BOOTSTRAP_FIELDS };
}
