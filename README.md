# Replywise

Replywise is a Gmail and Outlook drafting assistant. The website has an interactive sample inbox. Customers sign up, verify their email, connect a Gmail or Microsoft 365 work mailbox and explicitly enable unsent reply drafts. The workspace shows drafts, held items, usage settings, approved sources, account controls and billing.

The site offers two paths: Personal runs the one-mailbox pilot; Enterprise accepts team inquiries while multi-user administration is built. Personal Gmail users can optionally connect the same Google account's Calendar to suggest open times in meeting drafts, check availability and prepare an event. Creating an event and inviting a guest requires a separate approval for each proposal.

## Local preview

From this repository in PowerShell with Python 3.12:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:REPLYWISE_ENVIRONMENT = 'development'
.\.venv\Scripts\python -m uvicorn --app-dir src replywise.main:app --host 127.0.0.1 --port 8000
```

Visit http://127.0.0.1:8000 for the interactive fictional demo or /app for the workspace. Customer sign-in requires a Cognito app client. Google and Microsoft consent, Bedrock and Stripe require their own configuration. Store provider secrets in the environment outside the source directory during local integration work. Use fictional content for tests.

```powershell
.\.venv\Scripts\python -m pytest
```

The suite exercises the HTTP routes, database migrations, tenant isolation, session handling, mailbox consent state, billing signatures, policy decisions and durable write attempts. External services in these tests are doubles. CI additionally runs the pilot tests against PostgreSQL.

## Staging

The AWS release uses API Gateway, Lambda, Cognito, RDS PostgreSQL and an EventBridge schedule. Start with the [staging runbook](docs/STAGING.md). The [architecture](docs/ARCHITECTURE.md) and [product decisions](docs/PRODUCT_DECISIONS.md) cover data flow, operator controls and launch scope.

