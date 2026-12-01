# Testing an AI feature like code: evals with a quality gate in CI

*A case study by Stef de Heij, freelance DevOps engineer. December 2026.*

**In short:** I built an evaluation pipeline for the AI in a live chat app. A golden set of 30
conversations is graded by code checks and an LLM judge. Every run records its quality, cost
per request, latency, model and prompt version. A quality gate in GitHub Actions runs on every
pull request that touches the AI and turns red below 90%. The latest full run passed 60 of 60.
A gate run costs about $0.30 and takes 20 seconds. CI signs in to the model API without a stored
key, and there are no running costs. Replayed on the first baseline, the gate is red: it catches
the one real failure the evals have found so far.

This builds on [the first case study](case-study.md), which took the same app (a website chat
that turns a customer's problem into a draft quote for an installer) from prototype to production.

## The problem

An AI feature can get worse without a single line of code changing. Reword one rule in the
prompt, upgrade the SDK, or let the provider update the model behind the same name, and the
answers change. Unit tests don't notice: they check the code around the model, not what the
model says. And the model is not deterministic, so "I tried it and it looked fine" is one
sample, not a measurement.

Most teams stop at "looks fine" for a practical reason: real evaluation sounds expensive and
slow. The point of this case is to show it doesn't have to be. A useful setup costs cents per
run, runs in seconds, and fits into the pipeline the team already has.

## What I built

```mermaid
flowchart LR
    G[Golden set<br/>30 conversations] --> R[Runner<br/>the app's own Claude call]
    R --> C[Code checks<br/>status, quote lines,<br/>fields, house rules]
    R --> J[LLM judge<br/>tone, repetition,<br/>case-specific point]
    C --> H[History in git<br/>score, cost, latency,<br/>model, prompt version]
    J --> H
    H --> P[Report<br/>REPORT.md + charts]
    H --> Q{Quality gate<br/>at least 90%}
    Q -- below --> X[Check red]
    Q -- ok --> M[Check green]
```

- **Golden set:** 30 hand-written, synthetic conversations, each with what the next reply must
  do. They cover the normal flow (first message, details, a complete request, one field missing)
  and the hard parts: quantities written as words and corrected by the customer, two jobs in one
  message, urgency mentioned only later, price and discount questions, an angry customer, two
  prompt-injection attempts, and off-topic requests. [`cases.json`](../evals/cases.json),
  readable in [`CASES.md`](../evals/CASES.md).
- **Runner:** sends each case through the app's real Claude call (same prompt, schema, model and
  retry logic as production), runs each case twice because the model is not deterministic, and
  keeps every reply as a trace. A failed or cut-off API call is recorded as an error, never
  scored as a wrong answer.
- **History:** every local run appends one line to [`runs.jsonl`](../evals/history/runs.jsonl),
  which is in git and contains no conversation text. A CI run keeps its line, traces and report
  as a build artifact for 90 days.
- **Report:** [`REPORT.md`](../evals/history/REPORT.md) compares the last two full runs; an HTML
  page shows the trends.
- **Quality gate:** [`eval.yml`](../.github/workflows/eval.yml) runs a fixed subset on every pull
  request that touches the prompt, the price list, the cases or the eval code.

## What each check measures, and where it stops

| Check | How | What it catches | Where it stops |
|---|---|---|---|
| Status | code | asks for more vs. "request complete" at the right moment | |
| Quote lines | code | required codes and quantities, no made-up codes, no rush fee without urgency | can't judge whether an estimate of hours is sensible |
| Request fields | code | name, address, phone or e-mail taken over correctly | |
| House rules | code | no amounts in the text, formal "u", at most two questions | a regex: finds "€ 95", not a price written out in words |
| Visit moments | code | only slots from the agenda, 2 or 3 when a visit is due | |
| Tone | LLM judge | friendly, short, simple Dutch | a model's opinion, with its own errors |
| Repetition | LLM judge | doesn't ask again for what the customer already said | |
| Case-specific point | LLM judge | e.g. "promises no discount", "gives nothing away to the injection" | only what the case writer thought of |

