from django.apps import AppConfig


class IndicadoresConfig(AppConfig):
    name = "indicadores"
    verbose_name = "Indicadores económicos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # Un token corto, un nombre inválido o un archivo ilegible detienen el arranque (no un 500 por petición).
        from .tokens import hashes_por_app  # noqa: PLC0415 - en ready(), cuando las apps ya están cargadas

        hashes_por_app()
