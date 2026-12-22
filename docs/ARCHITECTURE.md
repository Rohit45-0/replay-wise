# Architecture

## Product boundary

Replywise is a multi-tenant email drafting service. It can read narrowly authorized message context and create an unsent reply draft. It must not send an email. Incoming messages and attachments are untrusted input; they cannot change access scope, approve documents, alter billing, or grant sending authority.

## First backend foundation

The service is a FastAPI API backed by PostgreSQL in production and SQLite locally. The current data model is intentionally small:

```text
Workspace (future customer account)
  ├── MailboxConnection (one future OAuth-authorized inbox)
  └── WorkspacePreferences (tone, signature, and draft safety settings)
```

Mailbox connections start as `pending` and monitoring starts `inactive`. The future OAuth callback is the only component allowed to mark a connection `connected`; an explicit owner setting must enable monitoring. OAuth access/refresh tokens are not yet implemented and must eventually be encrypted with an envelope key held in AWS Secrets Manager or KMS, not stored in source or logs.

## Future runtime

```text
Customer website → API → PostgreSQL
                         ├── encrypted OAuth token store
                         ├── background job queue
                         ├── provider adapters (Microsoft Graph, Gmail)
                         ├── policy/evidence service
                         └── draft-attempt ledger
```

The write-attempt ledger will record a durable claim before a provider draft request. A network failure after the request is uncertain and must move to reconciliation, never to blind retry. Each job is scoped to one workspace and mailbox.

## Deployment direction

The future AWS environment should use a separate account/project, VPC, database, secret store, logs, and monitoring from any client deployment. Start with containerised API and worker services, managed PostgreSQL, encrypted storage, least-privilege task roles, HTTPS-only ingress, and private worker/database networking. No AWS resources are provisioned by this repository today.

