# Final Submission Checklist

## Source control
- [x] Django project and modular application structure exist.
- [x] GitHub repository is connected.
- [x] Main branch was reported synchronized with the latest commit.
- [ ] Review untracked audit backup files; preserve originals.
- [ ] Confirm no secrets or private data are tracked.

## Documentation
- [x] Project overview
- [x] Architecture guide
- [x] Local setup guide
- [x] Deployment guide
- [x] Production handover guide
- [x] Known issues and pending verification

## Application
- [x] Django system check previously passed.
- [x] API and documentation routes are configured.
- [ ] Verify critical deployed user journeys.
- [ ] Verify production Admin login.

## Commerce and finance
- [ ] Complete deployed SSLCommerz Sandbox E2E.
- [ ] Verify callbacks, IPN and order/stock consistency.
- [ ] Complete return/refund E2E.
- [ ] Verify wallet and ledger reconciliation.

## Infrastructure
- [ ] Verify database backup and restoration.
- [ ] Verify storage upload/download and private access.
- [ ] Verify Redis and background processing.
- [ ] Verify scheduled workflows with eligible records.
- [ ] Verify monitoring and incident recovery.

Documentation supports project handover but does not certify production readiness.
Pending items must be completed or formally accepted by the project owner.
