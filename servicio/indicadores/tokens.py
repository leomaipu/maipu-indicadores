"""
Autenticación de las apps: un token por app, en `INDICADORES_TOKENS_DIR/<app>.token`. Se guarda en
memoria solo su hash SHA-256 y se compara en tiempo constante. Rotar un token = cambiar el archivo
y reiniciar el contenedor web. Mismo esquema que maipu-avisos.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from functools import cache
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_NOMBRE_APP = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
LARGO_MINIMO = 32


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


@cache
def hashes_por_app() -> dict[str, bytes]:
    carpeta = settings.INDICADORES_TOKENS_DIR
    if not carpeta:
        return {}
    hashes = {}
    for archivo in sorted(Path(carpeta).glob("*.token")):
        nombre = archivo.stem
        token = archivo.read_text(encoding="utf-8").strip()
        if not _NOMBRE_APP.fullmatch(nombre):
            raise ImproperlyConfigured(f"Nombre de app inválido en {archivo.name}: solo minúsculas, números y guiones.")
        if len(token) < LARGO_MINIMO:
            raise ImproperlyConfigured(f"El token de {nombre} es demasiado corto (mínimo {LARGO_MINIMO} caracteres).")
        hashes[nombre] = _hash(token)
    return hashes


def app_del_token(cabecera: str | None) -> str | None:
    """Nombre de la app dueña del token de la cabecera `Authorization: Bearer <token>`, o None."""
    if not cabecera or not cabecera.startswith("Bearer "):
        return None
    recibido = _hash(cabecera.removeprefix("Bearer ").strip())
    encontrada = None
    for nombre, esperado in hashes_por_app().items():
        # Se recorren todas sin cortar: el tiempo no revela cuál coincidió.
        if hmac.compare_digest(recibido, esperado):
            encontrada = nombre
    return encontrada
