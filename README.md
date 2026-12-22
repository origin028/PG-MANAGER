# Origin Living · PG Management Platform

[![CI](https://github.com/origin028/PG-MANAGER/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/origin028/PG-MANAGER/actions/workflows/ci.yml)
[![Deploy API](https://github.com/origin028/PG-MANAGER/actions/workflows/deploy-api.yml/badge.svg)](https://github.com/origin028/PG-MANAGER/actions/workflows/deploy-api.yml)

Software for running paying-guest (PG) homes: residents and online KYC, rooms and beds, monthly rent,
security deposits, expenses, complaints, food menu and meal passes, announcements and attendance.
One app serves owners, residents and kitchen staff on iOS, Android and the web, all against a single API.

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Getting started](#getting-started)
- [Quality checks](#quality-checks)
- [CI/CD](#cicd)
- [Configuration](#configuration)
- [Deployment](#deployment)
- [Contributing](#contributing)
- [Security](#security)

## Features

| Owner | Resident | Kitchen |
|---|---|---|
| Dashboard across multiple PGs: occupancy, rent collected, items needing attention | Rent due countdown, pay by UPI, receipts | Today's menu and headcount |
| Add residents (they finish their own details and KYC); approvals with KYC review | Self sign-up via a PG's join QR code | Meal pass scanning |
| Rooms and beds, with free / full filters | Food menu with "now serving / up next" | |
| Dues with WhatsApp reminders and calls; confirm UPI payments by UTR | Report issues with photos and track status | |
| Expenses, finance reports, staff, leads, complaints, announcements | Deposit and stay details, announcements | |
| Automatic monthly invoices, rent reminders, KYC deadlines | Email/mobile sign-in, OTP password setup | |

Business rules worth knowing:

- One RENT invoice per resident per month, generated automatically; jobs are idempotent.
- Security deposit is an append-only ledger. On move-out **50% is refunded** (`DEPOSIT_REFUND_PERCENT`),
  less unpaid dues or damages.
- KYC documents are **encrypted at rest** (`ENCRYPTION_KEY`) and visible only to the owning company. Residents tick a
  consent box before sending ID photos; the server stores the time and the policy version.
- If KYC is not verified by the deadline (default 7 days), the resident's access pauses automatically.

## Architecture

The API has two data backends, picked with `DATA_BACKEND`. **The live one is `firestore`**: the API runs on Render
and keeps everything, ID photos included, in Google Firestore. `postgres` is the older full-featured backend
(SQLAlchemy + Alembic); it is kept working and its tests still run, but it is not deployed.

```
 iOS / Android / web app (apps/mobile)  ─┐
 Landing website (apps/web)             ─┴─ HTTPS ─▶  FastAPI (apps/api, Render) ─▶ Google Firestore
                                                            │                       (data, encrypted ID photos)
 Render cron ─▶ KYC deadlines · KYC reminders · rent ───────┤
                                                            └─▶ Email (Brevo/SMTP) · Expo push notifications
```

`apps/checkout-web` (payment-link page) is **not deployed and does not work with Firestore**: it calls routes that
only exist in the Postgres backend and an old server address. Residents pay inside the app by UPI.

| Layer | Technology |
|---|---|
| API | Python 3.14, FastAPI, SQLAlchemy 2, Alembic, Pydantic |
| Database | Google Firestore (live); PostgreSQL 16 (Postgres backend, not deployed) |
| App | Expo SDK 58, React Native 0.88, expo-router, TypeScript |
| Landing site | Next.js 16, Tailwind CSS 4 |
| Hosting | Render (API, always-on paid plan, `infra/render/render.firestore.yaml`), Vercel (web app and landing site) |

More detail: [docs/architecture.md](docs/architecture.md), [docs/api-contract.md](docs/api-contract.md),
[docs/database-schema.md](docs/database-schema.md).

## Repository layout

```
apps/
  api/            FastAPI backend: the only backend
  mobile/         Expo app for owners, residents and kitchen (iOS, Android, web)
  web/            Next.js landing website and enquiry form
  checkout-web/   React payment-link page. NOT deployed; does not work with DATA_BACKEND=firestore
  admin/          Legacy Flutter owner app (superseded by apps/mobile, not deployed)
  resident/       Legacy Flutter resident app (superseded by apps/mobile, not deployed)
packages/
  api-client/     Typed API client generated from docs/openapi.json
docs/             Deployment guide, architecture, API contract, database schema
infra/
  docker/         Local PostgreSQL (docker compose)
  firebase/       Google Cloud setup scripts (Cloud Run option, not the live setup)
  render/         Render blueprints: render.firestore.yaml (live), render.yaml (Postgres)
.github/          CI, API deployment, Dependabot, PR template
Makefile          Common commands
```

## Getting started

**Prerequisites:** Python 3.12+, Node.js 22, Docker (or a local PostgreSQL 16).

```bash
# 1. Backend
make setup        # virtualenv + dependencies; copies apps/api/.env.example to apps/api/.env
make db-up        # PostgreSQL in Docker
make migrate      # create the schema
make dev          # API on http://localhost:8000 (Swagger at /api/v1/docs)

# 2. App (new terminal)
cd apps/mobile && npm install && cd ../..
make app          # press w for web, i for the iOS simulator, or scan the QR with Expo Go
```

In development the email provider is `MOCK`: OTP codes are printed in the API log.
To try the app with sample data, seed the local demo database:

```bash
cd apps/api && .venv/bin/python scripts/seed_demo_pg_data.py && .venv/bin/python scripts/seed_demo_extras.py
```

Demo logins (local only; the seed scripts refuse to run in production):

| Role | Login | Password |
|---|---|---|
| Owner | `admin` | `admin` |
| Resident | `0000000000` | `0000000000` |
| Kitchen | `kitchen` | `kitchen` |

Landing website: `npm install && npm run dev -w @pg/web` (http://localhost:3000).

## Quality checks

```bash
make check        # everything CI runs, in one command
```

| Command | What it does |
|---|---|
| `make lint` | Ruff static checks on the API |
| `make test` | API test suite against PostgreSQL (~440 tests, includes migration drift check) |
| `cd apps/api && .venv/bin/pytest launch_checks` | Firestore launch checks: the real app on an in-memory Firestore (no emulator, no credentials) |
| `make audit` | Known-vulnerability scan of Python dependencies |
| `make app-check` | App typecheck, lint and production web build |
| `make web-check` | Landing site lint and production build |
| `make checkout-check` | Payment page tests and build |

## CI/CD

| Workflow | Trigger | What it does |
|---|---|---|
| [`ci.yml`](.github/workflows/ci.yml) | Every pull request and push to `main` | Firestore launch checks and a secret scan (gitleaks) on **every** pull request; API lint, tests on PostgreSQL 16, dependency audit, Docker image build; app typecheck, lint, release-settings check, web build; landing site build; payment page tests. The other jobs run only for the parts that changed. `CI passed` is the single required check. |
| [`deploy-api.yml`](.github/workflows/deploy-api.yml) | CI green on `main`, or manual | Google Cloud Run option only (not the live Render setup): builds the API image, deploys Cloud Run, then smoke-tests `/api/v1/health`. Inactive until the GCP variables below are set. Render deploys are started by hand from the Render dashboard (`autoDeploy: false`). |
| Vercel Git integration | Every push | Preview deployment for each pull request, production deployment from `main` for `apps/mobile` and `apps/web`. |
| [Dependabot](.github/dependabot.yml) | Weekly / monthly | Grouped dependency updates for Python, npm, Docker and GitHub Actions. |

**Enabling Cloud Run deployment (optional, not the live setup).** Run `infra/firebase/deploy.sh` once to create the Google Cloud resources, then
add these repository variables (Settings → Secrets and variables → Actions → Variables):

| Variable | Example |
|---|---|
| `GCP_PROJECT` | `originpg` |
| `GCP_REGION` | `asia-south1` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | `projects/123/locations/global/workloadIdentityPools/github/providers/github` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | `deployer@originpg.iam.gserviceaccount.com` |

Authentication uses Workload Identity Federation, so no long-lived keys are stored in GitHub.
Protect the `production` environment with required reviewers to add a manual approval step.

**Recommended branch protection for `main`:** require pull requests, require the `CI passed` check, block force pushes.

## Configuration

| Where | Variable | Purpose |
|---|---|---|
| API | see [`apps/api/.env.example`](apps/api/.env.example) | `DATA_BACKEND=firestore`, Google project and credentials, secrets, email, CORS, UPI ID, billing start month, monitoring. In production the API refuses to start if a secret is missing or weak. |
| App (`apps/mobile`) | `EXPO_PUBLIC_API_URL` | API address, baked in at build time |
| | `EXPO_PUBLIC_APP_URL` | Public address of the web app (used in join QR links) |
| | `EXPO_PUBLIC_WEBSITE_URL` | Landing site address; the app links to its `/privacy`, `/terms` and `/delete-account` pages |
| | `EXPO_PUBLIC_DEMO` | `1` runs the app on built-in sample data with no backend; only the `demo` EAS profile may set it |
| Landing (`apps/web`) | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_APP_URL` | API and app addresses |

**Release builds check their settings** (`apps/mobile/build-env.js`, run from `app.config.js`): every EAS profile
except `demo` and `development`, and the Vercel production deploy, stop with an error if `EXPO_PUBLIC_API_URL` (and, for
phone builds, `EXPO_PUBLIC_APP_URL`) or `EXPO_PUBLIC_WEBSITE_URL` is missing, not https, or a local address, or if
`EXPO_PUBLIC_DEMO=1`. `node build-env.check.js` tests the rules.

`ENVIRONMENT` defaults to **production**. Never commit `.env` files; only `.env.example` templates are tracked.

## Deployment

Step-by-step guide: **[docs/DEPLOY.md](docs/DEPLOY.md)**.

| Piece | Host | Root directory |
|---|---|---|
| API and daily jobs | Render (`infra/render/render.firestore.yaml`) | `apps/api` |
| Database | Google Firestore | - |
| Owner / resident web app | Vercel | `apps/mobile` |
| Landing website, Privacy Policy, Terms, account deletion form | Vercel | `apps/web` |
| Payment page | not deployed | `apps/checkout-web` |
| Phone apps | EAS Build → App Store / Play Store | `apps/mobile` |

## Contributing

1. Branch from `main`: `feat/…`, `fix/…`, `chore/…`.
2. Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat(api): …`, `fix(mobile): …`).
3. Database changes need an Alembic migration: `make migration m="describe the change"`.
4. In `apps/mobile`, add packages with `npx expo install <pkg>` so versions match the Expo SDK.
5. Run `make check`, open a pull request, fill in the template, and wait for `CI passed` and one review.

## Security

See [SECURITY.md](SECURITY.md) for the security model and how to report a vulnerability.

## License

[Boost Software License 1.0](LICENSE)
