import logging
from datetime import date
from decimal import Decimal

import pytest
from conftest import KEY_PRUEBA, TOKEN_PRUEBA, dolar, uf, utm
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import IntegrityError

from indicadores import tokens
from indicadores.models import Origen, Sincronizacion, ValorGuardado
from indicadores.privacidad import limpiar_evento
from indicadores.repositorio import RepositorioDjango
from indicadores.tasks import CANDADO, sincronizar_todo

pytestmark = pytest.mark.django_db
D = Decimal
HOY = date(2026, 12, 21)


@pytest.fixture(autouse=True)
def ajustes(settings, tmp_path, monkeypatch):
    carpeta = tmp_path / "tokens"
    carpeta.mkdir()
    (carpeta / "reservas.token").write_text(TOKEN_PRUEBA + "\n")
    settings.INDICADORES_TOKENS_DIR = str(carpeta)
    settings.CMF_API_KEY = KEY_PRUEBA
    settings.CMF_API_KEY_FILE = ""
    tokens.hashes_por_app.cache_clear()
    monkeypatch.setattr("django.utils.timezone.localdate", lambda *a, **k: HOY)
    yield
    tokens.hashes_por_app.cache_clear()


def guardar(indicador, fecha, valor, origen=Origen.AUTOMATICO, nota=""):
    return ValorGuardado.objects.create(
        indicador=indicador, fecha=fecha, valor=D(valor), fuente="CMF", origen=origen, nota=nota
    )


def get(client, url, token=TOKEN_PRUEBA):
    cabeceras = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
    return client.get(url, **cabeceras)


class TestApi:
    def test_salud_sin_token(self, client):
        assert client.get("/salud/").json() == {"estado": "ok"}

    @pytest.mark.parametrize("token", [None, "malo", TOKEN_PRUEBA + "x"])
    def test_exige_token(self, client, token):
        assert get(client, "/v1/indicadores/utm/", token).status_code == 401

    def test_solo_get(self, client):
        respuesta = client.post("/v1/indicadores/utm/", HTTP_AUTHORIZATION=f"Bearer {TOKEN_PRUEBA}")
        assert respuesta.status_code == 405

    def test_vigente_y_provisorio(self, client):
        guardar("UTM", date(2026, 12, 1), "72802")
        datos = get(client, "/v1/indicadores/utm/").json()
        assert datos == {
            "indicador": "UTM",
            "fecha": "2026-12-01",
            "valor": "72802",
            "fuente": "CMF",
            "provisorio": False,
            "consultado_para": "2026-12-21",
        }
        futura = get(client, "/v1/indicadores/utm/?fecha=2027-02-10").json()
        assert futura["valor"] == "72802" and futura["provisorio"] is True

    def test_uf_con_decimales(self, client):
        guardar("UF", HOY, "40312.57")
        assert get(client, "/v1/indicadores/uf/").json()["valor"] == "40312.57"

    @pytest.mark.parametrize(
        ("url", "estado"),
        [
            ("/v1/indicadores/ipc/", 404),
            ("/v1/indicadores/utm/", 404),  # sin datos
            ("/v1/indicadores/utm/?fecha=21-12-2026", 400),
            ("/v1/indicadores/utm/?fecha=20261221", 400),
            ("/v1/indicadores/utm/?fecha=2026-W52-1", 400),
            ("/v1/indicadores/utm/?fecha=1900-01-01", 400),
            ("/v1/indicadores/utm/?fecha=2030-01-01", 400),
            ("/v1/indicadores/utm/serie/?meses=0", 400),
            ("/v1/indicadores/utm/serie/?meses=99", 400),
            ("/v1/indicadores/utm/serie/?meses=x", 400),
            ("/v1/convertir/?cantidad=abc&unidad=UTM", 400),
            ("/v1/convertir/?cantidad=1&unidad=EUR", 400),
            ("/v1/convertir/?cantidad=10000000&unidad=UTM", 400),
            ("/v1/convertir/?cantidad=1&unidad=UTM&redondeo=raro", 400),
        ],
    )
    def test_errores(self, client, url, estado):
        respuesta = get(client, url)
        assert respuesta.status_code == estado and "error" in respuesta.json()

    def test_serie(self, client):
        for mes, valor in [(1, "68000"), (11, "72500"), (12, "72802")]:
            guardar("UTM", date(2026, mes, 1), valor)
        guardar("UTM", date(2025, 12, 1), "67000")
        datos = get(client, "/v1/indicadores/utm/serie/?meses=2").json()
        assert [v["fecha"] for v in datos["valores"]] == ["2026-11-01", "2026-12-01"]
        assert len(get(client, "/v1/indicadores/utm/serie/").json()["valores"]) == 3

    def test_convertir(self, client):
        guardar("UTM", date(2026, 12, 1), "72802")
        datos = get(client, "/v1/convertir/?cantidad=0.132&unidad=utm").json()
        assert datos["pesos"] == "9610" and datos["valor_usado"]["valor"] == "72802"
        cercano = get(client, "/v1/convertir/?cantidad=0.132&unidad=UTM&redondeo=abajo").json()
        assert cercano["pesos"] == "9609"
        clp = get(client, "/v1/convertir/?cantidad=9500&unidad=CLP").json()
        assert clp["pesos"] == "9500" and clp["valor_usado"] is None
        exponente = get(client, "/v1/convertir/?cantidad=1E%2B5&unidad=CLP&redondeo=ninguno").json()
        assert exponente["pesos"] == "100000" and exponente["cantidad"] == "100000"

    def test_salud_sin_base(self, client, monkeypatch):
        def falla():
            raise OSError("sin base")

        monkeypatch.setattr("indicadores.views.connection.cursor", falla)
        assert client.get("/salud/").status_code == 503


