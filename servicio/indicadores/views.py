"""
API interna de solo lectura. Solo se publica en la red Docker interna y exige el token de una app
(excepto /salud/). Los valores van como texto decimal para no perder precisión en JSON.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.conf import settings
from django.db import connection
from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from maipu_indicadores.dominio import (
    DECIMALES,
    Indicador,
    Monto,
    Redondeo,
    ValorIndicador,
    a_pesos,
    indicador_desde_texto,
)

from .repositorio import RepositorioDjango
from .tokens import app_del_token

logger = logging.getLogger("indicadores.api")
FECHA_MINIMA = date(1990, 1, 1)
FECHA_MAXIMA_FUTURA = timedelta(days=366)


class Rechazo(Exception):
    def __init__(self, estado: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.estado = estado


def _error(estado: int, mensaje: str) -> JsonResponse:
    return JsonResponse({"error": mensaje}, status=estado)


def con_token(vista):
    @require_GET
    @wraps(vista)
    def envoltura(request: HttpRequest, *args, **kwargs):
        app = app_del_token(request.headers.get("Authorization"))
        if app is None:
            return _error(401, "Token ausente o inválido.")
        request.app_cliente = app  # type: ignore[attr-defined]
        try:
            respuesta = vista(request, *args, **kwargs)
        except Rechazo as exc:
            return _error(exc.estado, str(exc))
        respuesta["Cache-Control"] = "private, max-age=300"
        return respuesta

    return envoltura


def _indicador(codigo: str) -> Indicador:
    try:
        return indicador_desde_texto(codigo)
    except ValueError:
        raise Rechazo(404, "Indicador desconocido. Use utm, uf o usd.") from None


def _fecha(request: HttpRequest) -> date:
    texto = request.GET.get("fecha")
    if not texto:
        return timezone.localdate()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):  # fromisoformat también acepta "20261221" o "2026-W52-1"
            raise ValueError
        fecha = date.fromisoformat(texto)
    except ValueError:
        raise Rechazo(400, "La fecha debe tener el formato AAAA-MM-DD.") from None
    if not FECHA_MINIMA <= fecha <= timezone.localdate() + FECHA_MAXIMA_FUTURA:
        raise Rechazo(400, "Fecha fuera de rango.")
    return fecha


def _json(valor: ValorIndicador) -> dict:
    return {
        "indicador": valor.indicador.value,
        "fecha": valor.fecha.isoformat(),
        # Con los decimales que publica la fuente: la UTM "72802", la UF "39123.45".
        "valor": str(valor.valor.quantize(Decimal(1).scaleb(-DECIMALES[valor.indicador]))),
        "fuente": valor.fuente,
        "provisorio": valor.provisorio,
    }


def _vigente(indicador: Indicador, fecha: date) -> ValorIndicador:
    valor = RepositorioDjango().vigente(indicador, fecha)
    if valor is None:
        raise Rechazo(404, f"No hay valores de {indicador} para esa fecha.")
    return valor


@con_token
def en_fecha(request: HttpRequest, codigo: str) -> JsonResponse:
    """GET /v1/indicadores/<utm|uf|usd>/?fecha=AAAA-MM-DD (por defecto, hoy)."""
    fecha = _fecha(request)
    return JsonResponse({**_json(_vigente(_indicador(codigo), fecha)), "consultado_para": fecha.isoformat()})


@con_token
def serie(request: HttpRequest, codigo: str) -> JsonResponse:
    """GET /v1/indicadores/<codigo>/serie/?meses=12 — valores de los últimos N meses, del más antiguo al más nuevo."""
    indicador = _indicador(codigo)
    maximo = settings.INDICADORES_SERIE_MESES_MAXIMOS
    try:
        meses = int(request.GET.get("meses", "12"))
    except ValueError:
        raise Rechazo(400, "meses debe ser un número entero.") from None
    if not 1 <= meses <= maximo:
        raise Rechazo(400, f"meses debe estar entre 1 y {maximo}.")
    hasta = timezone.localdate()
    primer_dia = hasta.replace(day=1)
    anio, mes = divmod(primer_dia.year * 12 + primer_dia.month - 1 - (meses - 1), 12)
    desde = date(anio, mes + 1, 1)
    valores = RepositorioDjango().serie(indicador, desde, hasta)
    return JsonResponse({"indicador": indicador.value, "valores": [_json(v) for v in valores]})


@con_token
def convertir(request: HttpRequest) -> JsonResponse:
    """GET /v1/convertir/?cantidad=0.132&unidad=UTM&fecha=AAAA-MM-DD&redondeo=arriba → pesos."""
    try:
        monto = Monto(Decimal(request.GET.get("cantidad", "")), request.GET.get("unidad", "").upper())
        redondeo = Redondeo(request.GET.get("redondeo", Redondeo.ARRIBA.value))
    except (InvalidOperation, ValueError):
        raise Rechazo(400, "Use cantidad (decimal con punto), unidad (CLP, UTM, UF o USD) y redondeo válido.") from None
    if monto.cantidad > Decimal(10**6):
        raise Rechazo(400, "Cantidad fuera de rango.")
    fecha = _fecha(request)
    valor = _vigente(monto.indicador, fecha) if monto.indicador else None
    pesos = a_pesos(monto, valor, redondeo)
    return JsonResponse(
        {
            "pesos": format(pesos, "f"),
            "cantidad": format(monto.cantidad, "f"),
            "unidad": monto.unidad,
            "redondeo": redondeo.value,
            "consultado_para": fecha.isoformat(),
            "valor_usado": _json(valor) if valor else None,
        }
    )


@require_GET
def salud(_request: HttpRequest) -> JsonResponse:
    """Sin token (lo usa el healthcheck de Docker). Responde 200 si Django y la base contestan."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:  # noqa: BLE001 - cualquier falla de la base es "no saludable"
        logger.exception("La base de datos no responde.")
        return JsonResponse({"estado": "error"}, status=503)
    return JsonResponse({"estado": "ok"})
