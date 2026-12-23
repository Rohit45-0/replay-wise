# Architecture

The website and FastAPI endpoints share an origin. Cognito verifies customer email, handles password recovery and authenticates users. The server turns a verified Cognito subject into an opaque eight-hour session. Browser writes require the configured origin and a custom request header. Workspace ownership comes from the session. Mailbox consent is independent of customer sign-in and bound to the session that started it.

Gmail uses a Google OAuth web client, session-bound state and PKCE, and encrypted offline access credentials. The Gmail mailbox key uses Google's stable subject. Activation records the current Gmail history ID. The worker reads new Inbox message additions and commits each page with its ledger entries. An expired history checkpoint is recorded as a gap and replaced with the current checkpoint; messages in that gap require manual review. Gmail drafts use the source thread ID, matching subject and RFC reply headers.

The Outlook worker polls Inbox receipt windows from the activation timestamp. It keeps the next page and the enqueued immutable message IDs in the same transaction. A unique database constraint associates each message with its workspace and Microsoft mailbox identity. Activation remains the owner's choice across same-mailbox reconnects and temporary access interruptions. An expired plan blocks processing and advances the intake boundary until access is restored. Explicit pause and disconnect stop intake. Working hours control processing of eligible queued arrivals.

Each account row serializes the worker and changes to policy, approved sources, connection or account. A worker commits a durable claim before processing a message. If it exits unexpectedly, the activity stays uncertain. Checking an uncertain item in the connected mailbox and marking it reviewed closes the activity. It never resubmits the provider write.

The worker uses the selected message, bounded Inbox and Sent Items conversation previews and approved excerpts for that recipient. It holds attachments and ambiguous recipients. The Bedrock request receives bounded, untrusted inputs. Output requires validated quotes from known sources. Deterministic checks and model review reduce risk but do not establish factual correctness. The only Microsoft write creates an unsent reply draft.

PostgreSQL stores scoped records, session digests and checkpoints. Token caches, source text and stored subjects are encrypted in the application with a key derived from a generated Secrets Manager secret. The deployment uses encrypted RDS, TLS with the RDS CA bundle, separate migration privileges and private subnets.

Stripe-hosted Checkout and the customer portal handle subscriptions and cancellation. A verified webhook synchronizes the current paid period for the configured price. Trial expiry and payment entitlement are checked by the worker. Daily generation caps and a bounded polling interval limit usage.

The release runs API Gateway over HTTPS, with separate web, worker and migration functions. The once-per-minute worker uses the database as its queue. Alarms cover failed web/worker invocations, missed worker invocations and mailbox-processing errors. The staging topology has one NAT gateway and a single-AZ database. A production stack enables Multi-AZ RDS and longer backups.

