# RONGORA

RONGORA is a Django REST Framework backend for a multi-role commerce platform.

## Technology Stack

- Python
- Django 6.1.4
- Django REST Framework
- PostgreSQL
- JWT authentication (SimpleJWT)
- Django Channels and Daphne
- Redis and Celery
- drf-spectacular (OpenAPI, Swagger UI, ReDoc)
- Supabase-compatible S3 storage
- SSLCommerz payment integration

## Main Applications

| Application | Responsibility |
|---|---|
| accounts | User accounts, authentication and addresses |
| vendors | Vendor profiles and showrooms |
| catalog | Categories, products, variants and images |
| cart | Shopping carts, cart items, coupons and wishlist |
| orders | Orders, order items and returns |
| payments | Checkout, payments, refunds and stock reservations |
| wallet | Wallet ledger, statements and withdrawals |
| delivery | Delivery assignments and driver operations |
| notifications | User notifications |
| custom_design | Custom product requests and measurements |
| events | Events and invitations |
| support | Support tickets, disputes and chat |
| assistant | Assistant conversations and usage |
| growth | Referrals, rewards and vendor badges |
| core | Shared project functionality and settings |

## API Documentation

When the application is running:

- OpenAPI schema: `/api/schema/`
- Swagger UI: `/api/docs/`
- ReDoc: `/api/redoc/`
- Django Admin: `/admin/`

API base URL in the deployed environment:
`https://rongora-api.onrender.com`

## Local Setup

See [Local Setup](docs/LOCAL_SETUP.md).

## Architecture

See [Project Architecture](docs/PROJECT_ARCHITECTURE.md).

## Deployment

See [Deployment Guide](docs/DEPLOYMENT_GUIDE.md).

## Production Handover

See [Production Handover](docs/PRODUCTION_HANDOVER.md).

## Known Issues and Pending Verification

See [Known Issues](docs/KNOWN_ISSUES.md).

## Final Submission Checklist

See [Final Submission Checklist](docs/FINAL_SUBMISSION_CHECKLIST.md).

## Important Security Notes

- Never commit `.env`, database credentials, API keys or payment credentials.
- Do not use production credentials in public documentation.
- Use SSLCommerz Sandbox for payment testing.
- Create the first Django superuser through a secure management command.
- Back up the production database before migrations or destructive operations.
