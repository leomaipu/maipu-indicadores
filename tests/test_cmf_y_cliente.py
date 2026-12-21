import logging
from datetime import date
from decimal import Decimal

import pytest
from conftest import KEY_PRUEBA, dolar, uf, utm

from maipu_indicadores.cliente import ClienteIndicadores, ErrorIndicadores, SinValor
from maipu_indicadores.cmf import ErrorCMF, FuenteCMF, SinDatosCMF
from maipu_indicadores.dominio import Indicador, Monto, Redondeo
from maipu_indicadores.http_seguro import ErrorHTTP, Limites, obtener_json

D = Decimal
RAPIDO = Limites(segundos_por_operacion=1.0, segundos_totales=1.5, bytes_maximos=4096)


def fuente(servidor):
    return FuenteCMF(KEY_PRUEBA, servidor.url, RAPIDO)


class TestFuenteCMF:
    def test_lee_utm_uf_y_dolar(self, servidor):
        servidor.responder("/utm/2026", utm(("2026-11-01", "72.500"), ("2026-12-01", "72.802")))
        servidor.responder("/uf/2026/12", uf(("2026-12-20", "40.312,57")))
        servidor.responder("/dolar/2026", dolar(("2026-12-18", "948,12")))
        valores = fuente(servidor).valores(Indicador.UTM, 2026)
        assert [(v.fecha, v.valor) for v in valores] == [(date(2026, 11, 1), D(72500)), (date(2026, 12, 1), D(72802))]
        assert fuente(servidor).valores(Indicador.UF, 2026, 12)[0].valor == D("40312.57")
        assert fuente(servidor).valores(Indicador.USD, 2026)[0].valor == D("948.12")
        ruta, _ = servidor.pedidos[0]
        assert ruta == f"/utm/2026?apikey={KEY_PRUEBA}&formato=json"

    def test_utm_con_fecha_distinta_del_dia_1_se_normaliza(self, servidor):
        servidor.responder("/utm/2026", utm(("2026-12-02", "72.802")))
        assert fuente(servidor).valores(Indicador.UTM, 2026)[0].fecha == date(2026, 12, 1)

    @pytest.mark.parametrize(
        ("estado", "clase", "texto"),
        [
            (404, SinDatosCMF, "no tiene datos"),
            (420, ErrorCMF, "cuota"),
            (421, ErrorCMF, "no es válida"),
            (422, ErrorCMF, "no se envió"),
            (503, ErrorCMF, "HTTP 503"),
        ],
    )
    def test_errores_sin_filtrar_la_key(self, servidor, estado, clase, texto):
        servidor.responder("/utm/2026", {"CodigoHTTP": estado}, estado=estado)
        with pytest.raises(clase, match=texto) as error:
            fuente(servidor).valores(Indicador.UTM, 2026)
        assert KEY_PRUEBA not in str(error.value)
        # Sin excepción encadenada: la original (urllib) trae la URL con la key.
        assert error.value.__cause__ is None and error.value.__context__ is None

    @pytest.mark.parametrize(
        "cuerpo",
        [
            {"otra": []},
            {"UTMs": {"Valor": "1"}},
            utm(("2026-13-01", "72.802")),
            utm(("2026-12-01", "72,802.00")),
            b"<xml>no es json</xml>",
        ],
    )
    def test_formato_inesperado(self, servidor, cuerpo):
        servidor.responder("/utm/2026", cuerpo)
        with pytest.raises(ErrorCMF, match="formato inesperado"):
            fuente(servidor).valores(Indicador.UTM, 2026)

    def test_no_sigue_redirecciones(self, servidor):
        servidor.responder("/utm/2026", b"", estado=302, cabeceras={"Location": "http://127.0.0.1:9/robo"})
        with pytest.raises(ErrorCMF, match="HTTP 302"):
            fuente(servidor).valores(Indicador.UTM, 2026)
        assert len(servidor.pedidos) == 1

    def test_respuesta_demasiado_grande_o_lenta(self, servidor):
        servidor.responder("/utm/2026", b"x" * 10_000)
        with pytest.raises(ErrorCMF, match="demasiado grande o demasiado lento"):
            fuente(servidor).valores(Indicador.UTM, 2026)
        servidor.responder("/uf/2026", utm(("2026-12-01", "72.802")), espera=0.05)
        with pytest.raises(ErrorCMF, match="demasiado grande o demasiado lento"):
            fuente(servidor).valores(Indicador.UF, 2026)

    def test_sin_conexion(self):
        with pytest.raises(ErrorCMF, match="No se pudo conectar"):
            FuenteCMF(KEY_PRUEBA, "http://127.0.0.1:9", RAPIDO).valores(Indicador.UTM, 2026)

    def test_configuracion_invalida_y_repr(self):
        with pytest.raises(ErrorCMF):
            FuenteCMF("  ")
        with pytest.raises(ErrorCMF, match="HTTPS"):
            FuenteCMF(KEY_PRUEBA, "http://api.cmfchile.cl")
        with pytest.raises(ErrorCMF, match="HTTPS"):
            FuenteCMF(KEY_PRUEBA, "http://127.0.0.1.dominio-ajeno.tld")
        f = FuenteCMF(KEY_PRUEBA)
        assert KEY_PRUEBA not in repr(f) and KEY_PRUEBA not in str(f)
        with pytest.raises(ErrorCMF, match="Período"):
            f.valores(Indicador.UTM, 1800)
        with pytest.raises(ErrorCMF, match="Período"):
            f.valores(Indicador.UTM, 2026, 13)

    def test_obtener_json_rechaza_esquemas_raros(self):
        with pytest.raises(ErrorHTTP, match="no es HTTP"):
            obtener_json("file:///etc/passwd", "X", RAPIDO)

    def test_la_key_nunca_aparece_en_el_registro(self, servidor, caplog):
        caplog.set_level(logging.DEBUG)
        servidor.responder("/utm/2026", {}, estado=500)
        with pytest.raises(ErrorCMF):
            fuente(servidor).valores(Indicador.UTM, 2026)
        assert KEY_PRUEBA not in caplog.text