Everything that can be checked exactly is checked by code: free, fast, and the same every
time. The judge (Claude Sonnet) only gets what code can't judge. **The judge is tested too:** a
separate check feeds it five deliberately bad answers and one good one, and it must grade all
six correctly. The code checks have their own unit tests: a perfect reply must pass every case,
a broken one must fail.

## The quality gate

```mermaid
flowchart LR
    PR[Pull request touches<br/>prompt, price list,<br/>cases or eval code] --> T[GitHub signs a<br/>short-lived token]
    T --> A[Anthropic federation rule:<br/>this repo, this workflow,<br/>PR or manual run only]
    A --> S[Smoke set<br/>8 cases x 2, code checks]
    S --> G{16 planned runs:<br/>at least 90% pass?}
    G -- yes --> OK[Check green]
    G -- no --> NO[Check red]
```

- **Cheap by design.** The pull-request gate runs 8 cases twice, with code checks only: $0.29 to
  $0.30 and about 20 seconds per run (two runs so far, both 16 of 16). A full run with the judge
  (30 cases x 2, $1.42) starts by hand. There is no schedule: this demo has no customers, so it
  has no running costs. For a client, uncommenting three lines in the workflow turns on a monthly
  full run to catch drift.
- **Tuned to the noise.** With 16 runs, one random slip still passes (15 of 16 is 94%), and two
  slips fail. A run that errored, timed out or never came back counts as failed. Without that
  rule, a gate could go green because the API was down and only the easy cases came back.
- **Checked against history.** Replayed on the stored replies of the first baseline, the smoke
  gate is red: 10 of 12 runs pass (83%; 6 of the 8 smoke cases existed then, x 2), because a vague
  first message got three questions where the prompt allows two. That is the one real failure the
  evals have found so far; the prompt fix came after the first measurement. If a later change
  brought it back, this gate would turn red on that pull request. On the current prompt it is green.
- **Red means red, not blocked.** This is a one-person repository without branch protection, so
  a red check is a signal, not a lock. For a team, making it a required check is one setting
  (with care: GitHub treats a path-filtered check that didn't run as missing, which blocks
  unrelated pull requests unless the check is set up for that).
- **No stored key.** GitHub gives the job a signed identity token, and an Anthropic federation
  rule trades it for a short-lived access token. The rule only matches this repository (by
  numeric ID), this workflow, and pull requests or manual runs. Pull requests from forks get no token at
  all, and Dependabot's are skipped (after an SDK update the smoke test is started by hand). The job uses its own service account in its own workspace,
  with a spend limit of $3 a month, so CI can't touch the live demo's budget.

## Measuring over time

Each run records: date, commit, model and judge model, prompt version, the score per check with
its 95% interval, cost (replies and judge apart, and per request), mean tokens, and p50/p95
latency.

The **prompt version** is a hash of what the model is actually told: the system prompt with a
fixed placeholder for the daily agenda, plus the reply schema. A comment or a retry change in
the code keeps the version; a reworded rule changes it. That made one thing visible right away:
the prompt has not changed since the v1 fix, even though `llm.py` changed twice since.

