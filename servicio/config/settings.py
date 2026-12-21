"""
Ajustes del servicio maipu-indicadores. Todo se configura por variables de entorno (ver
.env.example y docs/operacion.md). Un valor faltante en producción detiene el arranque: es mejor que
el despliegue falle a que el servicio corra con un ajuste inseguro.
"""

from decimal import Decimal
from pathlib import Path

import environ
from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env()

DEBUG = env.bool("DJANGO_DEBUG", default=False)
SECRET_KEY = env.str("DJANGO_SECRET_KEY", default="")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])
if not DEBUG and (not SECRET_KEY or not ALLOWED_HOSTS):
    raise ImproperlyConfigured("Faltan DJANGO_SECRET_KEY o DJANGO_ALLOWED_HOSTS (ver .env.example).")
# El healthcheck de Docker consulta http://127.0.0.1:8000/salud/ desde dentro del contenedor.
ALLOWED_HOSTS += [h for h in ("127.0.0.1", "localhost") if h not in ALLOWED_HOSTS]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "indicadores",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# PostgreSQL propio del servicio (contenedor aparte). Con PgBouncer en modo transacción, poner
# DB_PGBOUNCER=true: desactiva los cursores del lado del servidor, que ese modo no soporta.
# Sin DATABASE_URL en producción no se arranca: una base SQLite efímera respondería "ok" sin datos.
if not DEBUG and not env.str("DATABASE_URL", default=""):
    raise ImproperlyConfigured("Falta DATABASE_URL (ver .env.example).")
DATABASES = {"default": env.db("DATABASE_URL", default="sqlite:////tmp/desarrollo.sqlite3")}
if env.bool("DB_PGBOUNCER", default=False):
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=0)

VALKEY_URL = env.str("VALKEY_URL", default="")
# Sin Valkey en producción, beat y worker no se ven (cada uno tendría su cola en memoria) y nada se
# sincronizaría, sin ningún error. Por eso es obligatorio.
if not DEBUG and not VALKEY_URL:
    raise ImproperlyConfigured("Falta VALKEY_URL: lo usan la cola de Celery y el candado de sincronización.")
