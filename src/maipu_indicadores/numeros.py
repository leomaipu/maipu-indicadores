"""
Lectura estricta de números con formato chileno ("72.802", "39.123,45", "948,12").

Leer mal un separador multiplica o divide un valor por mil, y de estos valores dependen montos que
se cobran: ante cualquier forma inesperada se rechaza, nunca se adivina.
"""

import re
from decimal import Decimal

# Miles con punto (grupos de 3), decimales con coma. Sin signo: ningún indicador es negativo.
_FORMATO = re.compile(r"(?P<entero>\d{1,3}(?:\.\d{3})*|\d+)(?:,(?P<decimales>\d+))?")


class NumeroInvalido(ValueError):
    """El texto no es un número chileno válido para el indicador. El mensaje nunca repite el texto."""


def leer_numero_chileno(texto: object, decimales_maximos: int) -> Decimal:
    """
    Convierte el texto a Decimal exacto (sin pasar por float).

    Acepta "72.802", "72802", "39.123,45" y "948,12". Rechaza signos, espacios internos, separadores
    mal agrupados ("1.23.456"), más decimales que `decimales_maximos` y cualquier tipo que no sea str.
    """
    if not isinstance(texto, str):
        raise NumeroInvalido("el valor no viene como texto")
    coincidencia = _FORMATO.fullmatch(texto.strip())
    if not coincidencia:
        raise NumeroInvalido("el valor no tiene formato numérico chileno")
    entero = coincidencia["entero"].replace(".", "")
    # "68.647,00" es 68647: los ceros finales no son precisión real y no deben contar como decimales.
    decimales = (coincidencia["decimales"] or "").rstrip("0")
    if len(decimales) > decimales_maximos:
        raise NumeroInvalido("el valor trae más decimales de los permitidos")
    return Decimal(f"{entero}.{decimales}" if decimales else entero)
