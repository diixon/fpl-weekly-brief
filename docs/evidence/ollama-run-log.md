# The model branch, exercised against a real local model

Ollama 0.40.26 was installed on the build machine and `qwen2.5:0.5b` (397 MB) pulled. The
live branch of the pipeline was then run three times through `scripts/run_ollama_brief.py`,
which builds the request with `workflow/nodes/build_prompt.js` and validates the answer with
`workflow/nodes/compose.js`, the same code the workflow uses.

Each run is a real HTTP call to `http://127.0.0.1:11434/v1/chat/completions`, not a recorded
fixture. The last run's full request, answer, token usage and validator verdict are in
`docs/evidence/ollama-run.json`; its brief text is in `docs/evidence/ollama-brief.md`.

| run | time | validator | what the model wrote |
| --- | --- | --- | --- |
| 1, before the numeric guard | ~30 s | passed, 102 words | invented "a coverage percentage of 99.3%" and read Barnes's 6.7m price as a transfer fee of "£6.7 million" |
| 2, after the numeric guard | 15.5 s | passed, 41 words | claimed the season "started on 16th December and ended on 19th December". Every number in it existed in the metrics, the sentence was still invented |
| 3, after the month guard | 46.1 s | passed, 245 words | structured correctly, but three times the 90-150 word instruction and still frames price as a fee |

## What this establishes, and what it does not

The live branch works: a local model answers, the answer goes through the same validator, and
the pipeline records which mode produced the brief. Two whole classes of invented content
were found by running it and are now rejected by tests: a figure that is not in the metrics,
and a date, since the metrics contain none.

It also shows the limit of that kind of check. Run 3 stated only real numbers and still read
them wrongly, and no regex catches a wrong reading. So the published brief stays on the
deterministic fallback writer, and `AI_MODE` is the switch that would have to be turned
deliberately. A larger model, or a validator that checks each sentence against the field it
cites, is the next step; a 0.5-billion-parameter model is not it.

The workflow itself (the n8n branch that would call a hosted API) has still never been
executed end to end with a model, only the compose step it feeds has. That gap is stated in
the README's limitations rather than papered over.