class CacheMemoria:
    def __init__(self):
        self.datos = {}

    def get(self, key, default=None):
        return self.datos.get(key, default)

    def set(self, key, value, timeout=None):
        self.datos[key] = value


def respuesta_servicio(valor="72802", provisorio=False, indicador="UTM", fecha="2026-12-01"):
    return {"indicador": indicador, "fecha": fecha, "valor": valor, "fuente": "CMF", "provisorio": provisorio}


class TestCliente:
    def test_consulta_con_token_y_convierte(self, servidor):
        servidor.responder("/v1/indicadores/utm/", respuesta_servicio())
        cliente = ClienteIndicadores(servidor.url, "tok", limites=RAPIDO)
        pesos, respuesta = cliente.a_pesos(Monto(D("0.132"), "UTM"), date(2026, 12, 21), Redondeo.ARRIBA)
        assert pesos == D(9610) and not respuesta.respaldo
        ruta, cabeceras = servidor.pedidos[0]
        assert ruta == "/v1/indicadores/utm/?fecha=2026-12-21"
        assert cabeceras["Authorization"] == "Bearer tok"

    def test_clp_no_consulta(self, servidor):
        cliente = ClienteIndicadores(servidor.url, "tok", limites=RAPIDO)
        assert cliente.a_pesos(Monto(D(9500), "CLP"), date(2026, 12, 21), Redondeo.ARRIBA) == (D(9500), None)
        assert servidor.pedidos == []

    def test_cache_y_respaldo(self, servidor):
        cache = CacheMemoria()
        servidor.responder("/v1/indicadores/utm/", respuesta_servicio())
        cliente = ClienteIndicadores(servidor.url, "tok", cache=cache, limites=RAPIDO)
        cliente.en_fecha(Indicador.UTM, date(2026, 12, 21))
        cliente.en_fecha(Indicador.UTM, date(2026, 12, 21))
        assert len(servidor.pedidos) == 1  # la segunda vino de la caché
        # Vence la caché corta y el servicio se cae: se usa el último valor conocido, marcado.
        del cache.datos["maipu-indicadores:v1:UTM:2026-12-01"]
        servidor.responder("/v1/indicadores/utm/", {}, estado=503)
        respuesta = cliente.en_fecha(Indicador.UTM, date(2026, 12, 21))
        assert respuesta.respaldo and respuesta.valor.valor == D(72802)
        # Otro día del mismo mes comparte el respaldo de la UTM.
        assert cliente.en_fecha(Indicador.UTM, date(2026, 12, 28)).respaldo

    def test_404_sin_json_es_falla_y_usa_respaldo(self, servidor):
        cache = CacheMemoria()
        servidor.responder("/v1/indicadores/utm/", respuesta_servicio())
        cliente = ClienteIndicadores(servidor.url, "tok", cache=cache, limites=RAPIDO)
        cliente.en_fecha(Indicador.UTM, date(2026, 12, 21))
        del cache.datos["maipu-indicadores:v1:UTM:2026-12-01"]
        servidor.responder(
            "/v1/indicadores/utm/", b"<h1>Not Found</h1>", estado=404, cabeceras={"Content-Type": "text/html"}
        )
        assert cliente.en_fecha(Indicador.UTM, date(2026, 12, 21)).respaldo

    def test_sin_respaldo_falla(self, servidor):
        servidor.responder("/v1/indicadores/utm/", {}, estado=503)
        with pytest.raises(ErrorIndicadores, match="HTTP 503"):
            ClienteIndicadores(servidor.url, "tok", cache=CacheMemoria(), limites=RAPIDO).en_fecha(
                Indicador.UTM, date(2026, 12, 21)
            )

    def test_sin_valor_no_usa_respaldo(self, servidor):
        servidor.responder("/v1/indicadores/uf/", {"error": "no hay"}, estado=404)
        with pytest.raises(SinValor):
            ClienteIndicadores(servidor.url, "tok", limites=RAPIDO).en_fecha(Indicador.UF, date(1995, 1, 1))

    @pytest.mark.parametrize(
        "cuerpo",
        [
            respuesta_servicio(indicador="UF"),
            respuesta_servicio(valor="-1"),
            respuesta_servicio(valor="abc"),
            respuesta_servicio(provisorio="false"),
            {"indicador": "UTM"},
            ["no", "es", "objeto"],
        ],
    )
    def test_respuesta_inesperada(self, servidor, cuerpo):
        servidor.responder("/v1/indicadores/utm/", cuerpo)
        with pytest.raises(ErrorIndicadores, match="formato inesperado"):
            ClienteIndicadores(servidor.url, "tok", limites=RAPIDO).en_fecha(Indicador.UTM, date(2026, 12, 21))

    def test_configuracion(self):
        with pytest.raises(ValueError):
            ClienteIndicadores("ftp://x", "tok")
        with pytest.raises(ValueError):
            ClienteIndicadores("http://x", "")
        assert "tok" not in repr(ClienteIndicadores("http://x", "tok"))


def test_contrato_con_respuesta_real_de_la_cmf(servidor):
    """tests/muestras: respuesta real de la CMF (21-12-2026), guardada sin la key."""
    from pathlib import Path

    muestra = (Path(__file__).parent / "muestras" / "cmf-utm-2026-12.json").read_bytes()
    servidor.responder("/utm/2026/12", muestra)
    [valor] = fuente(servidor).valores(Indicador.UTM, 2026, 12)
    assert (valor.fecha, valor.valor, valor.fuente) == (date(2026, 12, 1), D(72802), "CMF")
