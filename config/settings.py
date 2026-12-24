import sys
from ssl import CERT_REQUIRED
from pathlib import Path
import environ
from celery.schedules import crontab


# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

TESTING = "test" in sys.argv

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

# Supabase S3 Storage
SUPABASE_URL = env("SUPABASE_URL", default="")
SUPABASE_S3_ENDPOINT_URL = env(
    "SUPABASE_S3_ENDPOINT_URL",
    default="",
)
SUPABASE_S3_REGION = env(
    "SUPABASE_S3_REGION",
    default="",
)
SUPABASE_S3_ACCESS_KEY_ID = env(
    "SUPABASE_S3_ACCESS_KEY_ID",
    default="",
)
SUPABASE_S3_SECRET_ACCESS_KEY = env(
    "SUPABASE_S3_SECRET_ACCESS_KEY",
    default="",
)
SUPABASE_PUBLIC_BUCKET = env(
    "SUPABASE_PUBLIC_BUCKET",
    default="",
)
SUPABASE_PRIVATE_BUCKET = env(
    "SUPABASE_PRIVATE_BUCKET",
    default="",
)




# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = env("SECRET_KEY")

# SECURITY WARNING: don't run with debug turned on in production!

DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# Security settings: safe defaults for production, relaxed for local development.
SECURE_SSL_REDIRECT = env.bool(
    "SECURE_SSL_REDIRECT",
    default=not DEBUG,
)
SESSION_COOKIE_SECURE = env.bool(
    "SESSION_COOKIE_SECURE",
    default=not DEBUG,
)
CSRF_COOKIE_SECURE = env.bool(
    "CSRF_COOKIE_SECURE",
    default=not DEBUG,
)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS",
    default=False,
)
SECURE_HSTS_PRELOAD = env.bool(
    "SECURE_HSTS_PRELOAD",
    default=False,
)
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

if env.bool("USE_X_FORWARDED_PROTO", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# SSLCommerz Configuration

SSLCOMMERZ_STORE_ID = env("SSLCOMMERZ_STORE_ID")
SSLCOMMERZ_STORE_PASSWORD = env("SSLCOMMERZ_STORE_PASSWORD")

SSLCOMMERZ_IS_SANDBOX = env.bool(
    "SSLCOMMERZ_IS_SANDBOX",
    default=True,
)

SSLCOMMERZ_TIMEOUT = 30

if DEBUG:
    ALLOWED_HOSTS.extend(["testserver", "127.0.0.1", "localhost"])

SSLCOMMERZ_CALLBACK_BASE_URL = env(
    "SSLCOMMERZ_CALLBACK_BASE_URL",
    default="",
)

# Application definition

INSTALLED_APPS = [
    'daphne',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    # Third-party apps
    "rest_framework",
    "drf_spectacular",
    "channels",


    # local apps
    "apps.accounts",
    "apps.core",
    "apps.vendors",
    "apps.catalog",
    "apps.cart",
    "apps.notifications",
    "apps.orders",
    "apps.payments",
    "apps.wallet",
    "apps.delivery.apps.DeliveryConfig",
    "apps.custom_design.apps.CustomDesignConfig",
    "apps.events.apps.EventsConfig",
    "apps.support.apps.SupportConfig",
    "apps.assistant.apps.AssistantConfig",
    "apps.growth.apps.GrowthConfig"

]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    "whitenoise.middleware.WhiteNoiseMiddleware",
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases

DB_SSLMODE = env(
    "DB_SSLMODE",
    default="" if DEBUG else "require",
)

DATABASES = {
    "default": {
        "TEST": {
            "TEMPLATE": "template0",
        },
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME"),
        "USER": env("DB_USER"),
        "PASSWORD": env("DB_PASSWORD"),
        "HOST": env("DB_HOST"),
        "PORT": env("DB_PORT"),
        "CONN_MAX_AGE": env.int("DB_CONN_MAX_AGE", default=60),
        **(
            {"OPTIONS": {"sslmode": DB_SSLMODE}}
            if DB_SSLMODE
            else {}
        ),
    }
}


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}



# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration

EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    default=(
        "django.core.mail.backends.console.EmailBackend"
        if DEBUG
        else "django.core.mail.backends.smtp.EmailBackend"
    ),
)

EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = env.bool("EMAIL_USE_SSL", default=False)
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=20)

DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL",
    default="no-reply@rongora.local",
)

RONGORA_API_BASE_URL = env(
    "RONGORA_API_BASE_URL",
    default="http://localhost:8000",
).rstrip("/")



AUTH_USER_MODEL = "accounts.User"



ASGI_APPLICATION = "config.asgi.application"


# Celery configuration
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def configure_redis_tls(url):
    if not url.startswith("rediss://"):
        return url

    parsed = urlsplit(url)
    query = dict(parse_qsl(parsed.query))
    query["ssl_cert_reqs"] = "required"

    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urlencode(query),
            parsed.fragment,
        )
    )


