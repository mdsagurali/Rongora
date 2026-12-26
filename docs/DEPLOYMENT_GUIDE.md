# Deployment Guide

## Render
The repository includes `render.yaml` for the `rongora-api` service.
- Runtime: Python
- Region: Singapore
- Branch: main
- Build: `./build.sh`
- Start: Daphne serving `config.asgi:application`

## Deployment procedure
1. Review source changes and Git diff.
2. Ensure secrets, private files, local databases and backups are not staged.
3. Run only relevant targeted checks.
4. Commit and push approved changes.
5. Wait for Render deployment to become Live.
6. Inspect deployment logs.
7. Verify API documentation routes and database connectivity.
8. Verify external integrations independently.

## Environment
Use `render.yaml`, `.env.example` and `config/settings.py` as the authoritative
environment variable references. Configure secrets only in protected provider
settings.

## Database safety
Confirm the Neon project, branch and database before any production operation.
Take a restorable backup, review migrations and plan recovery. A code rollback
does not automatically reverse database migrations.
