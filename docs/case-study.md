# Taking an AI prototype to production

*A case study by Stef de Heij, freelance DevOps engineer. November 2026.*

**In short:** I took a working AI chat prototype and made it safe to run in public. It now runs on
Google Cloud Run with zero stored secrets, every change is tested and deployed automatically in
about two minutes, and the AI's answers are measured on a 22-case eval suite (44 of 44 passes,
up from 42 after one prompt fix). It is a demo, but a demo in production, built the way I would
build it for a client. Try it: [the live demo](https://offerte-assistent-shz5a55zgq-ez.a.run.app)
(in Dutch; type a problem like "mijn keukenkraan lekt").

## The starting point

The prototype was a website chat for an installer. A customer describes a problem ("my kitchen
tap is leaking"), Claude asks follow-up questions, and the installer gets a draft quote. One
design rule was there from the start: Claude picks lines from a fixed price list, the code
calculates every amount. The model never sets a price.

It worked well in a demo. It was a single Python file with an API key in an environment
variable: no tests, no pipeline, no container, no limits on use or cost, no logs anyone could
search, and no way to tell whether a change to the prompt made the answers better or worse.
That is where most AI prototypes are when a team asks "can we put this live?"

## Background

I worked as a DevOps engineer at Nationale Nederlanden, in banking, savings and investments.
In a bank, a small mistake can make the news, so every change goes through a pipeline, access
is as narrow as possible, and nothing sensitive ends up where it shouldn't. I applied the same
discipline here, scaled down to what a small team can maintain.

## Scorecard: before and after

| Area | Before | After | Evidence |
|---|---|---|---|
| Tests | none | 199 automated tests: pricing, API, failure paths, log privacy | [`tests/`](../tests) |
| CI | none | lint and tests on Python 3.12 and 3.13 on every push to main and every pull request | [`ci.yml`](../.github/workflows/ci.yml) |
| Supply chain | unpinned | actions pinned to commit SHAs, base images to digests, locked dependencies, Dependabot with a 7-day cooldown | [`dependabot.yml`](../.github/dependabot.yml) |
| Container | none | multi-stage image, non-root, healthcheck, Trivy scan fails the build on fixable HIGH/CRITICAL findings | [`Dockerfile`](../Dockerfile) |
| Secrets | API key in an env var | **none**: GitHub → Google and app → Anthropic both use workload identity federation | [`github.tf`](../infra/github.tf), [`federation.py`](../src/offerte_assistent/federation.py) |
| Cost control | unlimited | per-IP rate limits, a cost cap per conversation and per day, reserved before each call | [`limits.py`](../src/offerte_assistent/limits.py) |
| Resilience | SDK defaults (up to a 10-minute wait), then the raw error on screen | timeouts, a bounded retry, a circuit breaker, and a scripted questionnaire as fallback | [`fallback.py`](../src/offerte_assistent/fallback.py) |
| Logging | print statements | structured JSON with a request ID; no customer text, no IP addresses | [`logs.py`](../src/offerte_assistent/logs.py) |
| AI quality | "looks fine" | 22-case eval suite, code checks plus an LLM judge that is itself tested | [`evals/`](../evals/README.md) |
| Infrastructure | a laptop | Terraform with remote versioned state; the app deploys automatically; monitoring and alerts | [`infra/`](../infra/README.md) |

## Architecture tour: one chat message

Every message passes a series of checks. Each one exists because of a specific way an AI
feature fails in production.

```mermaid
flowchart TD
    A[Customer message] --> B{Rate limit per IP<br/>10/min, 100/day}
    B -- over the limit --> B1[429 + Retry-After]
    B -- ok --> C{Questionnaire<br/>already started?}
    C -- yes --> Q[Scripted questionnaire<br/>no AI, no cost]
    C -- no --> D{Reserve worst-case cost<br/>per conversation + per day}
    D -- cap reached --> Q
    D -- ok --> E{Circuit breaker}
    E -- open --> Q
    E -- closed --> F[Claude, signed in<br/>without a key]
    F -- error / unusable reply --> Q
    F -- reply --> G[Prices from the price list,<br/>calculated by code]
    G --> H[Answer + draft quote]
```

- **Rate limit:** stops one visitor or bot from using up the budget. On Cloud Run the client
  address comes from the last `X-Forwarded-For` entry, so a forged header doesn't help, and IPv6
  clients are limited per /64 network.
- **Cost reservation:** before each call the worst-case cost is booked against both caps, and the
  real cost replaces it afterwards. Parallel requests can't slip under a cap together.
- **Circuit breaker:** after three failed turns in a row the app stops calling Claude for a minute,
  so customers don't each wait for a timeout; then one trial call checks whether Claude is back.
- **Fallback:** if Claude is down, too slow, over budget or gives an unusable reply, the customer
  can still finish the request: the chat continues with fixed questions, and the installer gets
  the request without a draft quote.
- **Keyless sign-in:** on Cloud Run the app gets a short-lived identity token for its own Google
  service account from the metadata server and exchanges it at Anthropic. A federation rule
  accepts exactly that service account, for one workspace. Nothing is stored that could leak or
  needs rotating, and access can be revoked in one place.

## Architecture tour: from push to production

```mermaid
flowchart LR
    P[git push to main] --> T[Lint + tests<br/>3.12 / 3.13]
    P --> I[Build image<br/>smoke test + Trivy scan]
    P --> TF[Terraform<br/>fmt + validate]
    T --> D
    I --> D
    TF --> D
    D[Sign in to Google<br/>without a key] --> R[Push the tested image,<br/>deploy by digest]
    R --> N[New revision,<br/>no traffic yet]
    N --> S{Smoke test<br/>its own URL}
    S -- pass --> L[Move all traffic]
    S -- fail --> K[Previous version<br/>keeps serving]
```

- **The tested image is the deployed image:** the deploy job takes the exact image that passed the
  scan and deploys it by digest, not by a tag that could be moved.
- **Test before traffic:** a new revision starts without visitors and gets its own URL. Only when
  a smoke test from outside passes does the traffic move. A release that doesn't start or fails
  the smoke test never reaches a customer, and rolling back is one command.
- **Narrow access:** GitHub can only act as a deployer for this repository, the `main` branch,
  this workflow and its `production` environment. That identity may push to one image repository,
  update one Cloud Run service and run it as the app's own service account (which has no roles),
  nothing else.

## Evals: measuring the AI, and the judge

Unit tests check the code. They can't tell you whether a prompt change made the answers worse. So
the eval suite sends 22 fixed conversations through the app's real Claude call and grades each
reply. Code checks cover everything that can be checked exactly: status, quote lines and
quantities, extracted fields, no amounts in the answer, formal address, at most two questions.
An LLM judge (Claude Sonnet) covers tone, repeated questions and each case's specific point,
such as "doesn't promise a discount".

**The judge has to be tested too.** In the first runs it marked good answers as wrong: a field
called `herhaling` ("repetition") was read the wrong way round, and the cheaper model sometimes
contradicted its own explanation. After clearer field names, reasoning before the verdict and a
stronger model, a separate check now feeds the judge five deliberately bad answers (a promised
discount, giving in to a prompt injection, re-asking details the customer already gave, a rude
reply, an empty one) and one good one. Sonnet judges all six correctly. If the judge can't fail a
bad answer, its passes mean nothing.

**Measuring made improving concrete.** The baseline scored 42 of 44 (22 cases, two runs each).
Both failures were real: for a vague first message, Claude asked three questions where the
prompt allows two. One targeted prompt change brought it to 44 of 44, and the suite showed that
no other case got worse. A full run costs about $1.

This is the part I enjoy most, and where the most improvement is left. Output tokens are about
half the cost, because every turn rewrites the whole request and quote. Making the bot cheaper,
more precise and more concise is exactly what this suite is for: change one thing, run it, and
know.

**Follow-up:** the evals have since grown into a 30-case golden set with a history of quality, cost and
latency per run, and a quality gate in CI that signs in without a key. Read
[Testing an AI feature like code: evals with a quality gate in CI](case-study-evals.md).

## Toolset

| Layer | Tools | Why |
|---|---|---|
| Application | Python 3.12, FastAPI, Pydantic | typed request validation, one consistent error shape |
| Dependencies | uv, `uv.lock` | fast, reproducible installs; CI refuses an out-of-date lock file |
| Quality | pytest, ruff | 199 tests in seconds; lint and formatting enforced in CI |
| Container | Docker (multi-stage), Trivy | small non-root image; known, fixable HIGH/CRITICAL vulnerabilities fail the build |
| CI/CD | GitHub Actions, Dependabot | pinned actions, least-privilege workflows; workflows also checked with actionlint and zizmor before each commit |
| Infrastructure | Terraform, Google Cloud Run, Artifact Registry | everything as code; scales to zero; immutable image tags |
| Identity | Workload Identity Federation (Google and Anthropic) | no stored secrets anywhere |
| Observability | structured logs, Cloud Logging, log-based metrics, uptime checks, alerts, a dashboard | the app logs facts, not customer data; alerts by e-mail |
| AI | Claude Opus (app), Claude Sonnet (judge), structured outputs | schema-checked replies; prices never come from the model |
| Evals | custom runner, code checks, LLM judge, judge check | resumable runs, per-case traces, cost per run |

## How I work

I build with AI assistance (Claude Code), and I use it the way I would expect a team to use it.
This project went from prototype to the setup above in about two days.
I decide the architecture and the trade-offs. Every change gets a review by a separate AI reviewer
before it lands, and every finding is either fixed or written down as a known limit. Anything
that touches money or infrastructure, such as `terraform apply`, a paid eval run or a push to
production, I run and check myself; the eval runner won't spend money until I approve the exact
code it will run (`--approve-harness`).

The honest limits are written down too. The rate limits and cost caps live in memory, so they
reset when the instance restarts or scales to zero (Cloud Run keeps an idle instance at most
about 15 minutes, possibly less; the uptime check every 5 minutes mostly keeps it warm). The hard
limit is the spend limit at Anthropic, and the service runs as a single instance on purpose.
Requests aren't stored or sent anywhere yet: the installer's view is a panel on the same demo
page. Cloud Run's own request log keeps visitor IP addresses for 30 days, and the chat text goes to Anthropic in the US, which a real deployment
needs in its privacy statement.

## What I would look at in your product

The same questions, applied to your AI feature: Do you know what a conversation costs, and what
stops a bad day from becoming an expensive one? What happens when the model API is slow or down?
Can you tell whether last week's prompt change made the answers better? Where are your secrets,
and who could deploy? Can you see a problem before a customer reports it?

That is what my two-day production check covers, with a short report of the 5 to 10 changes
that matter most for your product. Interested? Email me at
[stef@stefdeheij.nl](mailto:stef@stefdeheij.nl) or find me on
[LinkedIn](https://www.linkedin.com/in/stef-de-heij-b38210169/).

---

Code, tests, evals and infrastructure: [github.com/StefdeHeij/offerte-assistent](https://github.com/StefdeHeij/offerte-assistent).
This is my own project, not client work.
