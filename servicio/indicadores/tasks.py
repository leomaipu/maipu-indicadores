"""
Consulta programada a la CMF (Celery Beat). Cada indicador se sincroniza por separado: una falla en
uno no impide los otros. Todo rechazo, conflicto o falla queda en la bitácora (admin) y como ERROR en
el registro, que llega a GlitchTip. Ningún mensaje incluye la key.
"""

import logging
import secrets
from pathlib import Path

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from maipu_indicadores.cmf import ErrorCMF, FuenteCMF
from maipu_indicadores.dominio import ReglasValidacion, indicador_desde_texto
from maipu_indicadores.sincronizacion import Resultado, sincronizar

from .models import Sincronizacion
from .repositorio import RepositorioDjango

logger = logging.getLogger("indicadores.sincronizacion")
CANDADO = "sincronizar-indicadores"
SEGUNDOS_CANDADO = 15 * 60


def leer_api_key() -> str:
    if settings.CMF_API_KEY_FILE:
        return Path(settings.CMF_API_KEY_FILE).read_text(encoding="utf-8").strip()
    return settings.CMF_API_KEY.strip()


def sincronizar_indicador(codigo: str, fuente: FuenteCMF) -> Resultado | None:
    indicador = indicador_desde_texto(codigo)
    reglas = ReglasValidacion(**settings.INDICADORES_REGLAS[indicador.value])
    try:
        resultado = sincronizar(indicador, fuente, RepositorioDjango(), reglas, timezone.localdate())
    except ErrorCMF as exc:
        logger.error("No se pudo sincronizar %s: %s", indicador, exc)
        Sincronizacion.objects.create(indicador=indicador.value, exitosa=False, detalle=str(exc))
        return None
    except Exception as exc:  # noqa: BLE001 - una falla de la base no debe impedir los otros indicadores
        # Ej.: IntegrityError si alguien registró el mismo valor en el admin durante la corrida.
        # Solo el tipo, sin traza ni mensaje: así nada que venga de afuera llega al registro ni a GlitchTip.
        logger.error("Falla inesperada al sincronizar %s (%s).", indicador, type(exc).__name__)
        Sincronizacion.objects.create(
            indicador=indicador.value, exitosa=False, detalle=f"Falla inesperada: {type(exc).__name__}"
        )
        return None
    problemas = resultado.rechazos + resultado.conflictos
    for problema in problemas:
        logger.error("Sincronización de %s: %s", indicador, problema)
    Sincronizacion.objects.create(
        indicador=indicador.value,
        exitosa=resultado.ok,
        guardados=resultado.guardados,
        sin_cambios=resultado.sin_cambios,
        detalle="\n".join(problemas),
    )
    if resultado.guardados:
        logger.info("%s: %d valores nuevos guardados.", indicador, resultado.guardados)
    return resultado


@shared_task
def sincronizar_todo() -> dict[str, bool]:
    """Sincroniza los indicadores activos. Un candado en Valkey evita dos corridas a la vez."""
    dueno = secrets.token_hex(8)
    if not cache.add(CANDADO, dueno, SEGUNDOS_CANDADO):
        logger.warning("Ya hay una sincronización en curso; se omite esta.")
        return {}
    try:
        try:
            fuente = FuenteCMF(leer_api_key(), settings.CMF_URL_BASE)
        except (ErrorCMF, OSError) as exc:
            # OSError: el archivo de la key no existe o no se puede leer (el mensaje no trae la key).
            logger.error("No se puede consultar la CMF: %s", type(exc).__name__ if isinstance(exc, OSError) else exc)
            return {}
        return {
            codigo: bool(resultado and resultado.ok)
            for codigo in settings.INDICADORES_ACTIVOS
            for resultado in [sincronizar_indicador(codigo, fuente)]
        }
    finally:
        # Solo se libera el candado propio (si venció y otra corrida lo tomó, no se le borra).
        if cache.get(CANDADO) == dueno:
            cache.delete(CANDADO)
