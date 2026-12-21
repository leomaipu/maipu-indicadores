from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q

from maipu_indicadores.dominio import DECIMALES, PERIODICIDAD, Indicador, Periodicidad


class Origen(models.TextChoices):
    AUTOMATICO = "automatico", "Automático (CMF)"
    MANUAL = "manual", "Manual (admin)"


class ValorGuardado(models.Model):
    """
    Un valor oficial guardado. Nunca se modifica: si estaba mal, una persona borra el manual y
    registra otro (queda en el historial del admin). Los automáticos no se borran ni se editan.
    """

    indicador = models.CharField(max_length=3, choices=[(i.value, i.value) for i in Indicador])
    fecha = models.DateField("rige desde", help_text="Para la UTM, el día 1 del mes.")
    valor = models.DecimalField(max_digits=12, decimal_places=2)
    fuente = models.CharField(max_length=40)
    origen = models.CharField(max_length=10, choices=Origen.choices)
    nota = models.CharField(
        max_length=300, blank=True, help_text="Obligatoria para un valor manual: de dónde salió y por qué."
    )
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "valor de indicador"
        verbose_name_plural = "valores de indicadores"
        ordering = ["indicador", "-fecha"]
        constraints = [
            models.UniqueConstraint(fields=["indicador", "fecha"], name="un_valor_por_indicador_y_fecha"),
            models.CheckConstraint(condition=Q(valor__gt=0), name="valor_positivo"),
            models.CheckConstraint(
                condition=~Q(indicador=Indicador.UTM.value) | Q(fecha__day=1), name="utm_rige_desde_el_dia_1"
            ),
            models.CheckConstraint(condition=Q(origen=Origen.AUTOMATICO) | ~Q(nota=""), name="manual_con_nota"),
        ]

    def __str__(self) -> str:
        indicador = Indicador(self.indicador)
        valor = Decimal(self.valor).quantize(Decimal(1).scaleb(-DECIMALES[indicador]))
        formato = "%m-%Y" if PERIODICIDAD[indicador] is Periodicidad.MENSUAL else "%d-%m-%Y"
        return f"{self.indicador} {self.fecha:{formato}} = {valor}"


class Sincronizacion(models.Model):
    """Bitácora de cada consulta a la CMF: qué se trajo, qué se rechazó y por qué."""

    indicador = models.CharField(max_length=3)
    inicio = models.DateTimeField(auto_now_add=True)
    exitosa = models.BooleanField()
    guardados = models.PositiveIntegerField(default=0)
    sin_cambios = models.PositiveIntegerField(default=0)
    detalle = models.TextField(blank=True)

    class Meta:
        verbose_name = "sincronización"
        verbose_name_plural = "sincronizaciones"
        ordering = ["-inicio"]
        indexes = [models.Index(fields=["indicador", "-inicio"])]

    def __str__(self) -> str:
        return f"{self.indicador} {self.inicio:%d-%m-%Y %H:%M} {'OK' if self.exitosa else 'con errores'}"
