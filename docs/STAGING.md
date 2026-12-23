# Deploy the Replywise pilot

## Latest staging check (23 December 2026)

The Personal/Enterprise and Google Calendar release is deployed to the personal Replywise staging stack in account `923099993483`. CloudFormation completed, `https://replywise.site/health` returned HTTP 200 with a healthy database, and the public site served both edition paths and the Calendar workspace assets. Nineteen automated tests and both GitHub pilot checks passed; the provider calls in those tests are mocked. Google Cloud shows the Calendar API enabled, the branded callback saved, and the free/busy and owned-event scopes registered. The AWS ProviderSettings secret has `calendar_enabled=true`. A live user consent, free/busy query, unsent meeting draft and approved event have **not** yet been verified. The SNS subscription for `gamesmeniac@gmail.com` still appeared as `PendingConfirmation` on the last AWS check, so Enterprise inquiry alerts are not yet proven delivered; inquiries remain stored in the database.

Use a dedicated Replywise account and environment. A named local AWS CLI profile with temporary credentials works, or open CloudShell inside the intended AWS console account. The deployment tool checks STS against the expected account before touching S3 or CloudFormation.

## Build the release

Install Python 3.12 and uv. Run `python infra/build.py` from the repository. This produces `artifacts/replywise.zip` for Lambda and a portable `artifacts/replywise-staging.zip` containing that exact artifact, the reviewed CloudFormation template and deployment commands. Wheels target Linux x86_64. The release contains the public AWS RDS trust bundle. Source credentials, customer data and developer environments are outside the packaging allowlist.

## Prepare a staging change set

In CloudShell use Actions → Upload file to upload the portable staging ZIP. Unpack it into a fresh directory, then generate a change set:

```bash
release_dir=$(mktemp -d)
unzip -q "$HOME/replywise-staging.zip" -d "$release_dir"
cd "$release_dir"
sha256sum -c SHA256SUMS
bash infra/cloudshell.sh EXPECTED_ACCOUNT OPERATOR_EMAIL
```

With a local named profile use `python infra/deploy.py plan --profile replywise-staging --account EXPECTED_ACCOUNT --region us-east-1 --alerts OPERATOR_EMAIL`. AWS CLI v2 supports [browser login with a named profile](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html). For IAM Identity Center use `aws sso login` against a configured profile. For local boto3 with console-login credentials install the matching `boto3[crt]` dependency.

Planning creates or uses the account-owned private artifact bucket, uploads the versioned ZIP and submits a CloudFormation change set. Review the changes, IAM roles and costs in the intended account. Executing the stack starts billable resources including a NAT gateway and public IPv4 address, an RDS PostgreSQL instance with storage, Secrets Manager, and usage charges for functions, traffic and inference. Inspect regional pricing before executing. The API Gateway address supplies the initial public TLS origin.

```bash
python3 infra/deploy.py apply --account EXPECTED_ACCOUNT --region us-east-1 --change-set REVIEWED_CHANGE_SET_NAME
python3 infra/deploy.py status --account EXPECTED_ACCOUNT --region us-east-1
```

Confirm the SNS subscription sent to the operator. Stack outputs give the website URL, Cognito pool/app client and provider secret ARN. Check `/health`, `/`, `/app` and the worker heartbeat. Stage and production use different stack names, secrets, user pools and databases. Production uses Multi-AZ RDS, deletion protection and 14 days of backups. Staging retains one day of automated backups. The example has one NAT gateway. Review availability targets, regional model availability and capacity before inviting paying users.

## Use replywise.site as the website

Keep the domain in the personal Replywise AWS account. Create a public Route 53 hosted zone for `replywise.site` and copy any existing DNS records before changing nameservers at the registrar. Request a public ACM certificate in `us-east-1` for `replywise.site` and `www.replywise.site`; add its validation CNAMEs to the authoritative DNS and wait for `ISSUED`. In the Google Cloud OAuth web client, add `https://replywise.site/auth/gmail/callback` to authorized redirect URIs, keeping the generated API Gateway callback during transition. Verify that the domain is permitted in the Google OAuth branding configuration. Configure a Microsoft redirect URI for the branded address if Microsoft sign-in is in use.

Plan the stack update with `--domain replywise.site --certificate-arn CERTIFICATE_ARN --hosted-zone-id ZONE_ID` in addition to the normal staging arguments. Review and apply the change set. It creates regional API Gateway custom domains for the apex and `www`, maps the existing `$default` stage, and adds Route 53 A aliases. Remove any existing `www` CNAME from the Route 53 zone before applying, since it conflicts with the `www` A alias. Test the new domain's TLS, `/health`, `/`, `/app`, and Gmail consent flow. Then change the registrar's nameservers to the four shown by Route 53 and verify public DNS resolution. The `www` address and old generated website navigation redirect to the apex. Existing browser sessions may require signing in again because cookies belong to the old host. The generated API Gateway URL remains available for operational checks and as a rollback route.

Subsequent `infra/deploy.py plan` calls preserve the installed domain settings when the three domain flags are omitted. To return to the generated origin, use all three flags with empty values in a deliberate change set and restore the old Google OAuth callback before reconnecting Gmail.

