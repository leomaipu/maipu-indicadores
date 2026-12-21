"""
Dominio de los indicadores económicos: qué es un valor, cuándo rige, cómo se valida y cómo se
convierte un monto a pesos. Sin Django, sin red y sin base de datos: lo usan por igual el servicio,
la librería cliente y las pruebas.

Reglas de vigencia (una sola implementación, `fecha_objetivo` y `es_provisorio`):
  UTM  mensual: rige desde el día 1 del mes.
  UF   diaria: un valor por día calendario.
  USD  dólar observado, solo días hábiles: rige el último publicado hasta esa fecha.
Si para una fecha no hay valor publicado (por ejemplo, la UTM de un mes futuro), se entrega el último
anterior marcado como provisorio: nunca se inventa un valor.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from enum import StrEnum

PESOS = "CLP"


class Indicador(StrEnum):
    UTM = "UTM"
    UF = "UF"
    USD = "USD"


class Periodicidad(StrEnum):
    MENSUAL = "mensual"
    DIARIA = "diaria"
    DIAS_HABILES = "dias_habiles"


PERIODICIDAD: dict[Indicador, Periodicidad] = {
    Indicador.UTM: Periodicidad.MENSUAL,
    Indicador.UF: Periodicidad.DIARIA,
    Indicador.USD: Periodicidad.DIAS_HABILES,
}

# Decimales que publica la fuente oficial: la UTM es en pesos enteros; UF y dólar traen dos.
DECIMALES: dict[Indicador, int] = {Indicador.UTM: 0, Indicador.UF: 2, Indicador.USD: 2}

# El dólar no se publica los fines de semana ni feriados: un valor de hasta estos días atrás se
# considera vigente (fin de semana largo); más antiguo, se informa como provisorio.
DIAS_HABILES_DE_TOLERANCIA = 4


class Redondeo(StrEnum):
    """Cómo se lleva un monto a pesos enteros. La Ordenanza de la veterinaria usa ARRIBA."""

    ARRIBA = "arriba"
    ABAJO = "abajo"
    CERCANO = "cercano"
    NINGUNO = "ninguno"


_MODO_DECIMAL = {Redondeo.ARRIBA: ROUND_CEILING, Redondeo.ABAJO: ROUND_FLOOR, Redondeo.CERCANO: ROUND_HALF_UP}


def indicador_desde_texto(texto: str) -> Indicador:
    """'utm', 'UF', 'usd' o 'dolar' → Indicador. ValueError si no es uno conocido."""
    normal = str(texto).strip().upper()
    if normal == "DOLAR":
        normal = Indicador.USD.value
    return Indicador(normal)


@dataclass(frozen=True)
class ValorIndicador:
    """Un valor publicado. `fecha` es desde cuándo rige (para la UTM, siempre el día 1)."""

    indicador: Indicador
    fecha: date
    valor: Decimal
    fuente: str
    provisorio: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.valor, Decimal):
            raise TypeError("el valor de un indicador debe ser Decimal")
        if PERIODICIDAD[self.indicador] is Periodicidad.MENSUAL and self.fecha.day != 1:
            raise ValueError("un valor mensual rige desde el día 1")


@dataclass(frozen=True)
class Monto:
    """Una cantidad en pesos (CLP) o en un indicador: 0.132 UTM, 0.02 UF, 50 USD, 9500 CLP."""

    cantidad: Decimal
    unidad: str

    def __post_init__(self) -> None:
        if not isinstance(self.cantidad, Decimal) or not self.cantidad.is_finite():
            raise ValueError("la cantidad debe ser un Decimal finito")
        if self.cantidad < 0:
            raise ValueError("la cantidad no puede ser negativa")
        if self.unidad != PESOS:
            indicador_desde_texto(self.unidad)

    @property
    def indicador(self) -> Indicador | None:
        return None if self.unidad == PESOS else indicador_desde_texto(self.unidad)


def fecha_objetivo(indicador: Indicador, fecha: date) -> date:
    """La fecha del valor que debería regir en `fecha` (para la UTM, el día 1 de su mes)."""
    if PERIODICIDAD[indicador] is Periodicidad.MENSUAL:
        return fecha.replace(day=1)
    return fecha


def es_provisorio(indicador: Indicador, fecha_consultada: date, fecha_del_valor: date) -> bool:
    """El valor encontrado (`fecha_del_valor`, el último anterior o igual) ¿es el que corresponde?"""
    periodicidad = PERIODICIDAD[indicador]
    objetivo = fecha_objetivo(indicador, fecha_consultada)
    if periodicidad is Periodicidad.DIAS_HABILES:
        return (objetivo - fecha_del_valor).days > DIAS_HABILES_DE_TOLERANCIA
    return fecha_del_valor != objetivo


def elegir_vigente(indicador: Indicador, fecha: date, valores: Sequence[ValorIndicador]) -> ValorIndicador | None:
    """El valor que rige en `fecha` entre `valores` (del mismo indicador), o None si no hay ninguno anterior."""
    objetivo = fecha_objetivo(indicador, fecha)
    candidatos = [v for v in valores if v.indicador is indicador and v.fecha <= objetivo]
    if not candidatos:
        return None
    elegido = max(candidatos, key=lambda v: v.fecha)
    return ValorIndicador(
        elegido.indicador,
        elegido.fecha,
        elegido.valor,
        elegido.fuente,
        es_provisorio(indicador, fecha, elegido.fecha),
    )


def redondear(pesos: Decimal, redondeo: Redondeo) -> Decimal:
    if redondeo is Redondeo.NINGUNO:
        return pesos
    return pesos.quantize(Decimal(1), rounding=_MODO_DECIMAL[redondeo])


def a_pesos(monto: Monto, valor: ValorIndicador | None, redondeo: Redondeo) -> Decimal:
    """
    Convierte el monto a pesos: cantidad × valor del indicador, redondeado según `redondeo`.
    Un monto en CLP no necesita valor. Exacto con Decimal: 0.132 × 72802 = 9609.864 → 9610 (ARRIBA).
    """
    indicador = monto.indicador
    if indicador is None:
        return redondear(monto.cantidad, redondeo)
    if valor is None or valor.indicador is not indicador:
        raise ValueError(f"se necesita un valor de {indicador} para convertir este monto")
    return redondear(monto.cantidad * valor.valor, redondeo)


def tiene_decimales_validos(indicador: Indicador, valor: Decimal) -> bool:
    """ "72802" y "72802.00" sirven para la UTM; "72802.5" no."""
    return valor == valor.quantize(Decimal(1).scaleb(-DECIMALES[indicador]))


@dataclass(frozen=True)
class ReglasValidacion:
    """Límites de cordura de un indicador. Un valor fuera de ellos es un error de la fuente."""

    minimo: Decimal
    maximo: Decimal
    # Cambio relativo máximo respecto del valor anterior guardado (0.10 = 10 %).
    variacion_maxima: Decimal


def validar(nuevo: ValorIndicador, anterior: ValorIndicador | None, reglas: ReglasValidacion) -> list[str]:
    """Errores del valor nuevo ([] si pasa). `anterior` es el último guardado antes de su fecha."""
    errores = []
    if not tiene_decimales_validos(nuevo.indicador, nuevo.valor):
        errores.append(f"{nuevo.indicador} trae más decimales de los que publica la fuente.")
    if not reglas.minimo <= nuevo.valor <= reglas.maximo:
        errores.append(
            f"{nuevo.indicador} del {nuevo.fecha:%d-%m-%Y} = {nuevo.valor} está fuera del rango "
            f"permitido ({reglas.minimo} a {reglas.maximo})."
        )
    elif anterior is not None and anterior.valor > 0:
        variacion = abs(nuevo.valor - anterior.valor) / anterior.valor
        if variacion > reglas.variacion_maxima:
            errores.append(
                f"{nuevo.indicador} del {nuevo.fecha:%d-%m-%Y} = {nuevo.valor} cambia "
                f"{variacion:.1%} respecto de {anterior.valor} ({anterior.fecha:%d-%m-%Y}); "
                f"el máximo permitido es {reglas.variacion_maxima:.1%}."
            )
    return errores
