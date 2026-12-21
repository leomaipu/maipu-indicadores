import secrets
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from indicadores.tokens import _NOMBRE_APP


class Command(BaseCommand):
    help = "Crea el token de una app en INDICADORES_TOKENS_DIR/<app>.token (permiso 600). No lo muestra."

    def add_arguments(self, parser):
        parser.add_argument("app", help="Nombre de la app: minúsculas, números y guiones (ej. reservas).")
        parser.add_argument(
            "--carpeta",
            default="",
            help="Dónde crearlo (por defecto INDICADORES_TOKENS_DIR, que el web monta de solo lectura).",
        )

    def handle(self, *args, app, carpeta, **options):
        if not _NOMBRE_APP.fullmatch(app):
            raise CommandError("Nombre inválido: solo minúsculas, números y guiones.")
        carpeta = carpeta or settings.INDICADORES_TOKENS_DIR
        if not carpeta:
            raise CommandError("Falta INDICADORES_TOKENS_DIR o --carpeta.")
        archivo = Path(carpeta) / f"{app}.token"
        if archivo.exists():
            raise CommandError(f"{archivo.name} ya existe. Para rotarlo, bórrelo primero.")
        archivo.touch(mode=0o600)
        archivo.write_text(secrets.token_urlsafe(32) + "\n", encoding="utf-8")
        self.stdout.write(
            f"Creado {archivo}. Cópielo al app.env de la app como INDICADORES_TOKEN y reinicie el servicio."
        )
