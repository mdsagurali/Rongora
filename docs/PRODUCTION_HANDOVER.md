# Production Developer Handover

## Required access
The project owner should securely provide access to GitHub, Render, Neon PostgreSQL,
Supabase Storage, SSLCommerz, Redis, email and AI providers as applicable.
Never commit or publicly share credentials or connection strings.

## Database and Admin
Confirm the production Neon project, branch and database. Take a backup and check
migrations. Verify an active Django superuser exists. If not, create one using a
secure Django management command against the confirmed production database.
A local superuser is not a production superuser.

## SSLCommerz Sandbox acceptance
- Confirm Sandbox mode and merchant configuration.
- Confirm HTTPS callback base URL.
- Prepare an authorized test customer, active product and in-stock variant.
- Complete sandbox checkout.
- Verify success, failure and cancellation callbacks.
- Verify IPN and duplicate callback handling.
- Verify payment, order, stock reservation and inventory state.
- Never perform real-money transactions during sandbox acceptance.

## Refund acceptance
Verify return request, approval, item receipt, refund initiation, gateway status,
order/payment status, wallet balance and ledger reconciliation.

## Storage
Verify bucket configuration, upload/download permissions, private object access,
signed URLs where applicable and file validation. Private identity documents must
not be publicly accessible.

## Scheduled workflows
- Vendor statements: `0 0 1 * *`
- Invitation emails: `*/15 * * * *`
- Referral rewards: `0 0 * * *`
- Expired stock reservations: `*/5 * * * *`

GitHub Actions cron uses UTC. Verify permissions, secrets, logs, idempotency and
processing with real eligible records. A dry-run is not proof of processing.

## Security and operations
Review DEBUG, allowed hosts, CSRF, HTTPS, cookies, JWT policy, permissions,
private storage, dependencies, backups, monitoring and recovery.

Production readiness requires successful deployed workflow verification, payment
and refund acceptance, backup restoration, background processing and security review.
