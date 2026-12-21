#!/usr/bin/env bash
# Verifica todo con Docker, sin instalar nada en el equipo:
#   1. humo sobre la imagen de PRODUCCIÓN pura (dependencias de runtime y check --deploy);
#   2. el healthcheck del contenedor web con DJANGO_ALLOWED_HOSTS como en el servidor;
#   3. Ruff, migraciones pendientes y pytest DENTRO de la imagen (etapa "pruebas"), contra PostgreSQL 17 y
#      Valkey reales, en una red Docker sin salida a Internet.
# Deja coverage.xml en la raíz del repositorio para SonarQube. Uso: scripts/pruebas.sh [argumentos de pytest]
set -euo pipefail
cd "$(dirname "$0")/.."

id="indicadores-pruebas-$$"
clave="$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
limpiar() {
  docker rm -f "$id-pg" "$id-valkey" "$id-web" >/dev/null 2>&1 || true
  docker network rm "$id" >/dev/null 2>&1 || true
}
trap limpiar EXIT

docker build -q --target produccion -t maipu/indicadores:local . >/dev/null
docker build -q --target pruebas -t maipu/indicadores:pruebas . >/dev/null
docker network create --internal "$id" >/dev/null
docker run -d --name "$id-pg" --network "$id" -e POSTGRES_PASSWORD="$clave" -e POSTGRES_DB=indicadores \
  postgres:17-alpine >/dev/null
docker run -d --name "$id-valkey" --network "$id" valkey/valkey:8.1.10-alpine >/dev/null
for _ in $(seq 1 30); do docker exec "$id-pg" pg_isready -q -U postgres && break; sleep 1; done

entorno=(
  -e DJANGO_SECRET_KEY="pruebas-$clave-$clave"
  -e DATABASE_URL="postgres://postgres:$clave@$id-pg:5432/indicadores"
  -e VALKEY_URL="redis://$id-valkey:6379/0"
)

echo "== 1. Humo de la imagen de producción"
docker run --rm --read-only --network "$id" "${entorno[@]}" -e DJANGO_ALLOWED_HOSTS=x maipu/indicadores:local \
  python -c "import kombu.transport.redis, redis, psycopg, gunicorn, whitenoise, sentry_sdk, django; django.setup()" \
  || { echo "Falta una dependencia de producción en requirements.txt"; exit 1; }
docker run --rm --read-only --network "$id" "${entorno[@]}" -e DJANGO_ALLOWED_HOSTS=x maipu/indicadores:local \
  python manage.py check --deploy --fail-level WARNING

echo "== 2. Healthcheck con hosts de producción"
docker run -d --name "$id-web" --read-only --tmpfs /tmp --network "$id" "${entorno[@]}" \
  -e DJANGO_ALLOWED_HOSTS=maipu-indicadores,indicadores.maiproject.cl maipu/indicadores:local >/dev/null
docker exec "$id-web" sh -c 'for i in $(seq 1 30); do python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen(\"http://127.0.0.1:8000/salud/\", timeout=4).status == 200 else 1)" 2>/dev/null && exit 0; sleep 1; done; exit 1' \
  || { echo "El healthcheck no responde 200"; docker logs "$id-web" | tail -20; exit 1; }
docker rm -f "$id-web" >/dev/null

echo "== 3. Ruff, migraciones y pytest"
rm -rf .salida-pruebas && mkdir -p .salida-pruebas
docker run --rm --network "$id" --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" \
  -v "$PWD/.salida-pruebas:/tmp/salida:Z" "${entorno[@]}" \
  -e RUFF_CACHE_DIR=/tmp/ruff -e COVERAGE_FILE=/tmp/.coverage -e DJANGO_ALLOWED_HOSTS=testserver \
  maipu/indicadores:pruebas sh -c '
    ruff check . && ruff format --check . &&
    (cd servicio && python manage.py makemigrations --check --dry-run) &&
    pytest --cov --cov-report=term-missing --cov-report=xml:/tmp/salida/coverage.xml "$@"' -- "$@"
# Rutas relativas al repo, como las espera SonarQube.
sed -e 's#<source>/app/src</source>#<source>src</source>#' -e 's#<source>/app/servicio</source>#<source>servicio</source>#' \
  .salida-pruebas/coverage.xml > coverage.xml
echo "coverage.xml listo."
