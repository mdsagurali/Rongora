# Local Development Setup

## Requirements
- Compatible Python version
- PostgreSQL
- Redis for Channels and background processing
- Git

## Installation
Clone the repository:
`git clone https://github.com/mdsagurali/Rongora.git`

Install dependencies:
`python3 -m venv venv`
`source venv/bin/activate`
`pip install -r requirements.txt`

Copy `.env.example` to `.env` and configure local values.
Never copy production secrets into shared files.

## Database
Create a dedicated local PostgreSQL database, configure its environment variables,
then run `python manage.py migrate`.

Create a local administrator with `python manage.py createsuperuser`.

## Run
`python manage.py runserver`

Admin: http://127.0.0.1:8000/admin/
Swagger: http://127.0.0.1:8000/api/docs/
Schema: http://127.0.0.1:8000/api/schema/
ReDoc: http://127.0.0.1:8000/api/redoc/

Local startup does not prove production readiness.