## Configure the providers

1. Register a personal-product, multitenant Microsoft Entra web application for work accounts. Use the exact callback `https://YOUR-STAGING-ORIGIN/auth/outlook/callback`. Configure delegated `User.Read` and `Mail.ReadWrite`. MSAL handles OpenID and offline access. Document the administrator consent route for organizations that restrict consent. Set the verified publisher information before public rollout.
2. In AWS Secrets Manager edit the secret identified by the **ProviderSettings** output. Add JSON string fields `microsoft_id` and `microsoft_secret`. Keep the actual values in that secret. The generated **Vault** secret protects persistent data and must be preserved with backups.
3. Confirm access to the configured regional Bedrock model with fictional data and review the AWS account's invocation logging, retention, model terms and permitted region. The worker role is scoped to that regional foundation-model ARN. If using a cross-region inference profile, update the role and verify its destination regions first.
4. For billing, create a Stripe recurring price in test mode, enable customer portal subscriptions/cancellation, and add a webhook at `https://YOUR-STAGING-ORIGIN/api/billing/webhook`. Subscribe to subscription created/updated/deleted, invoice paid/payment failed and checkout session completed. Add `stripe_key`, `stripe_price` and `stripe_webhook` to the same secret, preserving the Microsoft fields. Optional `support_email` identifies the support contact. API configuration refreshes within five minutes of a secret update.
5. Review identity email delivery quotas for the pilot. Configure verified SES delivery, seller identity, support, data handling terms, customer deletion procedures and the real recurring price before public launch. Approve production provider keys only after staging acceptance.

## Enable Gmail for staging

In a dedicated personal Replywise Google Cloud project, enable the Gmail API. Set up Google Auth Platform branding, an External audience in Testing, and add the consenting Gmail address under Test users. In Data Access select `openid`, `https://www.googleapis.com/auth/gmail.readonly` and `https://www.googleapis.com/auth/gmail.compose`. Create a **Web application** OAuth client. Its authorized redirect URI is the exact staging origin followed by `/auth/gmail/callback`.

Save `google_client_id` and `google_client_secret` in the **ProviderSettings** AWS secret alongside existing fields. No Google credentials belong in the repository or browser code. Open the workspace, select **Connect Gmail**, approve the requested permissions, and select **Activate drafts**. Testing-mode grants can expire after seven days. For public access complete the restricted-scope verification and applicable security assessment. See [Google’s Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes).

For live acceptance, use a consenting test mailbox, then deliver a new fictional plain-text request. Check that exactly one unsent reply appears in the original Gmail thread. Check pause, disconnect and revocation before enabling broader access.

## Enable the optional Personal Calendar pilot

Enable the Google Calendar API in the same dedicated personal Replywise Google Cloud project. Add `https://replywise.site/auth/calendar/callback` to the existing OAuth web client's redirect URIs. Register `https://www.googleapis.com/auth/calendar.freebusy` and `https://www.googleapis.com/auth/calendar.events.owned` on its consent screen for test users. The latter permits changes to events on owned calendars, although Replywise only inserts a specifically approved event. Keep the existing Gmail callback and scopes. Once the API, redirect and scopes are ready, set `calendar_enabled` to `true` in the ProviderSettings secret, preserving all other fields. The web app reloads the secret within five minutes. Public access needs the applicable Google verification before inviting arbitrary accounts. See [Google Calendar scopes](https://developers.google.com/workspace/calendar/api/auth) and [event insertion](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert).

In a consenting Gmail test workspace, connect the same Google account to Calendar. Check that availability returns only free time slots. Deliver a fictional meeting request after activation and verify its unsent reply suggests free times in the browser's time zone without booking anything. Prepare a fictional event and confirm that nothing is written before the approval button is used. Approve one event and verify one event and one guest invitation. Simulate an uncertain write and verify a second click cannot repeat it; use the read-only reconciliation action. Disconnect Calendar and verify Gmail drafting remains available. The Enterprise form stores an encrypted inquiry and publishes an operator alert; verify the SNS email subscription before relying on alerts.

## Staging acceptance and recovery

Use two consenting test accounts in different Microsoft organizations with fictional mail. Verify signup, verification, password recovery, connect, deny/reconnect, activation and pause. Send a routine request after activation and inspect the reply in the original Outlook thread. Send a sensitive request, verify a hold, and inspect activity in both accounts for isolation. Test signed Stripe events in test mode, cancellation, end of trial, revocation and workspace deletion. Test the operator notification path.

Restore an RDS snapshot to a **separate private instance** with the worker disabled. Using the matching Vault secret, verify schema version, decryption, source grants, tenant scope and write-attempt history. Reconcile writes after the snapshot against the current ledger and Outlook before enabling any restored worker. Never replay an uncertain provider write. Record the measured restore time and pilot acceptance. Restoring an older database can restore deleted records; apply subsequent deletions before returning it to service.

For application rollback, plan an update using the last verified artifact and a compatible schema. For a pause, disable the EventBridge rule and wait for any in-flight Lambda to finish. When closing staging, inspect deletion protection, retained snapshots/secrets, the Cognito pool, private release bucket and residual charges. Coordinate retention with the owner before deleting these resources.
