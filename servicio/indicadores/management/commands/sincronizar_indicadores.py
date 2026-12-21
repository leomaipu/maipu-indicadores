from django.core.management.base import BaseCommand

from indicadores.tasks import sincronizar_todo


class Command(BaseCommand):
    help = "Consulta ahora la CMF y guarda los valores nuevos (lo mismo que hace Celery Beat)."

    def handle(self, *args, **options):
        resultado = sincronizar_todo()
        if not resultado:
            self.stderr.write("No se sincronizó (ver el registro).")
            raise SystemExit(1)
        for codigo, ok in resultado.items():
            self.stdout.write(f"{codigo}: {'OK' if ok else 'con errores (ver Sincronizaciones en el admin)'}")
        if not all(resultado.values()):
            raise SystemExit(1)
