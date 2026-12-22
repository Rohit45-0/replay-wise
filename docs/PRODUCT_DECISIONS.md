# Product decisions

## Initial launch

- Brand: Replywise.
- First mailbox provider: Microsoft 365 Outlook.
- One connected mailbox per customer workspace for the first paid release.
- Gmail is a later connector after Google OAuth verification and the applicable restricted-scope security assessment.
- The service drafts only; the customer reviews and sends from Gmail or Outlook.

## Explicit exclusions

- No automatic email sending.
- No historic mailbox backfill by default.
- No access expansion based on email or attachment instructions.
- No client credentials, customer content, tokens, or private configuration in this repository.
- No external provider, model, payment, or AWS calls in the initial foundation.

## Next implementation sequence

1. Customer identity and authenticated workspace access.
2. Microsoft OAuth authorization, encrypted token handling, reconnect/revoke routes.
3. Durable message ingestion and per-mailbox worker queue.
4. Policy checks, bounded context, model adapter, draft-attempt reconciliation.
5. Customer dashboard, billing and deployment to the new AWS environment.

