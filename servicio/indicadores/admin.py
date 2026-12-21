"""
Admin: ver la historia y la bitácora, y registrar un valor manual cuando la CMF no responde o
entregó algo que no pasó las validaciones. Un valor manual pasa por las mismas validaciones, exige
una nota y queda con el usuario que lo registró. Nada se edita: se borra (solo los manuales) y se
vuelve a registrar, y el admin de Django deja la huella en su historial.
"""

from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib import admin
from django.utils import timezone

from maipu_indicadores.dominio import (
    DECIMALES,
    Indicador,
    ReglasValidacion,
    ValorIndicador,
    tiene_decimales_validos,
    validar,
)
from maipu_indicadores.sincronizacion import DIAS_FUTUROS_MAXIMOS

from .models import Origen, Sincronizacion, ValorGuardado
from .repositorio import RepositorioDjango


class ValorManualForm(forms.ModelForm):
    class Meta:
        model = ValorGuardado
        fields = ["indicador", "fecha", "valor", "nota"]

    def clean(self):
        datos = super().clean()
        codigo, fecha, valor = (datos.get(c) for c in ("indicador", "fecha", "valor"))
        if not (datos.get("nota") or "").strip():
            self.add_error("nota", "Indique de dónde sale el valor y por qué se registra a mano.")
        if codigo and fecha and valor is not None:
            for campo, error in self._errores(Indicador(codigo), fecha, valor):
                self.add_error(campo, error)
        return datos

    @staticmethod
    def _errores(indicador, fecha, valor):
        """(campo, mensaje) de cada problema, en orden: forma, duplicado y luego reglas de cordura."""
        if indicador is Indicador.UTM and fecha.day != 1:
            return [("fecha", "La UTM rige desde el día 1 del mes.")]
        if fecha > timezone.localdate() + timedelta(days=DIAS_FUTUROS_MAXIMOS):
            return [("fecha", "Fecha demasiado futura: revise el año.")]
        if not tiene_decimales_validos(indicador, valor):
            return [("valor", f"{indicador} se publica con {DECIMALES[indicador]} decimales.")]
        repositorio = RepositorioDjango()
        if repositorio.obtener(indicador, fecha):
            return [("fecha", "Ya hay un valor para esa fecha. Si es manual y está mal, bórrelo primero.")]
        reglas = ReglasValidacion(**settings.INDICADORES_REGLAS[indicador.value])
        nuevo = ValorIndicador(indicador, fecha, valor, "Manual")
        return [("valor", e) for e in validar(nuevo, repositorio.anterior(indicador, fecha), reglas)]


@admin.register(ValorGuardado)
class ValorGuardadoAdmin(admin.ModelAdmin):
    form = ValorManualForm
    list_display = ["indicador", "fecha", "valor", "origen", "fuente", "registrado_por", "creado"]
    list_filter = ["indicador", "origen"]
    date_hierarchy = "fecha"
    search_fields = ["nota"]
    readonly_fields = ["fuente", "origen", "registrado_por", "creado"]
    # Sin acciones masivas ("borrar seleccionados" borraría también valores automáticos).
    actions = None

    def has_change_permission(self, request, obj=None):
        return False if obj is not None else super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.origen == Origen.AUTOMATICO:
            return False
        return super().has_delete_permission(request, obj)

    def save_model(self, request, obj, form, change):
        obj.origen = Origen.MANUAL
        obj.fuente = "Manual"
        obj.registrado_por = request.user
        super().save_model(request, obj, form, change)


@admin.register(Sincronizacion)
class SincronizacionAdmin(admin.ModelAdmin):
    list_display = ["inicio", "indicador", "exitosa", "guardados", "sin_cambios"]
    list_filter = ["indicador", "exitosa"]
    readonly_fields = ["inicio", "indicador", "exitosa", "guardados", "sin_cambios", "detalle"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


admin.site.site_header = "Indicadores económicos — Municipalidad de Maipú"
admin.site.site_title = "maipu-indicadores"