if VALKEY_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": VALKEY_URL,
            "KEY_PREFIX": env.str("CACHE_PREFIJO", default="indicadores"),
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es-cl"
TIME_ZONE = "America/Santiago"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = env.str("DJANGO_STATIC_ROOT", default=str(BASE_DIR / "staticfiles"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

# --- Seguridad HTTP ---------------------------------------------------------------------------
# La API solo se publica en la red Docker interna. El admin se publica detrás del HAProxy del
# servidor (que hace HTTPS y HSTS); por eso aquí no se redirige ni se agrega HSTS.
DETRAS_DE_PROXY = env.bool("DETRAS_DE_PROXY", default=True)
if DETRAS_DE_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 60 * 60 * 8
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SILENCED_SYSTEM_CHECKS = ["security.W004", "security.W008"] if DETRAS_DE_PROXY else []

# --- Fuente oficial: API de la CMF ------------------------------------------------------------
# La key SOLO la necesita el worker. Preferir el archivo de secreto (600) a la variable.
CMF_API_KEY_FILE = env.str("CMF_API_KEY_FILE", default="")
CMF_API_KEY = env.str("CMF_API_KEY", default="")
CMF_URL_BASE = env.str("CMF_URL_BASE", default="https://api.cmfchile.cl/api-sbifv3/recursos_api")

INDICADORES_ACTIVOS = [c.strip().upper() for c in env.list("INDICADORES_ACTIVOS", default=["UTM", "UF", "USD"])]
if not INDICADORES_ACTIVOS or not set(INDICADORES_ACTIVOS) <= {"UTM", "UF", "USD"}:
    raise ImproperlyConfigured("INDICADORES_ACTIVOS acepta solo UTM, UF y USD, separados por coma.")


def _reglas(codigo: str, minimo: str, maximo: str, variacion: str) -> dict[str, Decimal]:
    try:
        reglas = {
            "minimo": Decimal(env.str(f"INDICADORES_{codigo}_MINIMO", default=minimo)),
            "maximo": Decimal(env.str(f"INDICADORES_{codigo}_MAXIMO", default=maximo)),
            "variacion_maxima": Decimal(env.str(f"INDICADORES_{codigo}_VARIACION_MAXIMA", default=variacion)),
        }
    except ArithmeticError as exc:
        raise ImproperlyConfigured(f"Las reglas de {codigo} deben ser números (ver .env.example).") from exc
    if not 0 < reglas["minimo"] < reglas["maximo"] or not 0 < reglas["variacion_maxima"] < 1:
        raise ImproperlyConfigured(
            f"Las reglas de {codigo} no son coherentes (mínimo < máximo, variación entre 0 y 1)."
        )
    return reglas


# Límites de cordura: un valor fuera de ellos no se guarda y queda como error en GlitchTip.
# Variación: respecto del valor anterior guardado (UTM mes a mes; UF y dólar día a día).
INDICADORES_REGLAS = {
    "UTM": _reglas("UTM", "10000", "1000000", "0.10"),
    "UF": _reglas("UF", "10000", "200000", "0.02"),
    "USD": _reglas("USD", "100", "5000", "0.10"),
}

# Tokens de las apps: un archivo <app>.token por app en este directorio (600). El servicio guarda
# solo el hash. Mismo esquema que maipu-avisos (decisión 0009 de maireservas).
INDICADORES_TOKENS_DIR = env.str("INDICADORES_TOKENS_DIR", default="")
# Serie: máximo de meses que se puede pedir de una vez (la UF diaria de 24 meses son ~730 filas).
INDICADORES_SERIE_MESES_MAXIMOS = env.int("INDICADORES_SERIE_MESES_MAXIMOS", default=24)

# --- Celery: consulta programada a la CMF -----------------------------------------------------
CELERY_BROKER_URL = env.str("CELERY_BROKER_URL", default="") or VALKEY_URL or "memory://"
CELERY_TASK_IGNORE_RESULT = True
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_WORKER_CONCURRENCY = env.int("CELERY_WORKER_CONCURRENCY", default=1)
CELERY_WORKER_ENABLE_REMOTE_CONTROL = False
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {"global_keyprefix": env.str("CELERY_KEY_PREFIX", default="indicadores:")}
# Carpeta privada del usuario del contenedor (700), montada como tmpfs en el contenedor beat; no /tmp.
CELERY_BEAT_SCHEDULE_FILENAME = env.str(
    "CELERY_BEAT_SCHEDULE_FILENAME", default=str(BASE_DIR.parent / "beat" / "celerybeat-schedule")
)
# Por defecto 4 veces al día (≈ 370 consultas al mes con los 3 indicadores; la cuota es 10.000).
CELERY_BEAT_SCHEDULE = {
    "sincronizar-indicadores": {
        "task": "indicadores.tasks.sincronizar_todo",
        "schedule": crontab(
            minute=env.str("SINCRONIZAR_MINUTO", default="20"),
            hour=env.str("SINCRONIZAR_HORAS", default="8,11,14,18"),
        ),
    }
}

# --- Registro y errores -----------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simple": {"format": "{levelname} {asctime} {name} {message}", "style": "{"}},
    "handlers": {"consola": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["consola"], "level": env.str("DJANGO_LOG_LEVEL", default="INFO")},
}

# GlitchTip (compatible con el SDK de Sentry; nunca sentry.io). Sin SENTRY_DSN no se envía nada.
# Los registros de nivel ERROR (rechazos, conflictos, fallas de la CMF) llegan como eventos.
SENTRY_DSN = env.str("SENTRY_DSN", default="")
if SENTRY_DSN:
    import sentry_sdk

    from indicadores.privacidad import limpiar_evento

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=env.str("SENTRY_ENVIRONMENT", default="produccion"),
        send_default_pii=False,
        include_local_variables=False,
        before_send=limpiar_evento,
        traces_sample_rate=0.0,
    )
