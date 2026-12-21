# syntax=docker/dockerfile:1
#
# Imagen del servicio maipu-indicadores (web con Gunicorn, worker y beat usan la misma imagen).
# Misma base, mismo usuario sin privilegios (10001) y sistema de archivos de solo lectura que el
# resto de las apps del servidor. Construir:  docker build -t maipu/indicadores:<commit> .
# Etapa "pruebas": la misma base + herramientas de prueba (docker build --target pruebas ...).
FROM python:3.13-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
# Versiones y hashes fijados: si un paquete de PyPI cambia, la construcción falla.
COPY requirements.txt .
RUN pip install --root-user-action=ignore --require-hashes -r requirements.txt

# La librería (src/) se usa directo, sin instalarla: es Python puro y sin dependencias.
COPY src/ src/
COPY servicio/ servicio/
ENV PYTHONPATH=/app/src

# Estáticos del admin dentro de la imagen (no se conecta a nada: claves solo para este paso).
ENV DJANGO_STATIC_ROOT=/app/staticfiles
RUN cd servicio && DJANGO_SECRET_KEY=solo-para-construir DJANGO_ALLOWED_HOSTS=localhost \
    DATABASE_URL=postgres://construccion@localhost/construccion VALKEY_URL=redis://localhost:6379/0 \
    python manage.py collectstatic --noinput -v0

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && install -d -o 10001 -g 10001 -m 700 /app/beat
# /app/beat: punto de montaje (tmpfs) para el archivo de horario de beat; la imagen no guarda nada ahí.
USER 10001:10001
WORKDIR /app/servicio
ENV DJANGO_SETTINGS_MODULE=config.settings
EXPOSE 8000

# Solo tiene sentido en el contenedor web: worker y beat lo desactivan (healthcheck: disable).
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/salud/', timeout=4).status == 200 else 1)"

# Las migraciones NO corren aquí: las ejecuta el script de despliegue una vez por versión.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "30", "--access-logfile", "-", "config.wsgi:application"]

# --- Pruebas: la imagen real + herramientas de prueba (mismas versiones, con hash). Las pruebas
# corren DENTRO de la imagen de producción, como pide la regla del servidor.
FROM base AS pruebas
USER root
COPY requirements-dev.txt /tmp/
RUN pip install --root-user-action=ignore --require-hashes -r /tmp/requirements-dev.txt
COPY tests/ /app/tests/
COPY pyproject.toml /app/
WORKDIR /app
USER 10001:10001
CMD ["pytest", "--cov", "--cov-report=term-missing", "--cov-report=xml:/tmp/salida/coverage.xml"]

# --- Producción (etapa final, la que se construye por defecto): igual a "base", sin pip ni los
# instaladores de la imagen de Python. En ejecución no se instala nada, y sus copias internas
# (urllib3, msgpack, setuptools) eran las únicas vulnerabilidades que encontraba Trivy.
FROM base AS produccion
USER root
RUN pip uninstall -y --root-user-action=ignore pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip /usr/local/bin/pip* /usr/local/bin/idle* /usr/local/bin/pydoc*
USER 10001:10001
