from datetime import date
from decimal import Decimal

import pytest

from maipu_indicadores.dominio import (
    Indicador,
    Monto,
    Redondeo,
    ReglasValidacion,
    ValorIndicador,
    a_pesos,
    elegir_vigente,
    es_provisorio,
    fecha_objetivo,
    indicador_desde_texto,
    validar,
)
from maipu_indicadores.numeros import NumeroInvalido, leer_numero_chileno

D = Decimal


class TestNumeroChileno:
    @pytest.mark.parametrize(
        ("texto", "decimales", "esperado"),
        [
            ("72.802", 0, D("72802")),
            ("72802", 0, D("72802")),
            ("68.647,00", 0, D("68647")),
            ("39.123,45", 2, D("39123.45")),
            ("948,12", 2, D("948.12")),
            ("1.000.000", 0, D("1000000")),
            (" 505,7 ", 2, D("505.7")),
        ],
    )
    def test_acepta(self, texto, decimales, esperado):
        assert leer_numero_chileno(texto, decimales) == esperado

    @pytest.mark.parametrize(
        ("texto", "decimales"),
        [
            ("72,802.00", 2),  # formato inglés
            ("1.23.456", 0),  # grupos mal formados
            ("-72.802", 0),
            ("72 802", 0),
            ("", 0),
            ("39.123,45", 0),  # más decimales de los permitidos
            ("1e5", 0),
            ("NaN", 0),
        ],
    )
    def test_rechaza(self, texto, decimales):
        with pytest.raises(NumeroInvalido):
            leer_numero_chileno(texto, decimales)

    def test_rechaza_no_texto_y_no_repite_el_valor(self):
        with pytest.raises(NumeroInvalido, match="no viene como texto"):
            leer_numero_chileno(72802.0, 0)
        with pytest.raises(NumeroInvalido) as error:
            leer_numero_chileno("SECRETO-123", 0)
        assert "SECRETO" not in str(error.value)


def valor(ind, fecha, v, provisorio=False):
    return ValorIndicador(ind, fecha, D(v), "CMF", provisorio)


class TestDominio:
    def test_indicador_desde_texto(self):
        assert indicador_desde_texto(" utm ") is Indicador.UTM
        assert indicador_desde_texto("dolar") is Indicador.USD
        with pytest.raises(ValueError):
            indicador_desde_texto("ipc")

    def test_valor_exige_decimal_y_utm_dia_1(self):
        with pytest.raises(TypeError):
            ValorIndicador(Indicador.UTM, date(2026, 12, 1), 72802, "CMF")
        with pytest.raises(ValueError):
            ValorIndicador(Indicador.UTM, date(2026, 12, 2), D(72802), "CMF")
        assert ValorIndicador(Indicador.UF, date(2026, 12, 2), D("39000.12"), "CMF").fecha.day == 2

    def test_monto(self):
        assert Monto(D("0.132"), "UTM").indicador is Indicador.UTM
        assert Monto(D(9500), "CLP").indicador is None
        for cantidad, unidad in [(D(-1), "UTM"), (D("NaN"), "UTM"), (D(1), "EUR")]:
            with pytest.raises(ValueError):
                Monto(cantidad, unidad)
        with pytest.raises(ValueError):
            Monto(1.5, "UTM")

    def test_fecha_objetivo_y_provisorio(self):
        assert fecha_objetivo(Indicador.UTM, date(2027, 1, 15)) == date(2027, 1, 1)
        assert fecha_objetivo(Indicador.UF, date(2027, 1, 15)) == date(2027, 1, 15)
        assert es_provisorio(Indicador.UTM, date(2027, 1, 15), date(2026, 12, 1))
        assert not es_provisorio(Indicador.UTM, date(2027, 1, 15), date(2027, 1, 1))
        # Dólar: viernes vale para el lunes; dos semanas atrás no.
        assert not es_provisorio(Indicador.USD, date(2026, 12, 21), date(2026, 12, 18))
        assert es_provisorio(Indicador.USD, date(2026, 12, 21), date(2026, 12, 7))

    def test_elegir_vigente(self):
        valores = [valor(Indicador.UTM, date(2026, 11, 1), "72500"), valor(Indicador.UTM, date(2026, 12, 1), "72802")]
        diciembre = elegir_vigente(Indicador.UTM, date(2026, 12, 21), valores)
        assert diciembre.valor == D(72802) and not diciembre.provisorio
        # Enero aún no publicado: el de diciembre, marcado provisorio (nunca inventado).
        enero = elegir_vigente(Indicador.UTM, date(2027, 1, 10), valores)
        assert enero.valor == D(72802) and enero.provisorio
        assert elegir_vigente(Indicador.UTM, date(2026, 1, 1), valores) is None
        assert elegir_vigente(Indicador.UF, date(2026, 12, 1), valores) is None

    @pytest.mark.parametrize(
        ("redondeo", "esperado"),
        [
            (Redondeo.ARRIBA, D(9610)),
            (Redondeo.ABAJO, D(9609)),
            (Redondeo.CERCANO, D(9610)),
            (Redondeo.NINGUNO, D("9609.864")),
        ],
    )
    def test_a_pesos_consulta_veterinaria(self, redondeo, esperado):
        # Consulta de la Ordenanza: 0,132 UTM × 72.802 (dic. 2026) = 9.609,864
        diciembre = valor(Indicador.UTM, date(2026, 12, 1), "72802")
        assert a_pesos(Monto(D("0.132"), "UTM"), diciembre, redondeo) == esperado

    def test_a_pesos_redondeo_arriba_con_valor_exacto_no_sube(self):
        diciembre = valor(Indicador.UTM, date(2026, 12, 1), "72802")
        assert a_pesos(Monto(D(1), "UTM"), diciembre, Redondeo.ARRIBA) == D(72802)

    def test_a_pesos_clp_y_errores(self):
        assert a_pesos(Monto(D("9500.4"), "CLP"), None, Redondeo.ARRIBA) == D(9501)
        uf = valor(Indicador.UF, date(2026, 12, 1), "39000.00")
        with pytest.raises(ValueError):
            a_pesos(Monto(D(1), "UTM"), uf, Redondeo.ARRIBA)
        with pytest.raises(ValueError):
            a_pesos(Monto(D(1), "UTM"), None, Redondeo.ARRIBA)
        assert a_pesos(Monto(D("0.02"), "UF"), uf, Redondeo.ARRIBA) == D(780)

    def test_validar(self):
        reglas = ReglasValidacion(D(10000), D(1000000), D("0.10"))
        anterior = valor(Indicador.UTM, date(2026, 11, 1), "72500")
        assert validar(valor(Indicador.UTM, date(2026, 12, 1), "72802"), anterior, reglas) == []
        assert validar(valor(Indicador.UTM, date(2026, 12, 1), "72802"), None, reglas) == []
        assert "fuera del rango" in validar(valor(Indicador.UTM, date(2026, 12, 1), "728"), anterior, reglas)[0]
        assert "cambia" in validar(valor(Indicador.UTM, date(2026, 12, 1), "90000"), anterior, reglas)[0]
        assert "decimales" in validar(valor(Indicador.UTM, date(2026, 12, 1), "72802.5"), anterior, reglas)[0]
