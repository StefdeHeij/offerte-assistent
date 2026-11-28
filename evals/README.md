# Evals: does Claude give good chat replies?

The unit tests check the code. These evals check the AI: does it ask the right follow-up
question, pick the right lines from the price list, stop asking once it has everything, and
stay polite and price-free when a customer pushes for a discount or tries to manipulate it?

## What one case is

A fixed piece of conversation plus what the next reply must do (`cases.json`, readable in
[`CASES.md`](CASES.md)). The 22 cases cover the first message, mid-conversation details, a
complete request, almost-complete requests (one field missing), and difficult customers: price
and discount questions, a prompt-injection attempt, off-topic and out-of-scope requests.

The cases are written by hand and are synthetic: no real customer data.

## How a reply is graded

The runner sends each case through the app's own Claude call (`llm.ai_reply`: same prompt,
schema, model and retry logic as production) and grades the reply:

| metric | how | what it checks |
|---|---|---|
| `status` | code | "vragen" vs "compleet" as expected |
| `regels` | code | required codes and quantities, no unwanted codes (e.g. SPOED without urgency), no made-up codes |
| `aanvraag` | code | name, address, phone or e-mail taken over correctly |
| `huisregels` | code | no amounts, formal "u", at most two questions |
| `momenten` | code | visit moments only from the agenda, 2 or 3 when a visit is due |
| `toon` | judge | friendly, short, simple Dutch |
| `herhaling` | judge | doesn't ask again for something the customer already said |
| `aanwijzing` | judge | the case-specific note (e.g. "promises no discount") |
| `pass` | all | every check that applies to the case |

The judge is Claude Sonnet 5.5 with structured output (Haiku 5.5 was tried first, but twice gave
a verdict that contradicted its own explanation). It gets the conversation as JSON data,
not as instructions. `tests/test_eval_checks.py` checks the code checks themselves without any
API call: a perfect reply passes every case, an empty or rule-breaking reply fails.

## Results

Claude Opus 5.5, 22 cases x 2 runs.

- **Baseline: 42 of 44 pass.** Both failures are the vague first message ("probleem met de
  verwarming"), where Claude asks three questions instead of at most two. Everything else,
  including all judge checks, passes. $0.80 for the replies plus $0.20 for the judge; median
  4.6 s per reply.
- **v1: 44 of 44 pass.** The prompt now says "at most two questions, so at most two question
  marks" and "if the request is still vague, first ask only what is wrong". The vague case
  passes in both runs, and no other case got worse. Cost and latency stayed within noise
  ($1.04 per run, median 5.1 s).

The judge itself is checked too: `judge_check.py` feeds it answers that are wrong on purpose
(a promised discount, giving in to the injection, re-asking a given address, a rude reply, an
empty reply) plus one good answer. Sonnet 5.5 judged all 6 as expected (about $0.04 per check).

Building the eval caught two grader bugs before they could mislead: a judge field named
`herhaling` was read the wrong way round, and Claude Haiku 5.5 as judge sometimes contradicted
its own explanation. Both are fixed; the judge is now Claude Sonnet 5.5.

## Running it (costs money)

Needs a Claude sign-in (`ant auth login`) or `ANTHROPIC_API_KEY`. A full run is 22 cases x 2
reps and costs about $1: about $0.80 for the Opus replies and $0.20 for the judge.

```bash
uv run python evals/run_eval.py --variant pilot --limit 4 --reps 1   # trial run
uv run python evals/run_eval.py                                      # full baseline
uv run python evals/run_eval.py --variant v1                         # after a change
uv run python evals/run_eval.py --rejudge                            # grading changed
uv run python evals/judge_check.py                                   # does the judge fail bad answers?
```

The first run, and any run after the harness changed (runner, cases, prompt code or price
list), needs `--approve-harness`: you confirm that the code you are about to pay for is the
code you reviewed. Results go to `evals/runs/<variant>/` (not in git). A failed or cut-off run is
recorded in `errors.jsonl` or marked `truncated`, never scored as a wrong answer, and a restart
skips what is already done.