class TestTokens:
    def test_token_corto_o_nombre_invalido_detiene(self, settings, tmp_path):
        (tmp_path / "corto.token").write_text("abc")
        settings.INDICADORES_TOKENS_DIR = str(tmp_path)
        tokens.hashes_por_app.cache_clear()
        with pytest.raises(ImproperlyConfigured, match="corto"):
            tokens.hashes_por_app()
        (tmp_path / "corto.token").unlink()
        (tmp_path / "Mal_Nombre.token").write_text("x" * 40)
        tokens.hashes_por_app.cache_clear()
        with pytest.raises(ImproperlyConfigured, match="inválido"):
            tokens.hashes_por_app()

    def test_sin_carpeta_nadie_entra(self, settings):
        settings.INDICADORES_TOKENS_DIR = ""
        tokens.hashes_por_app.cache_clear()
        assert tokens.app_del_token(f"Bearer {TOKEN_PRUEBA}") is None

    def test_crear_token(self, settings, tmp_path):
        settings.INDICADORES_TOKENS_DIR = str(tmp_path)
        call_command("crear_token", "jpltag")
        archivo = tmp_path / "jpltag.token"
        assert archivo.stat().st_mode & 0o777 == 0o600 and len(archivo.read_text().strip()) >= 32
        with pytest.raises(Exception, match="ya existe"):
            call_command("crear_token", "jpltag")
        with pytest.raises(Exception, match="inválido"):
            call_command("crear_token", "Mal Nombre")
        settings.INDICADORES_TOKENS_DIR = ""
        with pytest.raises(Exception, match="Falta"):
            call_command("crear_token", "otra")
        call_command("crear_token", "otra", carpeta=str(tmp_path))
        assert (tmp_path / "otra.token").exists()


@pytest.fixture
def cmf(servidor, settings):
    settings.CMF_URL_BASE = servidor.url
    servidor.responder("/utm/2025", utm(("2025-12-01", "69.000")))
    servidor.responder("/utm/2026", utm(("2026-11-01", "72.500"), ("2026-12-01", "72.802")))
    servidor.responder("/uf/2025", uf(("2025-12-31", "39.700,00")))
    servidor.responder("/uf/2026", uf(("2026-12-20", "40.312,57"), ("2026-12-21", "40.320,11")))
    servidor.responder("/dolar/2025", dolar(("2025-12-30", "940,00")))
    servidor.responder("/dolar/2026", dolar(("2026-12-18", "948,12")))
    return servidor


