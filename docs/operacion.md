# Operación del servicio

## Contenedores

Una sola imagen (`maipu/indicadores:<commit>`) con tres usos:

| Contenedor | Comando | Redes | Necesita |
|---|---|---|---|
| web | (por defecto) Gunicorn | `maipu-indicadores` (interna, apps) y la de su base de datos | tokens de las apps |
| worker | `celery -A config worker --without-mingle --without-gossip` | base de datos y **salida a Internet** (`maipu-indicadores-salida`) | key de la CMF |
| beat | `celery -A config beat` | Valkey | tmpfs en `/app/beat` (uid 10001, modo 700) |

- Todos con `read_only: true`, `tmpfs: /tmp`, usuario 10001 y sin puertos publicados. El admin se publica
  solo si se quiere, detrás del HAProxy (HTTPS).
- PostgreSQL 17 propio (contenedor aparte, como el resto de las apps). Con PgBouncer en modo transacción:
  `DB_PGBOUNCER=true`.
- **Beat en un solo nodo.** En producción (webserver1 y webserver2) beat corre solo en uno. Igual hay un
  candado en Valkey que evita dos sincronizaciones a la vez.
- Las migraciones las corre el script de despliegue una vez por versión
  (`python manage.py migrate`), antes de levantar los contenedores.

## Secretos (archivos con permiso 600, fuera de git)

| Archivo | Lo lee | Contenido |
|---|---|---|
| `secretos/cmf.key` → `CMF_API_KEY_FILE` | worker | Key de api.cmfchile.cl (hoy, la key personal de Leonardo). |
| `secretos/apps/<app>.token` → `INDICADORES_TOKENS_DIR` | web | Un token por app. El servicio guarda solo su hash SHA-256. |

- **Crear el token de una app:** `python manage.py crear_token reservas`. Luego copiar el archivo al `app.env`
  de la app como `INDICADORES_TOKEN` y reiniciar el contenedor web del servicio.
- **Rotar:** borrar el archivo, crear uno nuevo, actualizar la app y reiniciar los dos.
- **Cambiar la key de la CMF:** reemplazar `cmf.key` y reiniciar el worker.

## Tareas del día a día

- **Ver qué pasó:** admin → *Sincronizaciones*: cada consulta, cuántos valores nuevos trajo y por qué se
  rechazó algo. Los rechazos, los conflictos y las fallas llegan también a GlitchTip.
- **Consultar ahora (sin esperar el horario):** `docker exec <worker> python manage.py sincronizar_indicadores`.
- **La CMF no responde y hace falta la UTM del mes:** admin → *Valores de indicadores* → *Agregar*. Se indica el
  indicador, la fecha (para la UTM, el día 1), el valor y de dónde salió (por ejemplo, la publicación del SII).
  Pasa por las mismas validaciones. Cuando la CMF responda y entregue el mismo número, no cambia nada. Si
  entrega otro número, queda un conflicto en la bitácora y en GlitchTip, y nada se pisa.
- **Un valor manual quedó mal:** borrarlo (solo los manuales se pueden borrar) y registrar el correcto. El
  historial del admin conserva quién hizo qué.

## Respuestas de la CMF que se informan

| La CMF responde | Qué significa | Qué hacer |
|---|---|---|
| HTTP 420 | Se superó la cuota mensual de la key | Revisar que solo un nodo corra beat; bajar `SINCRONIZAR_HORAS`. |
| HTTP 421 / 422 | Key inválida o ausente | Revisar `secretos/cmf.key`. |
| HTTP 404 | No hay datos de ese período | Normal (por ejemplo, el año siguiente todavía no publicado). |
| Lenta o muy grande | Se corta a los 5 s o a los 512 KB | Se reintenta en la próxima hora programada. |

## Verificaciones (todas con Docker)

```bash
scripts/pruebas.sh                                    # humo de la imagen, check --deploy, Ruff y pytest
docker run --rm -v "$PWD:/repo:ro,Z" zricethezav/gitleaks:v8.30.0 git /repo --redact
docker run --rm -v "$PWD:/src:ro,Z" semgrep/semgrep:1.140.0 semgrep scan --config p/python --config p/django --error --metrics=off /src
# Trivy sobre la imagen de producción (ver .github/workflows/ci.yml)
```
