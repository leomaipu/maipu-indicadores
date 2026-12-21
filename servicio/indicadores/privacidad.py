"""
Defensa en profundidad: aunque ningún mensaje del servicio incluye la key de la CMF ni un token,
todo evento que va a GlitchTip pasa por aquí y se borra cualquier `apikey=...` o `Bearer ...`.
"""

import re

_PATRONES = (
    (re.compile(r"(apikey=)[^&\s\"']+", re.IGNORECASE), r"\1[filtrada]"),
    (re.compile(r"(Bearer\s+)[^\s\"']+", re.IGNORECASE), r"\1[filtrado]"),
)
_CLAVES_SENSIBLES = {"authorization", "cookie", "apikey", "api_key", "token"}


def limpiar_texto(texto: str) -> str:
    for patron, reemplazo in _PATRONES:
        texto = patron.sub(reemplazo, texto)
    return texto


def _limpiar(objeto: object, profundidad: int = 0) -> object:
    if profundidad > 20:
        return "[recortado]"
    if isinstance(objeto, str):
        return limpiar_texto(objeto)
    if isinstance(objeto, dict):
        return {
            clave: "[filtrado]" if str(clave).lower() in _CLAVES_SENSIBLES else _limpiar(valor, profundidad + 1)
            for clave, valor in objeto.items()
        }
    if isinstance(objeto, list | tuple):
        return [_limpiar(valor, profundidad + 1) for valor in objeto]
    return objeto


def limpiar_evento(evento: dict, _pista: dict | None = None) -> dict:
    return _limpiar(evento)  # type: ignore[return-value]