class TestSincronizacion:
    def test_sincroniza_todo_y_es_idempotente(self, cmf, caplog):
        caplog.set_level(logging.DEBUG)
        assert sincronizar_todo() == {"UTM": True, "UF": True, "USD": True}
        assert ValorGuardado.objects.filter(indicador="UTM").count() == 3
        assert ValorGuardado.objects.get(indicador="UF", fecha=HOY).valor == D("40320.11")
        assert sincronizar_todo() == {"UTM": True, "UF": True, "USD": True}
        assert ValorGuardado.objects.count() == 8
        assert Sincronizacion.objects.filter(exitosa=True).count() == 6
        assert KEY_PRUEBA not in caplog.text

    def test_rechazo_queda_en_bitacora_y_como_error(self, cmf, caplog, settings):
        settings.INDICADORES_ACTIVOS = ["UTM"]
        cmf.responder("/utm/2026", utm(("2026-11-01", "72.500"), ("2026-12-01", "99.000")))
        assert sincronizar_todo() == {"UTM": False}
        assert not ValorGuardado.objects.filter(fecha=date(2026, 12, 1)).exists()
        assert "cambia" in Sincronizacion.objects.get().detalle
        assert any(r.levelno == logging.ERROR for r in caplog.records)

    def test_falla_de_la_cmf(self, cmf, settings, caplog):
        settings.INDICADORES_ACTIVOS = ["UTM", "UF"]
        cmf.responder("/utm/2026", {}, estado=420)
        cmf.responder("/utm/2025", {}, estado=420)
        resultado = sincronizar_todo()
        assert resultado == {"UTM": False, "UF": True}
        assert "cuota" in Sincronizacion.objects.get(indicador="UTM").detalle
        assert KEY_PRUEBA not in caplog.text

    def test_key_desde_archivo_y_archivo_faltante(self, cmf, settings, tmp_path, caplog):
        settings.INDICADORES_ACTIVOS = ["UTM"]
        archivo = tmp_path / "cmf.key"
        archivo.write_text(KEY_PRUEBA + "\n")
        settings.CMF_API_KEY_FILE = str(archivo)
        assert sincronizar_todo() == {"UTM": True}
        assert cmf.pedidos[-1][0].endswith(f"apikey={KEY_PRUEBA}&formato=json")
        settings.CMF_API_KEY_FILE = str(tmp_path / "no-existe")
        assert sincronizar_todo() == {}
        assert "FileNotFoundError" in caplog.text

    def test_sin_key(self, settings, caplog):
        settings.CMF_API_KEY = ""
        assert sincronizar_todo() == {}
        assert "Falta la API key" in caplog.text

    def test_falla_inesperada_no_detiene_los_otros(self, cmf, settings, monkeypatch, caplog):
        settings.INDICADORES_ACTIVOS = ["UTM", "UF"]
        original = RepositorioDjango.guardar

        def guardar_falla(self, valor):
            if valor.indicador.value == "UTM":
                raise IntegrityError("duplicado")
            original(self, valor)

        monkeypatch.setattr(RepositorioDjango, "guardar", guardar_falla)
        assert sincronizar_todo() == {"UTM": False, "UF": True}
        assert "IntegrityError" in Sincronizacion.objects.get(indicador="UTM").detalle

    def test_candado_ajeno_no_se_borra(self, cmf, settings, monkeypatch):
        from django.core.cache import cache

        settings.INDICADORES_ACTIVOS = ["UTM"]
        from indicadores import tasks

        original = tasks.sincronizar_indicador

        def otra_corrida_toma_el_candado(codigo, fuente):
            cache.set(CANDADO, "ajeno", 60)  # el propio venció y otra corrida lo tomó
            return original(codigo, fuente)

        monkeypatch.setattr("indicadores.tasks.sincronizar_indicador", otra_corrida_toma_el_candado)
        try:
            sincronizar_todo()
            assert cache.get(CANDADO) == "ajeno"
        finally:
            cache.delete(CANDADO)

    def test_candado(self, cmf):
        from django.core.cache import cache

        cache.add(CANDADO, "1", 60)
        try:
            assert sincronizar_todo() == {}
        finally:
            cache.delete(CANDADO)

    def test_comando(self, cmf, capsys, settings):
        call_command("sincronizar_indicadores")
        assert "UTM: OK" in capsys.readouterr().out
        cmf.responder("/utm/2026", utm(("2026-12-01", "72.900")))
        with pytest.raises(SystemExit):
            call_command("sincronizar_indicadores")
        settings.CMF_API_KEY = ""
        with pytest.raises(SystemExit):
            call_command("sincronizar_indicadores")


