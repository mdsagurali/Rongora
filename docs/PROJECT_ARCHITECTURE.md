# RONGORA - Project Architecture

## 1. Overview

RONGORA is structured as a modular Django backend. Business domains are separated into Django applications under `apps/`.

The root Django configuration is located in `config/`.

## 2. Request Flow

Typical API request:

1. Client sends an HTTP request.
2. Django URL configuration routes the request.
3. Authentication and permission classes validate access.
4. Application views and serializers process the request.
5. Application services and Django models handle business logic.
6. PostgreSQL stores persistent application data.
7. The API returns a response.

## 3. Application Domains

- Accounts: users, authentication and addresses.
- Vendors: vendor profiles and showroom information.
- Catalog: product catalogue, categories and variants.
- Cart: cart management, coupons and wishlist.
- Orders: order lifecycle and return requests.
- Payments: checkout, payment callbacks, refunds and stock reservations.
- Wallet: wallet ledger and financial statements.
- Delivery: driver profiles and delivery assignments.
- Notifications: user notification records.
- Custom Design: custom requests and measurements.
- Events: events and invitations.
- Support: tickets, disputes and support conversations.
- Assistant: assistant sessions, messages and usage.
- Growth: referral profiles, rewards and vendor badges.
- Core: shared functionality.

## 4. Infrastructure

| Component | Purpose |
|---|---|
| Django | Application framework |
| Django REST Framework | REST API |
| PostgreSQL | Relational database |
| SimpleJWT | Token-based authentication |
| Channels / Daphne | ASGI and WebSocket support |
| Redis | Channel layer and task infrastructure |
| Celery | Background task processing |
| Supabase Storage | Object/file storage integration |
| SSLCommerz | Payment gateway integration |
| Render | Application hosting |
| GitHub Actions | Scheduled workflow automation |

Actual availability and runtime health of each external service must be verified independently.

## 5. URL Structure

- `/admin/`
- `/api/schema/`
- `/api/docs/`
- `/api/redoc/`
- `/api/accounts/`
- `/api/vendors/`
- `/api/catalog/`
- `/api/cart/`
- `/api/notifications/`
- `/api/orders/`
- `/api/payments/`
- `/api/wallet/`
- `/api/delivery/`
- `/api/custom-design/`
- `/api/events/`
- `/api/support/`
- `/api/assistant/`
- `/api/growth/`

Consult each application's `urls.py`, views and serializers for endpoint-level contracts.

## 6. Authentication and Roles

The project uses a custom account model and JWT authentication.

Known application roles include:

- customer
- vendor
- admin
- manager
- tech_support
- driver

The actual permission policy must be reviewed in the relevant application permission classes before changing role access.

## 7. Database

PostgreSQL is configured through environment variables. Django models and migrations define the schema.

Never apply migrations to production without:
- Confirming the target database.
- Reviewing pending migrations.
- Taking a backup.
- Planning rollback or recovery.

## 8. Payment Lifecycle

The payment application integrates SSLCommerz. Checkout, callbacks, IPN validation, refunds and stock reservations are implemented in the payment domain.

Sandbox end-to-end verification is a separate acceptance requirement. Unit tests alone do not prove a real gateway transaction.

## 9. Background Processing

Celery and Redis are part of the project stack. GitHub Actions also trigger scheduled management workflows. See `PRODUCTION_HANDOVER.md`.
