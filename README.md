# Offerte-assistent

[![CI](https://github.com/StefdeHeij/offerte-assistent/actions/workflows/ci.yml/badge.svg)](https://github.com/StefdeHeij/offerte-assistent/actions/workflows/ci.yml)

An AI quote assistant for installers (plumbers, electricians, heating engineers), built as a
reference for taking an AI prototype to production.

A customer chats on the installer's website. Claude asks follow-up questions and fills in the
request. The installer sees a draft quote on a dashboard, checks it and sends it.

**The AI never sets prices.** It only picks lines from a fixed price list
(`src/offerte_assistent/data/prijslijst.json`). The server looks up the prices and calculates
totals and VAT with exact decimal arithmetic. (The dashboard recalculates in the browser when
the installer changes a quantity; moving that to the server is on the list.)

> Status: all seven steps are done: tests, CI, a Docker image, resilience (structured logs, rate
> limits, cost caps, a fallback without AI), AI evaluations, infrastructure as code with automatic
> keyless deployment to Cloud Run, and monitoring. The write-up:
> [docs/case-study.md](docs/case-study.md). A follow-up added eval history and a quality gate
> in CI: [docs/case-study-evals.md](docs/case-study-evals.md).

## Run locally

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
APP_MODE=mock uv run uvicorn offerte_assistent.main:app --reload
```

Open http://localhost:8000.

- `APP_MODE=mock` runs a fixed scenario without AI and without cost.
- `APP_MODE=live` calls Claude. On your own machine, sign in once with the
  [`ant` CLI](https://github.com/anthropics/anthropic-cli) (`ant auth login`): the SDK uses that
  sign-in, so no API key is needed (`ant` keeps the sign-in in your user profile).
  `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`) also works. If the sign-in expires, the app
  keeps running and the chat falls back to the questionnaire.
- Without `APP_MODE`, the app runs live only when `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` is set.
- Any other value, or `live` without credentials, stops the app at startup, so a typo never
  switches on the paid API by accident.

On Windows PowerShell, set the variable first: `$env:APP_MODE = "mock"`.

## Run with Docker

```bash
docker build -t offerte-assistent .
docker run --rm -p 8000:8000 -e APP_MODE=mock offerte-assistent
```

Open http://localhost:8000. For live mode, pass `-e APP_MODE=live -e ANTHROPIC_API_KEY`
(the key is then read from your shell, so it never ends up in the command or the image).

The [`Dockerfile`](Dockerfile) is a multi-stage build: uv installs the locked dependencies in a
builder stage, and the final image contains only Python and the app's virtual environment. The
app runs as an unprivileged user, Docker checks `/healthz`, and the port comes from `$PORT`
(default 8000) so the same image runs on Cloud Run. Base images are pinned to a digest, and
the final stage installs the latest Debian security fixes on every CI build.

## Logging and resilience

- **Structured logs.** Every log line is one JSON object on stdout, the format Google Cloud
  Logging reads directly. Each request gets an ID (also returned as the `X-Request-ID` header)
  that appears on all of its log lines. Each Claude call logs its duration, token counts and stop reason.
- **Privacy.** The app's logs never contain what customers type (names, addresses, phone
  numbers) or client IP addresses. Uvicorn's access log is replaced by a request log without
  them, API errors are logged by type and status code only, and the HTTP libraries stay quiet
  even at debug level. (Cloud Run keeps its own request log with IP addresses; its retention is
  set with the infrastructure.)
- **Timeouts and retries.** Each Claude call times out after 45 seconds and is retried once on
  a temporary error (connection, rate limit, server error), so a turn never waits more than
  about 91 seconds. Replies are capped at 2,000 tokens.
- **Rate limits.** Each client (IP address) can send 10 chat messages per minute and 100 per
  day; above that the API answers `429` with a `Retry-After` header. IPv6 clients are limited per
  /64 network, because one customer usually has a whole range of addresses. On Cloud Run the
  client address is the last entry of `X-Forwarded-For`, added by Google's front end
  (`TRUSTED_PROXY_HOPS` defaults to 1 there; behind an extra load balancer set it to 2). Entries
  a client adds itself are ignored.
- **Cost per conversation.** Every Claude call's cost is calculated from its token counts and
  logged per conversation (the page sends a random `gesprek_id`). A conversation switches to the
  fallback questionnaire at $0.50, and the whole app at $5 per day (UTC). Before each call a worst-case estimate is
  booked against both caps, so parallel requests can't overshoot them; afterwards the real
  cost replaces it. The day cap protects the bill; the conversation cap stops runaway
  conversations (a client can always start a new one). Measured: a complete 7-message
  conversation cost $0.15, about $0.02 per message. The counters are in memory, so they reset when the app
  restarts: the hard backstop is the spend limit in the Anthropic Console.
- **Fallback without AI.** When Claude can't be used (the API is down, a cost cap is reached,
  or the reply is unusable), the chat continues with a fixed questionnaire: what is wrong,
  name, address, phone or e-mail. The installer still gets the request on the dashboard, only
  without a draft quote. What the customer already told Claude becomes the job description,
  and a started questionnaire is always finished, even if Claude is back.
- **Circuit breaker.** After 3 failed turns in a row, the app stops calling Claude for
  60 seconds and goes straight to the questionnaire, so customers don't each wait for a
  timeout. Then one trial call decides whether Claude is back. (A failed turn already includes
  one retry.) Like the other counters, the breaker lives in memory, per instance.

All limits can be changed with environment variables: `RATE_LIMIT_PER_MINUTE`,
`RATE_LIMIT_PER_DAY`, `MAX_COST_PER_CONVERSATION_USD`, `MAX_COST_PER_DAY_USD`, `TRUSTED_PROXY_HOPS`.

## AI evaluations

The unit tests check the code; [`evals/`](evals/README.md) checks the AI. 30 hand-written,
synthetic conversations (first message, mid-conversation, complete and almost-complete
requests, quantities, two jobs at once, discount and price questions, an angry customer, two
prompt-injection attempts, off-topic requests) go through the app's real Claude call, and each
reply is graded by code checks (status, quote lines and quantities, request fields, no amounts,
formal "u", at most two questions, visit moments) and by a Claude Sonnet 5.5 judge (tone, no
repeated questions, the case's specific point).

Every run adds a line to [`evals/history/runs.jsonl`](evals/history/runs.jsonl) (scores, cost
per request, latency, model, prompt version, commit), summarised in
[`REPORT.md`](evals/history/REPORT.md). A quality gate in GitHub Actions
([`eval.yml`](.github/workflows/eval.yml)) runs 8 cases x 2 on every pull request that touches
the prompt, price list, cases or eval code (about $0.30), signs in without a stored key, and
turns red below 90%.

Results (Claude Opus 5.5, 2 runs per case):

| | baseline (22 cases) | v1 (22 cases) | v1 (30 cases) |
|---|---|---|---|
| All checks pass | 42 / 44 (95%) | 44 / 44 (100%) | **60 / 60 (100%)** |
| Cost per full run (replies + judge) | $1.00 | $1.04 | $1.42 |
| Latency per reply, p50 / p95 | 4.5 s / 8.8 s | 5.1 s / 9.2 s | 4.9 s / 7.4 s |

The baseline's two failures were real: for a vague "problem with the heating" Claude asked
three questions where the prompt allows two. v1 makes the rule measurable ("at most two
question marks; for a vague request, first ask only what is wrong"). Both runs of that case now
pass, and no other case got worse. Replayed on the baseline replies, the CI gate is red. One
known limitation is open: the assistant guesses "meneer" or "mevrouw" from the customer's first
name, which no check measures yet ([details](evals/README.md)). The write-up:
[docs/case-study-evals.md](docs/case-study-evals.md).

## Infrastructure

The app runs on Google Cloud Run in `europe-west4` (the Netherlands). Everything it needs there
(image registry, Cloud Run service, its own service account, a budget alert) is Terraform code
in [`infra/`](infra/README.md), with the state in a versioned bucket. The service scales to zero
and runs at most one instance, because the rate limits and cost caps are kept in memory.

Every push to `main` that passes all checks is deployed automatically: GitHub Actions signs in to
Google Cloud without a stored key (Workload Identity Federation), pushes the exact image that was
tested and scanned, starts it without traffic, smoke-tests it, and only then moves the traffic.

The app itself also calls Claude without an API key: on Cloud Run it proves its Google identity
to Anthropic, which allows exactly that service account (Anthropic Workload Identity Federation).
There is no secret in the repository, in GitHub or in Google Cloud.

## Tests

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

GitHub Actions runs the same checks on every push to `main` and every pull request, on Python 3.12 and 3.13
([`.github/workflows/ci.yml`](.github/workflows/ci.yml)). A second job builds the Docker image,
starts it and waits for the healthcheck, checks that it does not run as root, and scans it with
[Trivy](https://trivy.dev): a known HIGH or CRITICAL vulnerability with an available fix fails the build.

Actions are pinned to commit SHAs. Dependabot proposes updates for them, for the Python
dependencies and for the base images every week, after a seven-day cooldown.

## Language

Code and docs are in English. The product itself (UI, prompt, price list and the JSON fields
the frontend reads) is in Dutch, because that is what installers and their customers use.