class TestModeloYAdmin:
    def test_restricciones_de_la_base(self):
        with pytest.raises(IntegrityError):
            guardar("UTM", date(2026, 12, 2), "72802")

    def test_manual_requiere_nota_en_la_base(self):
        with pytest.raises(IntegrityError):
            guardar("UTM", date(2026, 12, 1), "72802", origen=Origen.MANUAL)

    def test_str(self):
        assert str(guardar("UTM", date(2026, 12, 1), "72802")) == "UTM 12-2026 = 72802"
        assert str(guardar("UF", HOY, "40312.57")) == "UF 21-12-2026 = 40312.57"
        assert "OK" in str(Sincronizacion.objects.create(indicador="UTM", exitosa=True))

    @pytest.fixture
    def admin_client(self, client):
        usuario = get_user_model().objects.create_superuser("admin", "admin@example.invalid", "clave-larga-de-prueba")
        client.force_login(usuario)
        return client

    def test_agregar_valor_manual(self, admin_client):
        guardar("UTM", date(2026, 11, 1), "72500")
        datos = {"indicador": "UTM", "fecha": "2026-12-01", "valor": "72802.00", "nota": "Publicado por el SII"}
        respuesta = admin_client.post("/admin/indicadores/valorguardado/add/", datos)
        assert respuesta.status_code == 302
        manual = ValorGuardado.objects.get(fecha=date(2026, 12, 1))
        assert manual.origen == Origen.MANUAL and manual.registrado_por.username == "admin"

    @pytest.mark.parametrize(
        ("datos", "mensaje"),
        [
            ({"indicador": "UTM", "fecha": "2026-12-01", "valor": "72802", "nota": ""}, "de dónde sale"),
            ({"indicador": "UTM", "fecha": "2026-12-05", "valor": "72802", "nota": "x"}, "día 1"),
            ({"indicador": "UTM", "fecha": "2026-12-01", "valor": "72802.50", "nota": "x"}, "0 decimales"),
            ({"indicador": "UTM", "fecha": "2027-12-01", "valor": "72802", "nota": "x"}, "demasiado futura"),
            ({"indicador": "UTM", "fecha": "2026-12-01", "valor": "95000", "nota": "x"}, "cambia"),
            ({"indicador": "UTM", "fecha": "2026-11-01", "valor": "72500", "nota": "x"}, "Ya hay un valor"),
        ],
    )
    def test_valor_manual_invalido(self, admin_client, datos, mensaje):
        guardar("UTM", date(2026, 11, 1), "72500")
        respuesta = admin_client.post("/admin/indicadores/valorguardado/add/", datos)
        assert respuesta.status_code == 200 and mensaje in respuesta.content.decode()

    def test_automaticos_no_se_editan_ni_borran(self, admin_client):
        automatico = guardar("UTM", date(2026, 12, 1), "72802")
        manual = guardar("UF", HOY, "40312.57", origen=Origen.MANUAL, nota="x")
        base = "/admin/indicadores/valorguardado"
        assert admin_client.get(f"{base}/{automatico.pk}/delete/").status_code == 403
        assert admin_client.get(f"{base}/{manual.pk}/delete/").status_code == 200
        assert admin_client.post(f"{base}/{automatico.pk}/change/", {"valor": "1"}).status_code == 403
        listado = admin_client.get(f"{base}/")
        assert listado.status_code == 200 and "delete_selected" not in listado.content.decode()
        assert admin_client.get("/admin/indicadores/sincronizacion/add/").status_code == 403


def test_limpiar_evento_para_glitchtip():
    evento = {
        "message": f"https://api.cmfchile.cl/utm?apikey={KEY_PRUEBA}&formato=json",
        "request": {"headers": {"Authorization": f"Bearer {TOKEN_PRUEBA}"}},
        "extra": [f"Bearer {TOKEN_PRUEBA}", 3],
    }
    limpio = str(limpiar_evento(evento))
    assert KEY_PRUEBA not in limpio and TOKEN_PRUEBA not in limpio and "[filtrada]" in limpio


@pytest.mark.parametrize(
    ("quitar", "agregar", "mensaje"),
    [
        ("DATABASE_URL", {}, "DATABASE_URL"),
        ("VALKEY_URL", {}, "VALKEY_URL"),
        ("DJANGO_SECRET_KEY", {}, "DJANGO_SECRET_KEY"),
        (None, {"INDICADORES_ACTIVOS": "UTM,IPC"}, "INDICADORES_ACTIVOS"),
        (None, {"INDICADORES_UTM_MINIMO": "abc"}, "deben ser números"),
        (None, {"INDICADORES_UF_VARIACION_MAXIMA": "2"}, "no son coherentes"),
    ],
)
def test_produccion_no_arranca_con_configuracion_incompleta(quitar, agregar, mensaje):
    import os
    import subprocess
    import sys

    entorno = {k: v for k, v in os.environ.items() if k not in (quitar, "DJANGO_DEBUG")}
    entorno.setdefault("VALKEY_URL", "redis://valkey-de-prueba:6379/0")
    if quitar:
        entorno.pop(quitar, None)
    entorno.update(agregar)
    proceso = subprocess.run(  # noqa: S603 - comando fijo, sin datos externos
        [sys.executable, "-c", "import django; django.setup()"],
        env={**entorno, "DJANGO_SETTINGS_MODULE": "config.settings"},
        capture_output=True,
        text=True,
        check=False,
        cwd="servicio",
    )
    assert proceso.returncode != 0 and mensaje in proceso.stderr


def test_tokens_invalidos_detienen_el_arranque(tmp_path):
    import os
    import subprocess
    import sys

    (tmp_path / "reservas.token").write_text("corto")
    proceso = subprocess.run(  # noqa: S603
        [sys.executable, "-c", "import django; django.setup()"],
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", "INDICADORES_TOKENS_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
        cwd="servicio",
    )
    assert proceso.returncode != 0 and "demasiado corto" in proceso.stderr
