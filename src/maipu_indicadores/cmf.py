"""
Adaptador de la API oficial de la CMF (https://api.cmfchile.cl), generalizado desde jpltag
(motor/utm.py) a UTM, UF y dólar observado.

La API recibe la key en la URL: este módulo nunca la registra ni la incluye en un error, en `repr`
ni en `str`. Cuota de la CMF: 10.000 consultas al mes por key; las consultas son por año o por mes,
no por día, para gastar lo mínimo.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from datetime import date

from .dominio import DECIMALES, Indicador, ValorIndicador
from .http_seguro import ErrorHTTP, Limites, obtener_json
from .numeros import NumeroInvalido, leer_numero_chileno
from .sincronizacion import SinDatos

URL_BASE = "https://api.cmfchile.cl/api-sbifv3/recursos_api"
NOMBRE = "CMF"


@dataclass(frozen=True)
class _Recurso:
    ruta: str  # segmento de la URL
    lista: str  # clave de la lista en el JSON


_RECURSOS = {
    Indicador.UTM: _Recurso("utm", "UTMs"),
    Indicador.UF: _Recurso("uf", "UFs"),
    Indicador.USD: _Recurso("dolar", "Dolares"),
}

# Códigos de la CMF que no son un "sin datos" sino un problema de la cuenta (ver su documentación).
_MENSAJES_CUENTA = {
    420: "CMF indica que se superó la cuota mensual de la API key.",
    421: "CMF indica que la API key no es válida.",
    422: "CMF indica que no se envió la API key.",
}


class ErrorCMF(Exception):
    """La CMF no entregó un valor confiable. El mensaje se puede registrar: nunca trae la URL ni la key."""


class SinDatosCMF(ErrorCMF, SinDatos):
    """La CMF respondió que no hay datos para ese período (HTTP 404): no es una falla."""


class FuenteCMF:
    nombre = NOMBRE

    def __init__(self, api_key: str, url_base: str = URL_BASE, limites: Limites | None = None) -> None:
        if not api_key or not api_key.strip():
            raise ErrorCMF("Falta la API key de la CMF.")
        partes = urllib.parse.urlsplit(url_base)
        if partes.scheme != "https" and not (partes.scheme == "http" and partes.hostname == "127.0.0.1"):
            # http solo para el servidor falso de las pruebas, en la propia máquina.
            raise ErrorCMF("La dirección de la CMF debe ser HTTPS.")
        self._api_key = api_key.strip()
        self._url_base = url_base.rstrip("/")
        self._limites = limites or Limites()

    def __repr__(self) -> str:
        return "FuenteCMF()"

    __str__ = __repr__

    def valores(self, indicador: Indicador, anio: int, mes: int | None = None) -> list[ValorIndicador]:
        """Todos los valores publicados de `indicador` en el año (o en el mes, si se indica)."""
        if not 1990 <= anio <= 2999 or (mes is not None and not 1 <= mes <= 12):
            raise ErrorCMF("Período fuera de rango.")
        recurso = _RECURSOS[indicador]
        periodo = f"/{anio}" if mes is None else f"/{anio}/{mes:02d}"
        clave = urllib.parse.quote(self._api_key, safe="")
        url = f"{self._url_base}/{recurso.ruta}{periodo}?apikey={clave}&formato=json"
        datos = self._leer(url)
        return self._interpretar(indicador, recurso, datos)

    def _leer(self, url: str) -> object:
        mensaje = None
        sin_datos = False
        datos = None
        try:
            datos = obtener_json(url, self.nombre, self._limites)
        except ErrorHTTP as exc:
            sin_datos = exc.codigo == 404
            mensaje = _MENSAJES_CUENTA.get(exc.codigo or 0, str(exc))
        if sin_datos:
            raise SinDatosCMF("CMF no tiene datos para ese período.")
        if mensaje:
            raise ErrorCMF(mensaje)
        return datos

    def _interpretar(self, indicador: Indicador, recurso: _Recurso, datos: object) -> list[ValorIndicador]:
        try:
            filas = datos[recurso.lista]  # type: ignore[index]
            if not isinstance(filas, list):
                raise TypeError
            return [self._fila(indicador, fila) for fila in filas]
        except (KeyError, TypeError, ValueError, NumeroInvalido):
            pass
        raise ErrorCMF(f"CMF respondió con un formato inesperado para {indicador}.")

    def _fila(self, indicador: Indicador, fila: dict) -> ValorIndicador:
        fecha = date.fromisoformat(fila["Fecha"])
        valor = leer_numero_chileno(fila["Valor"], DECIMALES[indicador])
        if indicador is Indicador.UTM:
            fecha = fecha.replace(day=1)
        return ValorIndicador(indicador, fecha, valor, self.nombre)
