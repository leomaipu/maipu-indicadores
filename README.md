# maipu-indicadores

Valores oficiales de la **UTM**, la **UF** y el **dólar observado**, consultados una sola vez a la API de la
[Comisión para el Mercado Financiero (CMF)](https://api.cmfchile.cl) y entregados a todas las aplicaciones
municipales que los necesiten. "Desarrollar una vez y usar siempre", como `maipu-correo` y `maipu-avisos`.

Primer uso: el tarifario de la veterinaria en MaiReservas (la Ordenanza fija los valores en UTM).

> **Fuente de los datos:** Comisión para el Mercado Financiero, <https://www.cmfchile.cl>. Sus términos de
> uso piden mencionar la fuente con un enlace en toda página que muestre estos valores.

## Cómo funciona

```
                 Internet                          red Docker interna (sin puertos publicados)
api.cmfchile.cl ◄──────── worker + beat ──┐
  (con la key)          (4 veces al día)  │
                                          ▼
                                    PostgreSQL propio ◄── web (API de solo lectura) ◄── MaiReservas, jpltag…
                                                               ▲ token por app            (librería cliente)
                                                        admin (personal municipal)
```

- **Solo el servicio conoce la key de la CMF.** Las apps nunca la ven: usan un token propio.
- **Guarda la historia.** Un comprobante antiguo se recalcula con la UTM de su fecha y siempre da lo mismo.
- **Valida antes de guardar.** Rango razonable, variación máxima respecto del valor anterior y fecha no
  demasiado futura. Lo que no pasa no se guarda y avisa a GlitchTip. Un valor ya guardado nunca se pisa.
- **Respaldo manual.** Si la CMF no responde, una persona puede registrar el valor en el admin. Pasa por las
  mismas validaciones, exige una nota y queda con el nombre de quien lo registró.
- **Nunca inventa.** Si se pide la UTM de un mes que aún no se publica, entrega la última y la marca como
  `provisorio: true`.
- **Cuota.** Unas 370 consultas al mes con los 3 indicadores; la CMF permite 10.000 por key.

## Partes del repositorio

| Carpeta | Qué es |
|---|---|
| `src/maipu_indicadores/` | Librería en Python puro, **sin dependencias**: dominio (conversión con redondeo), adaptador de la CMF, caso de uso de sincronización y **librería cliente** para las apps. |
| `servicio/` | Servicio Django: base de datos, tareas programadas (Celery Beat), API interna y admin. |
| `tests/` | Pruebas (cobertura ≥ 90 %, exigida). Usan un servidor CMF falso: no consumen cuota. |
| `docs/` | [Operación](docs/operacion.md) e [integración en una app Django](docs/integrar-en-django.md). |

## API interna (solo lectura, token por app)

Todas con la cabecera `Authorization: Bearer <token>`. Valores como texto decimal (sin perder precisión).

| Petición | Respuesta |
|---|---|
| `GET /v1/indicadores/utm/?fecha=2026-12-21` | `{"indicador":"UTM","fecha":"2026-12-01","valor":"72802","fuente":"CMF","provisorio":false,"consultado_para":"2026-12-21"}` |
| `GET /v1/indicadores/uf/` (hoy) | `{"indicador":"UF","fecha":"2026-12-21","valor":"41598.15",…}` |
| `GET /v1/indicadores/usd/serie/?meses=12` | `{"indicador":"USD","valores":[…]}` (máx. 24 meses) |
| `GET /v1/convertir/?cantidad=0.132&unidad=UTM&redondeo=arriba` | `{"pesos":"9610",…,"valor_usado":{…}}` |
| `GET /salud/` (sin token) | `{"estado":"ok"}` |

`redondeo`: `arriba` (por defecto; el de la Ordenanza), `abajo`, `cercano` o `ninguno`.

## Desarrollo (todo con Docker)

```bash
scripts/pruebas.sh                 # Ruff + pruebas dentro de la imagen de producción + coverage.xml
cp .env.example .env               # completar (ver comentarios)
mkdir -p secretos/apps             # secretos/cmf.key = la key (nunca a git)
sudo chown -R 10001 secretos       # el contenedor corre como uid 10001: debe poder leer y crear archivos ahí
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
docker compose run --rm -v ./secretos/apps:/salida:Z web python manage.py crear_token reservas --carpeta /salida
docker compose exec worker python manage.py sincronizar_indicadores
```

Admin en <http://127.0.0.1:8010/admin/>. Commits con el formato `tipo: descripción` (`feat:`, `fix:`,
`docs:`…): release-please arma la versión y el CHANGELOG. Ramas: `Dev` (QA) → `main` (producción).

**Este repositorio es público:** ninguna key, token, contraseña ni dato de producción entra a git. Gitleaks
lo revisa en cada PR.

## Licencia

Apache-2.0. Ver [LICENSE](LICENSE).
