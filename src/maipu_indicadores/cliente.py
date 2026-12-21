"""
Librería cliente: lo que usa una aplicación (MaiReservas, jpltag…) para pedir indicadores al
servicio maipu-indicadores. No conoce la CMF ni su key: solo la URL interna del servicio y un token.

Uso típico en Django (la caché de Django cumple el protocolo Cache):

    from django.core.cache import cache
    from maipu_indicadores.cliente import ClienteIndicadores
    from maipu_indicadores.dominio import Indicador, Monto, Redondeo

    cliente = ClienteIndicadores(settings.INDICADORES_URL, settings.INDICADORES_TOKEN, cache=cache)
    pesos = cliente.a_pesos(Monto(Decimal("0.132"), "UTM"), fecha, Redondeo.ARRIBA)

Si el servicio no responde, se entrega el último valor conocido para esa consulta (guardado en la
caché) con `respaldo=True`; si tampoco hay, se lanza ErrorIndicadores. Nunca se inventa un valor.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Protocol

from .dominio import Indicador, Monto, Redondeo, ValorIndicador, a_pesos, fecha_objetivo
from .http_seguro import ErrorHTTP, Limites, obtener_json

NOMBRE = "maipu-indicadores"
PREFIJO_CACHE = "maipu-indicadores:v1"


class Cache(Protocol):
    def get(self, key: str, default: object = None) -> object: ...
    def set(self, key: str, value: object, timeout: int | None = None) -> object: ...


class ErrorIndicadores(Exception):
    """No hay un valor confiable para la consulta (ni del servicio ni de respaldo)."""


class SinValor(ErrorIndicadores):
    """El servicio respondió que no tiene ningún valor para esa fecha (no es una falla de red)."""


@dataclass(frozen=True)
class Respuesta:
    valor: ValorIndicador
    # True si el servicio no respondió y este es el último valor conocido guardado en la caché.
    respaldo: bool = False


class ClienteIndicadores:
    def __init__(
        self,
        url_base: str,
        token: str,
        *,
        cache: Cache | None = None,
        segundos_cache: int = 600,
        segundos_respaldo: int = 60 * 60 * 24 * 45,
        limites: Limites | None = None,
    ) -> None:
        if not url_base.startswith(("http://", "https://")):
            raise ValueError("url_base debe ser una URL HTTP(S) del servicio")
        if not token:
            raise ValueError("falta el token del servicio maipu-indicadores")
        self._url_base = url_base.rstrip("/")
        self._token = token
        self._cache = cache
        self._segundos_cache = segundos_cache
        self._segundos_respaldo = segundos_respaldo
        self._limites = limites or Limites(segundos_por_operacion=2.0, segundos_totales=3.0, bytes_maximos=64 * 1024)

    def __repr__(self) -> str:
        return f"ClienteIndicadores({self._url_base!r})"

    def en_fecha(self, indicador: Indicador, fecha: date) -> Respuesta:
        """El valor que rige en `fecha` (si es futuro y aún no se publica, el último, marcado provisorio)."""
        # Para la UTM, todo el mes comparte la entrada (y el respaldo sirve para cualquier día del mes).
        clave = f"{PREFIJO_CACHE}:{indicador}:{fecha_objetivo(indicador, fecha).isoformat()}"
        reciente = self._leer_cache(clave)
        if reciente is not None:
            return Respuesta(reciente)
        try:
            valor = self._consultar(indicador, fecha)
        except SinValor:
            raise
        except ErrorIndicadores:
            respaldo = self._leer_cache(f"{clave}:respaldo")
            if respaldo is None:
                raise
            return Respuesta(respaldo, respaldo=True)
        self._guardar_cache(clave, valor, self._segundos_cache)
        self._guardar_cache(f"{clave}:respaldo", valor, self._segundos_respaldo)
        return Respuesta(valor)

    def a_pesos(self, monto: Monto, fecha: date, redondeo: Redondeo) -> tuple[Decimal, Respuesta | None]:
        """(pesos, respuesta usada). Un monto en CLP no consulta el servicio (respuesta None)."""
        if monto.indicador is None:
            return a_pesos(monto, None, redondeo), None
        respuesta = self.en_fecha(monto.indicador, fecha)
        return a_pesos(monto, respuesta.valor, redondeo), respuesta

    def _consultar(self, indicador: Indicador, fecha: date) -> ValorIndicador:
        consulta = urllib.parse.urlencode({"fecha": fecha.isoformat()})
        url = f"{self._url_base}/v1/indicadores/{indicador.value.lower()}/?{consulta}"
        try:
            datos = obtener_json(url, NOMBRE, self._limites, {"Authorization": f"Bearer {self._token}"})
        except ErrorHTTP as exc:
            # 404 con JSON = el servicio no tiene el dato. Un 404 en HTML (URL mal configurada) es una falla
            # y deja usar el respaldo.
            if exc.codigo == 404 and exc.es_json:
                raise SinValor(f"{NOMBRE} no tiene valores de {indicador} para esa fecha.") from None
            raise ErrorIndicadores(str(exc)) from None
        return _valor_desde_json(datos, indicador)

    def _leer_cache(self, clave: str) -> ValorIndicador | None:
        if self._cache is None:
            return None
        guardado = self._cache.get(clave)
        return guardado if isinstance(guardado, ValorIndicador) else None

    def _guardar_cache(self, clave: str, valor: ValorIndicador, segundos: int) -> None:
        if self._cache is not None:
            self._cache.set(clave, valor, segundos)


def _valor_desde_json(datos: object, esperado: Indicador) -> ValorIndicador:
    try:
        if not isinstance(datos, dict):
            raise TypeError
        valor = ValorIndicador(
            Indicador(datos["indicador"]),
            date.fromisoformat(datos["fecha"]),
            Decimal(str(datos["valor"])),
            str(datos["fuente"]),
            datos["provisorio"],
        )
        if not isinstance(valor.provisorio, bool):
            raise TypeError
        if valor.indicador is not esperado or not valor.valor.is_finite() or valor.valor <= 0:
            raise ValueError
        return valor
    except (KeyError, TypeError, ValueError, InvalidOperation):
        pass
    raise ErrorIndicadores(f"{NOMBRE} respondió con un formato inesperado.")