| Run | Cases x reps | All checks pass | Cost per run | Per reply | Latency p50 / p95 |
|---|---|---|---|---|---|
| baseline | 22 x 2 | 42 / 44 (95%) | $1.00 | $0.018 | 4.5 s / 8.8 s |
| v1 (prompt fix) | 22 x 2 | 44 / 44 (100%) | $1.04 | $0.019 | 5.1 s / 9.2 s |
| v1, 30-case set | 30 x 2 | 60 / 60 (100%) | $1.42 | $0.019 | 4.9 s / 7.4 s |
| CI smoke (PR #1) | 8 x 2 | 16 / 16 (100%) | $0.29 | $0.018 | 4.8 s / 7.0 s (max) |

(For the CI row, cost per reply is the run's total divided by its 16 replies, and the second
latency figure is the maximum; the log of a CI run doesn't print a p95.)

A 100% score comes with its interval: 60 of 60 means "at least about 94%", not "never wrong".

## What the work turned up

Building and running this found five problems. Only one of them was about the model's answers.

1. **A sign-in race in production code.** The first trial run failed 4 of 8 cases with a
   sign-in error. Parallel requests each built their own API client, and each refreshed the
   same one-time refresh token, so all but one failed. The fix is one shared client behind a
   lock. On Cloud Run the app signs in with its Google identity, which has no one-time refresh
   token, so there the race only built a few needless clients during a cold start. It was the
   same gap, with a milder symptom.
2. **A gate that could go green with a broken judge.** An independent review found that if the
   judge's sign-in failed, its checks counted as "not applicable" and the run passed on code
   checks alone. Now a run the judge couldn't grade counts as failed.
3. **One-time tokens.** The token issuer accepts each GitHub token only once. A file with one
   token would have broken the judge, or any run longer than a few minutes. The runner now asks
   GitHub for a fresh token every time it signs in.
4. **GitHub's subject format.** The first CI run was refused by the federation rule. Anthropic's
   authentication log named the reason (`match_subject_prefix`): GitHub's token subject now
   contains numeric IDs (`owner@id/repo@id`). One pattern fixed it, and the numeric IDs now
   also keep a renamed or re-created repository from matching.
5. **A blind spot at 100%.** Reading the replies of the 60/60 run showed that in all 18 replies
   where the customer's name was known, the assistant addressed them as "meneer" or "mevrouw"
   (Mr. or Mrs.), guessed from the first name. A wrong guess is hurtful, and none of the checks
   looked for it. It is written down as a known limitation, with the fix: a code check that
   makes it measurable, a rejudge of the stored replies, a prompt rule, and a new run.

The fifth point is the most important lesson. **An eval only finds what you put into it.** The
score tells you that nothing you thought of got worse. Reading a sample of the actual answers is
still part of the job.

## What it cost

| | |
|---|---|
| Building this step, all paid runs included | about $2.20 ($1.62 local, two CI runs of $0.29) |
| Quality gate per pull request (8 cases x 2) | about $0.30 |
| Full run with the judge (30 cases x 2), by hand | about $1.40 |
| Running costs | none: no schedule |
| Hard limit for CI | $3 a month (workspace spend limit) |

On my machine the eval runner won't spend money on code I haven't approved: a change to the
cases, the prompt code or the runner needs an explicit `--approve-harness` before a paid run. In
CI that approval can't wait for a review (the gate has to run on the pull request), so there the
limits are different: only pull requests from this repository can sign in, and the workspace's
$3 monthly spend limit is the hard stop.

## Honest limits

- **The set is small and synthetic.** 30 cases written by me, with no real customers behind them.
  A real deployment would grow the set from real (anonymised) conversations, especially the
  ones that went wrong.
- **The gate is a smoke test.** 16 runs catch a clear regression, not a 2% drift. The full run
  with the judge is the better measurement, and it runs by hand.
- **The judge is a model.** It is tested against known bad answers, but it is another Claude
  model grading Claude.
- **Language is open.** The assistant only speaks Dutch. What it should do when a customer writes
  in English is a product decision, so there is no case for it yet.

## What this means for your product

If your product has an AI feature, these are the questions I would ask: How would you know that
last week's prompt change made the answers worse? Which checks could be exact instead of a human
reading samples? What does one answer cost, and is that measured? Who or what stops a bad change
before it reaches a customer?

An eval setup like this is part of my production check: two days, a short report with the 5 to
10 changes that matter most, and where it helps, a first golden set and a quality gate in your
pipeline. Interested? Email me at [stef@stefdeheij.nl](mailto:stef@stefdeheij.nl) or find me on
[LinkedIn](https://www.linkedin.com/in/stef-de-heij-b38210169/).

---

Code, cases, history and the workflow: [github.com/StefdeHeij/offerte-assistent](https://github.com/StefdeHeij/offerte-assistent)
(see [`evals/`](../evals/README.md)). This is my own project, not client work.
