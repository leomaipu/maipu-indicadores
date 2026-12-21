"""Repositorio Django de los valores: lo que el caso de uso y la API necesitan de la base."""

from datetime import date

from maipu_indicadores.dominio import Indicador, ValorIndicador, elegir_vigente, fecha_objetivo

from .models import Origen, ValorGuardado


def a_dominio(fila: ValorGuardado) -> ValorIndicador:
    return ValorIndicador(Indicador(fila.indicador), fila.fecha, fila.valor, fila.fuente)


class RepositorioDjango:
    def obtener(self, indicador: Indicador, fecha: date) -> ValorIndicador | None:
        fila = ValorGuardado.objects.filter(indicador=indicador.value, fecha=fecha).first()
        return a_dominio(fila) if fila else None

    def anterior(self, indicador: Indicador, fecha: date) -> ValorIndicador | None:
        fila = ValorGuardado.objects.filter(indicador=indicador.value, fecha__lt=fecha).order_by("-fecha").first()
        return a_dominio(fila) if fila else None

    def hay_valores_del_anio(self, indicador: Indicador, anio: int) -> bool:
        return ValorGuardado.objects.filter(indicador=indicador.value, fecha__year=anio).exists()

    def guardar(self, valor: ValorIndicador) -> None:
        ValorGuardado.objects.create(
            indicador=valor.indicador.value,
            fecha=valor.fecha,
            valor=valor.valor,
            fuente=valor.fuente,
            origen=Origen.AUTOMATICO,
        )

    def vigente(self, indicador: Indicador, fecha: date) -> ValorIndicador | None:
        """El valor que rige en `fecha`, marcado provisorio si es el último anterior y no el que corresponde."""
        fila = (
            ValorGuardado.objects.filter(indicador=indicador.value, fecha__lte=fecha_objetivo(indicador, fecha))
            .order_by("-fecha")
            .first()
        )
        return elegir_vigente(indicador, fecha, [a_dominio(fila)]) if fila else None

    def serie(self, indicador: Indicador, desde: date, hasta: date) -> list[ValorIndicador]:
        filas = ValorGuardado.objects.filter(indicador=indicador.value, fecha__range=(desde, hasta)).order_by("fecha")
        return [a_dominio(f) for f in filas]
