# Integrar en una app Django (ej. MaiReservas)

La app **no** consulta la CMF ni conoce su key. Le pide los valores al servicio con la librería cliente.

## 1. Instalar la librería

La librería no tiene dependencias. Se instala desde el release de GitHub, con versión y hash fijados (igual
que `ingreso-directorio`):

```
maipu-indicadores @ https://github.com/leomaipu/maipu-indicadores/archive/refs/tags/vX.Y.Z.tar.gz --hash=sha256:…
```

## 2. Configuración (variables de entorno)

| Variable | Ejemplo | Para qué |
|---|---|---|
| `INDICADORES_URL` | `http://maipu-indicadores:8000` | Dirección del servicio en la red Docker interna `maipu-indicadores`. |
| `INDICADORES_TOKEN` | *(secreto, en `app.env`)* | El token de la app, creado en el servicio con `crear_token <app>`. |

Solo el contenedor que calcula precios (web y, si corresponde, worker) se une a la red `maipu-indicadores`.

## 3. Uso

```python
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache

from maipu_indicadores.cliente import ClienteIndicadores, ErrorIndicadores
from maipu_indicadores.dominio import Monto, Redondeo

cliente = ClienteIndicadores(settings.INDICADORES_URL, settings.INDICADORES_TOKEN, cache=cache)

pesos, respuesta = cliente.a_pesos(Monto(Decimal("0.132"), "UTM"), fecha_de_la_atencion, Redondeo.ARRIBA)
# pesos = Decimal("9610"); respuesta.valor.fecha = 2026-12-01; respuesta.valor.provisorio = False
```

- **Caché:** con la caché de Django (Valkey), cada valor se pide al servicio como máximo una vez cada 10 minutos.
- **Si el servicio no responde:** se usa el último valor conocido para esa fecha (`respuesta.respaldo = True`,
  guardado hasta 45 días). Si tampoco hay, `ErrorIndicadores`: la app debe mostrar "valor no disponible", no
  un número inventado.
- **`respuesta.valor.provisorio`:** el valor que corresponde aún no se publica (por ejemplo, la UTM de un mes
  futuro). Conviene mostrarlo como "valor referencial".
- Para montos en pesos (`Monto(Decimal(9500), "CLP")`) no se consulta el servicio.

## 4. En páginas públicas

Mostrar la fuente con un enlace: *"Fuente: Comisión para el Mercado Financiero (cmfchile.cl)"*. Lo exigen
los términos de uso de la API.
