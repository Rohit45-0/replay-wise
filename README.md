# Replywise backend

Replywise prepares **unsent** email-reply drafts for customers who connect a mailbox. They review and send every email themselves.

This repository is a new commercial-product codebase. It is independent of the earlier client deployment: it contains no client code, Microsoft credentials, mailbox tokens, runtime database, documents, or message data.

## Current scope

The initial backend establishes a small, testable foundation for the product:

- FastAPI service with health and version endpoints.
- Multi-workspace data model for a future customer account, mailbox connection, and reply preferences.
- Development-only onboarding API used to exercise the model before the website and account authentication are built.
- Docker and PostgreSQL-ready configuration for a future AWS deployment.

It deliberately does **not** contact Microsoft, Google, an AI model, a payment provider, or a real mailbox. OAuth, authentication, billing, encrypted token storage, background processing, and mailbox provider adapters are the next planned stages.

The onboarding routes are disabled when `REPLYWISE_ENV` is not `development` or `test`; they are not a substitute for customer authentication.

## Safety boundary

Replywise will create drafts only. Automatic email sending is out of scope. A mailbox connection must remain inactive until OAuth consent succeeds and the owner explicitly enables monitoring. Sensitive or unclear messages will be held for review in the later processing service.

## Run locally

Requires Python 3.12+.

```powershell
py -3.12 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
pip install -e .
Copy-Item .env.example .env
uvicorn replywise.main:app --reload
```

Open `http://127.0.0.1:8000/docs` for the development API documentation.

Run tests:

```powershell
pytest
```

## Repository layout

```text
src/replywise/       Application package
tests/               API and persistence tests
docs/                Product and architecture decisions
Dockerfile           Production container image
docker-compose.yml   Local API + PostgreSQL environment
```

## Configuration and secrets

Use environment variables or a managed secret store. Never commit `.env`, OAuth client secrets, access/refresh tokens, payment keys, model keys, customer documents, or message content. The database URL in `.env.example` is local-only and contains no credential.

See [architecture](docs/ARCHITECTURE.md) and [product decisions](docs/PRODUCT_DECISIONS.md).

