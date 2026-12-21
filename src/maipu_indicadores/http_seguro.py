"""
Descarga HTTP acotada, compartida por el adaptador de la CMF y por la librería cliente.

- No sigue redirecciones: la API de la CMF lleva la key en la URL y una redirección podría
  entregarla a otro destino.
- Tope por operación de red, tope de tiempo TOTAL y tope de tamaño: un servidor que responde gota a
  gota no retiene un worker (ningún timeout de socket acota eso; por eso la descarga corre en su
  propio hilo).
- Ningún error que sale de acá conserva la URL ni la excepción original (que la contiene): los
  mensajes se pueden registrar y enviar a GlitchTip sin filtrar la key.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


class _SinRedirecciones(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ARG002 - firma de urllib
        return None


_ABRIDOR = urllib.request.build_opener(_SinRedirecciones)


@dataclass(frozen=True)
class Limites:
    segundos_por_operacion: float = 4.0
    segundos_totales: float = 5.0
    bytes_maximos: int = 512 * 1024


class ErrorHTTP(Exception):
    """Falla de red o de protocolo. `codigo` es el estado HTTP si hubo respuesta. Sin URL en el mensaje."""

    def __init__(self, mensaje: str, codigo: int | None = None, es_json: bool = False) -> None:
        super().__init__(mensaje)
        self.codigo = codigo
        # Si la respuesta de error venía como JSON (una respuesta de la propia API, no de un proxy o ruta errada).
        self.es_json = es_json


class _Excedido(Exception):
    pass


def _descargar(peticion: urllib.request.Request, limites: Limites) -> bytes:
    resultado: dict[str, object] = {}

    def tarea() -> None:
        try:
            partes, leidos = [], 0
            limite = time.monotonic() + limites.segundos_totales
            with _ABRIDOR.open(peticion, timeout=limites.segundos_por_operacion) as resp:  # noqa: S310 - esquema validado por quien llama
                while parte := resp.read1(16 * 1024):
                    partes.append(parte)
                    leidos += len(parte)
                    if leidos > limites.bytes_maximos or time.monotonic() > limite:
                        raise _Excedido
            resultado["cuerpo"] = b"".join(partes)
        except Exception as exc:  # noqa: BLE001 - se clasifica afuera, en el hilo principal
            resultado["error"] = exc

    hilo = threading.Thread(target=tarea, daemon=True)
    hilo.start()
    hilo.join(limites.segundos_totales)
    if hilo.is_alive():
        raise _Excedido
    if "error" in resultado:
        raise resultado["error"]  # type: ignore[misc]
    return resultado["cuerpo"]  # type: ignore[return-value]


def obtener_json(url: str, nombre: str, limites: Limites, cabeceras: dict[str, str] | None = None) -> object:
    """
    GET a `url` y decodifica JSON. `nombre` identifica al servidor en los mensajes de error.
    Lanza ErrorHTTP (con `codigo` si el servidor respondió un estado de error). El error se arma
    fuera de cada `except` para no encadenar la excepción original, cuya URL puede traer la key.
    """
    if not url.startswith(("https://", "http://")):
        raise ErrorHTTP(f"La dirección de {nombre} no es HTTP(S).")
    peticion = urllib.request.Request(url, headers={"Accept": "application/json", **(cabeceras or {})})  # noqa: S310
    codigo = None
    es_json = False
    mensaje = None
    datos = None
    try:
        datos = json.loads(_descargar(peticion, limites).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        codigo = exc.code
        es_json = (exc.headers.get("Content-Type") or "").startswith("application/json")
        mensaje = f"{nombre} respondió con el error HTTP {exc.code}."
        exc.close()
    except _Excedido:
        mensaje = f"{nombre} respondió con un contenido demasiado grande o demasiado lento."
    except (ValueError, RecursionError):
        mensaje = f"{nombre} respondió con un formato inesperado."
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        mensaje = f"No se pudo conectar a {nombre} ({type(getattr(exc, 'reason', exc)).__name__})."
    if mensaje:
        raise ErrorHTTP(mensaje, codigo, es_json)
    return datos
