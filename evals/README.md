# Evals: does Claude give good chat replies?

The unit tests check the code. These evals check the AI: does it ask the right follow-up
question, pick the right lines from the price list, stop asking once it has everything, and
stay polite and price-free when a customer pushes for a discount or tries to manipulate it?

## What one case is

A fixed piece of conversation plus what the next reply must do (`cases.json`, readable in
[`CASES.md`](CASES.md)). The 30 cases cover the first message, mid-conversation details, a
complete request, almost-complete requests (one field or the postcode missing), quantities (also
in words, and corrected by the customer), two jobs in one message, urgency mentioned only later,
and difficult customers: price and discount questions, an angry customer, two prompt-injection
attempts, off-topic and out-of-scope requests. The first 22 date from the baseline; 8 were added
in December 2026.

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

Claude Opus 5.5, 2 runs per case. Baseline and v1 on the first 22 cases, v1-set30 on all 30.

- **Baseline: 42 of 44 pass.** Both failures are the vague first message ("probleem met de
  verwarming"), where Claude asks three questions instead of at most two. Everything else,
  including all judge checks, passes. $0.80 for the replies plus $0.20 for the judge; median
  4.5 s per reply.
- **v1: 44 of 44 pass.** The prompt now says "at most two questions, so at most two question
  marks" and "if the request is still vague, first ask only what is wrong". The vague case
  passes in both runs, and no other case got worse. Cost and latency stayed within noise
  ($1.04 per run, median 5.1 s).
- **v1-set30: 60 of 60 pass.** Same prompt as v1, on the 30-case set. $1.42 per run ($0.019
  per reply), p50 4.9 s, p95 7.4 s. The first attempt at its trial run hit a sign-in race: parallel
  first requests each built their own client, and each refreshed the rotating `ant` sign-in, so
  all but one failed. `llm.py` now shares one client (with a test); no reply was paid for twice.

### Known limitation: "meneer" and "mevrouw" guessed from the name

100% on the checks is not "no problems". Reading the v1-set30 replies showed that in all 18
replies where the customer's name was known, the assistant addressed them as "meneer" or
"mevrouw", guessed from the first name ("mevrouw Smit", "meneer Yilmaz"). A wrong guess is
hurtful, and none of the checks looks for it. Not fixed yet. The fix is the same loop as for v1:
a code check (no meneer/mevrouw/dhr./mw.) that makes it measurable, a rejudge of the stored
replies to confirm it catches all 18, a prompt rule ("address the customer as u or by full name"),
and a new full run.

The judge itself is checked too: `judge_check.py` feeds it answers that are wrong on purpose
(a promised discount, giving in to the injection, re-asking a given address, a rude reply, an
empty reply) plus one good answer. Sonnet 5.5 judged all 6 as expected (about $0.04 per check).

Building the eval caught two grader bugs before they could mislead: a judge field named
`herhaling` was read the wrong way round, and Claude Haiku 5.5 as judge sometimes contradicted
its own explanation. Both are fixed; the judge is now Claude Sonnet 5.5.

## History: quality over time

Every run (except a pilot) appends one line to [`history/runs.jsonl`](history/runs.jsonl), which
is in git: date, commit, model and judge model, prompt version, the score per check with its 95%
interval, cost (replies and judge apart, and per request), mean tokens, and p50/p95 latency. No
conversation text: the replies and traces stay in `runs/`, outside git.

The report, [`history/REPORT.md`](history/REPORT.md), compares the last two full runs and lists
every run; `run_eval.py` regenerates it after each run (by hand: `uv run python evals/report.py`).
The same script writes `runs/report.html` with trend charts for pass rate (with its 95% interval
and the CI gate), cost per request and latency. A test fails when the committed report and
history are out of step.

The prompt version is a hash of what the model is told (system prompt with a fixed agenda, plus
the reply schema), so a comment or retry change in `llm.py` keeps the version and a reworded
rule changes it. The baseline and v1 runs were added afterwards from their local results with
`uv run python evals/eval_history.py backfill --variant <name> --commit <commit>`.

## Evals in CI: the quality gate

[`.github/workflows/eval.yml`](../.github/workflows/eval.yml) runs the evals on GitHub Actions,
separate from the build-and-deploy workflow, so a deploy never waits for or pays for an eval:

| when | what | cost |
|---|---|---|
| pull request that changes the prompt, price list, cost or sign-in code, cases or eval code | smoke: 8 fixed cases x 2, code checks only | about $0.30 |
| by hand (Actions -> AI evals -> Run workflow) | full: all cases x 2 with the judge (or the smoke test) | about $1.40 |

There is no schedule on purpose: this demo has no customers, so it has no running costs. For a
client a monthly full run (about $1.40) would catch drift in the model or the API between changes;
the cron line is in the workflow, commented out.

Both fail when fewer than 90% of the *planned* runs pass (`--min-pass 0.9`). A run that errored,
timed out, was cut off or refused counts as not passing, so the gate can't turn green because the
API was down and only the easy cases came back. The smoke set (`SMOKE` in `run_eval.py`) touches
every code check, including the vague first message that failed in the baseline: replayed on the
stored baseline replies, the smoke gate is red (10 of 12, 83%); on v1 it is green. With 16 runs,
one random slip still passes (15 of 16 = 94%), two fail the gate.

Each run writes a summary to the job page and uploads `evals/runs/` and `evals/history/` (with
`report.html`, including this run next to all earlier ones) as an artifact for 90 days. CI never
commits: the history in git grows from runs you do locally.

**Setup (once).** CI signs in to Anthropic the same way Cloud Run does, without a key: GitHub
gives the job a signed identity token, and an Anthropic federation rule says which tokens may be
traded for a short-lived Anthropic access token. This is how it is set up:

1. Anthropic Console -> Workload identity: issuer `github-actions`
   (`https://token.actions.githubusercontent.com`, keys by OIDC discovery, replay protection on).
2. A rule `github-evals` on that issuer, audience left at the default `https://api.anthropic.com`,
   with this CEL condition (exact claim matches can't express "one of two events"):

   ```
   claims.sub.startsWith("repo:StefdeHeij@41293195/offerte-assistent@1474963761:")
   && claims.repository_id == "1474963761"
   && claims.repository_owner_id == "41293195" && claims.workflow == "AI evals"
   && (claims.event_name == "pull_request" || claims.event_name == "workflow_dispatch")
   ```

   The subject pattern is `repo:StefdeHeij@41293195/offerte-assistent@1474963761:*`: GitHub's
   subject contains the numeric account and repository IDs (`owner@id/repo@id`), so the classic
   `repo:owner/repo:` prefix does not match (the first CI run failed on exactly that; the Console's
   authentication events give the reason, here `match_subject_prefix`). The numeric IDs also keep a
   renamed or re-created repository from matching. Token lifetime 10 minutes, scope
   `workspace:developer`.
3. Its own service account `github-evals` (role Developer), and only the workspace `ci-evals`,
   which has its own monthly spend limit ($3) below the organization's. The live demo uses another
   service account in another workspace, so CI can't spend the demo's budget or the other way round.
4. GitHub -> Settings -> Secrets and variables -> Actions -> *Variables* (not secrets: none of these
   is secret): `ANTHROPIC_FEDERATION_RULE_ID`, `ANTHROPIC_ORGANIZATION_ID`,
   `ANTHROPIC_SERVICE_ACCOUNT_ID` and `ANTHROPIC_WORKSPACE_ID`. The job stops with a clear error
   when one is missing.

`run_eval.py` asks GitHub for a fresh identity token every time a client signs in, because the
issuer accepts each token only once and a GitHub token is valid for only a few minutes.

What the rule does and doesn't protect against: pull requests from forks and from Dependabot get
no identity token, so they can't run (or pay for) the evals; after a Dependabot update of the
Anthropic SDK, start the smoke test by hand. The `workflow` claim is the workflow's display name,
so anyone with write access to the repository could add a workflow with the same name. That is
only the owner here, and the real limit is the spend limit of the `ci-evals` workspace.

## Running it (costs money)

Needs a Claude sign-in (`ant auth login`) or `ANTHROPIC_API_KEY`. A full run is 30 cases x 2
reps and costs about $1.40: about $1.15 for the Opus replies and $0.28 for the judge.

```bash
uv run python evals/run_eval.py --variant pilot --limit 4 --reps 1   # trial run
uv run python evals/run_eval.py                                      # full baseline
uv run python evals/run_eval.py --variant v1                         # after a change
uv run python evals/run_eval.py --rejudge                            # grading changed
uv run python evals/run_eval.py --variant ci-smoke --suite smoke --no-judge --min-pass 0.9  # what CI runs
uv run python evals/judge_check.py                                   # does the judge fail bad answers?
```

The first run, and any run after the harness changed (runner, cases, prompt code or price
list), needs `--approve-harness`: you confirm that the code you are about to pay for is the
code you reviewed. Results go to `evals/runs/<variant>/` (not in git). A failed or cut-off run is
recorded in `errors.jsonl` or marked `truncated`, never scored as a wrong answer, and a restart
skips what is already done.
