# Known Issues and Pending Verification

## Pending
1. Production Django Admin access and superuser availability are not confirmed.
2. Complete deployed SSLCommerz Sandbox checkout, callback, IPN and database
   verification are not confirmed.
3. Complete return/refund E2E and financial reconciliation are not confirmed.
4. Scheduled workflows with real eligible production records require verification.
5. Production health and permissions for PostgreSQL, Redis, storage, email and AI
   integrations require provider/runtime verification.

## Previously reported checks
The project owner previously reported successful Django checks, payment and
callback tests, refund tests, management command tests, OpenAPI validation,
dependency checks, Git whitespace checks and Render documentation endpoint
responses. These are historical results, not a fresh test run.

Environment configuration alone does not prove an integration is operational.
Update this file when an item is verified or a new issue is discovered.
