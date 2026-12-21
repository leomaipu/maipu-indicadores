#!/usr/bin/env bash
# Corre Ruff y las pruebas DENTRO de la imagen de producción (etapa "pruebas"), contra un
# PostgreSQL 17 desechable. Todo en Docker; nada se instala en el equipo. Deja coverage.xml en la
# raíz del repositorio para SonarQube. Uso: scripts/pruebas.sh [argumentos de pytest]
set -euo pipefail
cd "$(dirname "$0")/.."

id="indicadores-pruebas-$$"
clave="$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
limpiar() { docker rm -f "$id-pg" >/dev/null 2>&1 || true; docker network rm "$id" >/dev/null 2>&1 || true; }
trap limpiar EXIT

docker build -q --target produccion -t maipu/indicadores:local . >/dev/null
# Humo sobre la imagen de PRODUCCIÓN pura (sin herramientas de prueba, que traen paquetes de más):
# así se detecta una dependencia de runtime que falte en requirements.txt.
docker run --rm --read-only -e DJANGO_SECRET_KEY=humo-$clave-$clave -e DJANGO_ALLOWED_HOSTS=x maipu/indicadores:local \
  python -c "import kombu.transport.redis, redis, psycopg, gunicorn, whitenoise, sentry_sdk, django; django.setup()" \
  || { echo "Falta una dependencia de producción en requirements.txt"; exit 1; }
docker run --rm --read-only -e DJANGO_SECRET_KEY=humo-$clave-$clave -e DJANGO_ALLOWED_HOSTS=x maipu/indicadores:local \
  python manage.py check --deploy --fail-level WARNING
docker build -q --target pruebas -t maipu/indicadores:pruebas . >/dev/null
docker network create "$id" >/dev/null
docker run -d --name "$id-pg" --network "$id" -e POSTGRES_PASSWORD="$clave" -e POSTGRES_DB=indicadores \
  postgres:17-alpine >/dev/null
for _ in $(seq 1 30); do docker exec "$id-pg" pg_isready -q -U postgres && break; sleep 1; done

mkdir -p .salida-pruebas && chmod 777 .salida-pruebas
docker run --rm --network "$id" --read-only --tmpfs /tmp \
  -v "$PWD/.salida-pruebas:/tmp/salida:Z" \
  -e RUFF_CACHE_DIR=/tmp/ruff -e COVERAGE_FILE=/tmp/.coverage -e DJANGO_SECRET_KEY="pruebas-$clave" -e DJANGO_ALLOWED_HOSTS=testserver \
  -e DATABASE_URL="postgres://postgres:$clave@$id-pg:5432/indicadores" \
  maipu/indicadores:pruebas sh -c 'ruff check . && ruff format --check . && pytest --cov --cov-report=term-missing --cov-report=xml:/tmp/salida/coverage.xml "$@"' -- "$@"
# Rutas relativas al repo, como las espera SonarQube.
sed -e 's#<source>/app/src</source>#<source>src</source>#' -e 's#<source>/app/servicio</source>#<source>servicio</source>#' \
  .salida-pruebas/coverage.xml > coverage.xml
echo "coverage.xml listo."
