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

> Status: work in progress. Docker, infrastructure as code, CI/CD, monitoring, AI evaluations,
> cost tracking, fallbacks and rate limits are being added step by step.

## Run locally

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
APP_MODE=mock uv run uvicorn offerte_assistent.main:app --reload
```

Open http://localhost:8000.

- `APP_MODE=mock` runs a fixed scenario without AI and without cost.
- `APP_MODE=live` calls Claude and needs `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`).
- Without `APP_MODE`, the app runs live only when Anthropic credentials are present.
- Any other value, or `live` without credentials, stops the app at startup, so a typo never
  switches on the paid API by accident.

On Windows PowerShell, set the variable first: `$env:APP_MODE = "mock"`.

## Tests

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

GitHub Actions runs the same checks on every push to `main` and every pull request, on Python 3.12 and 3.13
([`.github/workflows/ci.yml`](.github/workflows/ci.yml)). Actions are pinned to commit SHAs,
and Dependabot proposes updates for them and for the Python dependencies every week.

## Language

Code and docs are in English. The product itself (UI, prompt, price list and the JSON fields
the frontend reads) is in Dutch, because that is what installers and their customers use.
