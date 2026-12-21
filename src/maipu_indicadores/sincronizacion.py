"""
Caso de uso: traer de la fuente oficial los valores de un indicador y guardar los nuevos que pasen
las validaciones. Sin Django: el servicio entrega un repositorio que cumple `Repositorio`.

Reglas:
- Un valor ya guardado nunca se sobrescribe. Si la CMF entrega otro número para una fecha ya
  guardada (automática o manual), se informa como conflicto y lo resuelve una persona en el admin.
- Un valor que no pasa las validaciones (rango, variación, fecha demasiado futura) no se guarda y
  queda como rechazo: el servicio lo registra como error (llega a GlitchTip).
- Primera carga: si no hay nada del año anterior, también se trae (la serie de 12 meses lo necesita).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Protocol

from .dominio import Indicador, ReglasValidacion, ValorIndicador, validar

# La UF se publica hasta el día 9 del mes siguiente; nada oficial debería venir más adelantado.
DIAS_FUTUROS_MAXIMOS = 45


class Fuente(Protocol):
    nombre: str

    def valores(self, indicador: Indicador, anio: int, mes: int | None = None) -> list[ValorIndicador]: ...


class Repositorio(Protocol):
    def obtener(self, indicador: Indicador, fecha: date) -> ValorIndicador | None: ...
    def anterior(self, indicador: Indicador, fecha: date) -> ValorIndicador | None: ...
    def hay_valores_del_anio(self, indicador: Indicador, anio: int) -> bool: ...
    def guardar(self, valor: ValorIndicador) -> None: ...


@dataclass
class Resultado:
    indicador: Indicador
    guardados: int = 0
    sin_cambios: int = 0
    rechazos: list[str] = field(default_factory=list)
    conflictos: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.rechazos and not self.conflictos


class SinDatos(Exception):
    """La fuente no tiene datos de ese período (no es una falla). El adaptador la traduce a esta."""


def anios_a_consultar(indicador: Indicador, hoy: date, repositorio: Repositorio) -> list[int]:
    anios = [hoy.year]
    if not repositorio.hay_valores_del_anio(indicador, hoy.year - 1):
        anios.insert(0, hoy.year - 1)
    if hoy.month == 12:
        # UF de enero (publicada desde el 10 de diciembre) y UTM de enero, si la CMF la publica antes del día 1.
        # Un año sin datos aún es un 404 normal (SinDatos).
        anios.append(hoy.year + 1)
    return anios


def sincronizar(
    indicador: Indicador,
    fuente: Fuente,
    repositorio: Repositorio,
    reglas: ReglasValidacion,
    hoy: date,
) -> Resultado:
    """Trae y guarda. Las fallas de la fuente (red, key, cuota) se propagan: quien llama las registra."""
    resultado = Resultado(indicador)
    recibidos: list[ValorIndicador] = []
    for anio in anios_a_consultar(indicador, hoy, repositorio):
        try:
            recibidos.extend(fuente.valores(indicador, anio))
        except SinDatos:
            continue
        except Exception:  # noqa: BLE001
            # El año siguiente es solo un adelanto: si esa consulta falla, se sigue con lo del año actual.
            if anio <= hoy.year:
                raise
    limite = hoy + timedelta(days=DIAS_FUTUROS_MAXIMOS)
    for valor in sorted({v.fecha: v for v in recibidos}.values(), key=lambda v: v.fecha):
        _procesar(valor, repositorio, reglas, limite, resultado)
    return resultado


def _procesar(
    valor: ValorIndicador, repositorio: Repositorio, reglas: ReglasValidacion, limite: date, resultado: Resultado
) -> None:
    if valor.fecha > limite:
        resultado.rechazos.append(f"{valor.indicador} del {valor.fecha:%d-%m-%Y}: fecha demasiado futura.")
        return
    existente = repositorio.obtener(valor.indicador, valor.fecha)
    if existente is not None:
        if existente.valor == valor.valor:
            resultado.sin_cambios += 1
        else:
            resultado.conflictos.append(
                f"{valor.indicador} del {valor.fecha:%d-%m-%Y}: guardado {existente.valor} "
                f"({existente.fuente}), {valor.fuente} informa {valor.valor}. No se cambió."
            )
        return
    errores = validar(valor, repositorio.anterior(valor.indicador, valor.fecha), reglas)
    if errores:
        resultado.rechazos.extend(errores)
        return
    repositorio.guardar(valor)
    resultado.guardados += 1