GITHUB_ACTIONS_TOKEN = env(
    "GITHUB_ACTIONS_TOKEN",
    default="",
)
GITHUB_REPOSITORY = env(
    "GITHUB_REPOSITORY",
    default="mdsagurali/Rongora",
)
GITHUB_ACTIONS_REF = env(
    "GITHUB_ACTIONS_REF",
    default="main",
)
GITHUB_REFERRAL_REWARDS_WORKFLOW = env(
    "GITHUB_REFERRAL_REWARDS_WORKFLOW",
    default="process-referral-rewards.yml",
)

CELERY_BROKER_URL = configure_redis_tls(
    env(
        "CELERY_BROKER_URL",
        default=env("REDIS_URL", default="redis://127.0.0.1:6379/0"),
    )
)

CELERY_RESULT_BACKEND = configure_redis_tls(
    env(
        "CELERY_RESULT_BACKEND",
        default=env("REDIS_URL", default="redis://127.0.0.1:6379/0"),
    )
)

CELERY_BROKER_USE_SSL = {
    "ssl_cert_reqs": CERT_REQUIRED,
}

CELERY_REDIS_BACKEND_USE_SSL = {
    "ssl_cert_reqs": CERT_REQUIRED,
}

CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = True
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 300
CELERY_TASK_SOFT_TIME_LIMIT = 240


CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [
                configure_redis_tls(
                    env("REDIS_URL", default="redis://127.0.0.1:6379/0")
                )
            ],
        },
    },
}

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}



from datetime import timedelta

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "AUTH_HEADER_TYPES": ("Bearer",),
    "UPDATE_LAST_LOGIN": True,
}


SPECTACULAR_SETTINGS = {
    "TITLE": "RONGORA API",
    "DESCRIPTION": "REST API documentation for RONGORA.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "DriverApplicationStatus": [
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ],
        "DriverKYCStatus": [
            ("pending", "Pending"),
            ("verified", "Verified"),
            ("rejected", "Rejected"),
        ],
        "DeliveryAssignmentStatus": [
            ("pending", "Finding Driver"),
            ("accepted", "Accepted"),
            ("picked_up", "Picked Up"),
            ("on_the_way", "On The Way"),
            ("delivered", "Delivered"),
            ("cancelled", "Cancelled"),
        ],
        "DriverOfferStatus": [
            ("pending", "Pending"),
            ("accepted", "Accepted"),
            ("rejected", "Rejected"),
            ("expired", "Expired"),
            ("cancelled", "Cancelled"),
        ],
        "PaymentStatus": [
            ("pending", "Pending"),
            ("success", "Success"),
            ("failed", "Failed"),
            ("cancelled", "Cancelled"),
            ("review_required", "Review Required"),
        ],
        "RefundStatus": [
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
            ("processing", "Processing"),
            ("completed", "Completed"),
            ("failed", "Failed"),
        ],
        "StockReservationStatus": [
            ("active", "Active"),
            ("released", "Released"),
            ("consumed", "Consumed"),
        ],
        "WithdrawalStatus": [
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
            ("paid", "Paid"),
        ],
        "TicketStatus": [
            ("open", "Open"),
            ("in_progress", "In Progress"),
            ("waiting_customer", "Waiting Customer"),
            ("resolved", "Resolved"),
            ("closed", "Closed"),
        ],
        "DisputeStatus": [
            ("open", "Open"),
            ("under_review", "Under Review"),
            ("waiting_customer", "Waiting Customer"),
            ("resolved", "Resolved"),
            ("rejected", "Rejected"),
        ],
        "OrderStatus": [
            ("pending", "Pending"),
            ("confirmed", "Confirmed"),
            ("processing", "Processing"),
            ("shipped", "Shipped"),
            ("delivered", "Delivered"),
            ("cancelled", "Cancelled"),
        ],
        "CustomDesignProductionStatus": [
            ("in_progress", "In Progress"),
            ("ready_for_delivery", "Ready for Delivery"),
            ("ready_for_pickup", "Ready for Pickup"),
        ],
        "CustomRequestStatus": [
            ("submitted", "Submitted"),
            ("quoted", "Quoted"),
            ("quote_accepted", "Quote Accepted"),
            ("payment_pending", "Payment Pending"),
            ("paid", "Paid"),
            ("in_progress", "In Progress"),
            ("ready_for_delivery", "Ready for Delivery"),
            ("ready_for_pickup", "Ready for Pickup"),
            ("completed", "Completed"),
            ("rejected", "Rejected"),
            ("cancelled", "Cancelled"),
        ],
    },
}


# Monthly vendor statements.
# Celery timezone is UTC. 00:00 UTC on day 1 = 06:00 Bangladesh time.

CELERY_BEAT_SCHEDULE = {
    "generate-monthly-vendor-statements": {
        "task": "apps.wallet.tasks.generate_monthly_vendor_statements_task",
        "schedule": crontab(
            day_of_month=1,
            hour=0,
            minute=0,
        ),
    },
    # Release expired checkout inventory every five minutes.
    "release-expired-stock-reservations": {
        "task": "apps.payments.tasks.release_expired_stock_reservations_task",
        "schedule": crontab(minute="*/5"),
    },
}
