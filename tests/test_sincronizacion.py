from datetime import date
from decimal import Decimal

from maipu_indicadores.cmf import SinDatosCMF
from maipu_indicadores.dominio import Indicador, ReglasValidacion, ValorIndicador
from maipu_indicadores.sincronizacion import anios_a_consultar, sincronizar

D = Decimal
REGLAS = ReglasValidacion(D(10000), D(1000000), D("0.10"))


class RepoMemoria:
    def __init__(self, *valores):
        self.valores = {(v.indicador, v.fecha): v for v in valores}

    def obtener(self, indicador, fecha):
        return self.valores.get((indicador, fecha))

    def anterior(self, indicador, fecha):
        previos = [v for (i, f), v in self.valores.items() if i is indicador and f < fecha]
        return max(previos, key=lambda v: v.fecha) if previos else None

    def hay_valores_del_anio(self, indicador, anio):
        return any(i is indicador and f.year == anio for i, f in self.valores)

    def guardar(self, valor):
        self.valores[(valor.indicador, valor.fecha)] = valor


class FuenteFalsa:
    nombre = "CMF"

    def __init__(self, por_anio):
        self.por_anio = por_anio
        self.consultas = []

    def valores(self, indicador, anio, mes=None):
        self.consultas.append((indicador, anio))
        if anio not in self.por_anio:
            raise SinDatosCMF("sin datos")
        return self.por_anio[anio]


def utm(fecha, v):
    return ValorIndicador(Indicador.UTM, fecha, D(v), "CMF")


def test_primera_carga_trae_el_anio_anterior_y_guarda_en_orden():
    fuente = FuenteFalsa({2025: [utm(date(2025, 12, 1), "69000")], 2026: [utm(date(2026, 12, 1), "72802")]})
    repo = RepoMemoria()
    resultado = sincronizar(Indicador.UTM, fuente, repo, REGLAS, date(2026, 12, 21))
    assert resultado.ok and resultado.guardados == 2
    # 2027 aún sin datos (404): se ignora sin error.
    assert fuente.consultas == [(Indicador.UTM, 2025), (Indicador.UTM, 2026), (Indicador.UTM, 2027)]


def test_corrida_normal_solo_el_anio_actual_y_sin_cambios():
    existente = utm(date(2026, 12, 1), "72802")
    repo = RepoMemoria(utm(date(2025, 12, 1), "69000"), existente)
    fuente = FuenteFalsa({2026: [existente]})
    resultado = sincronizar(Indicador.UTM, fuente, repo, REGLAS, date(2026, 12, 21))
    assert resultado.ok and resultado.sin_cambios == 1 and resultado.guardados == 0
    assert fuente.consultas == [(Indicador.UTM, 2026), (Indicador.UTM, 2027)]


def test_conflicto_no_sobrescribe():
    repo = RepoMemoria(utm(date(2025, 12, 1), "69000"), utm(date(2026, 12, 1), "72802"))
    fuente = FuenteFalsa({2026: [utm(date(2026, 12, 1), "72900")]})
    resultado = sincronizar(Indicador.UTM, fuente, repo, REGLAS, date(2026, 12, 21))
    assert not resultado.ok and "No se cambió" in resultado.conflictos[0]
    assert repo.obtener(Indicador.UTM, date(2026, 12, 1)).valor == D(72802)


def test_rechaza_salto_y_fecha_futura_sin_guardar():
    repo = RepoMemoria(utm(date(2025, 12, 1), "69000"), utm(date(2026, 11, 1), "72500"))
    fuente = FuenteFalsa({2026: [utm(date(2026, 12, 1), "95000"), utm(date(2027, 6, 1), "73000")]})
    resultado = sincronizar(Indicador.UTM, fuente, repo, REGLAS, date(2026, 12, 21))
    assert resultado.guardados == 0 and len(resultado.rechazos) == 2
    assert repo.obtener(Indicador.UTM, date(2026, 12, 1)) is None


def test_falla_del_anio_siguiente_no_impide_el_actual():
    class FuenteQueFallaEn2027(FuenteFalsa):
        def valores(self, indicador, anio, mes=None):
            if anio == 2027:
                raise TimeoutError("lenta")
            return super().valores(indicador, anio, mes)

    repo = RepoMemoria(utm(date(2025, 12, 1), "69000"))
    fuente = FuenteQueFallaEn2027({2026: [utm(date(2026, 12, 1), "72802")]})
    assert sincronizar(Indicador.UTM, fuente, repo, REGLAS, date(2026, 12, 21)).guardados == 1


def test_falla_del_anio_actual_se_propaga():
    import pytest

    class FuenteCaida(FuenteFalsa):
        def valores(self, indicador, anio, mes=None):
            raise TimeoutError("caída")

    with pytest.raises(TimeoutError):
        sincronizar(Indicador.UTM, FuenteCaida({}), RepoMemoria(), REGLAS, date(2026, 12, 21))


def test_en_diciembre_tambien_consulta_el_anio_siguiente():
    repo = RepoMemoria(ValorIndicador(Indicador.UF, date(2025, 12, 31), D("39000.00"), "CMF"))
    assert anios_a_consultar(Indicador.UF, date(2026, 12, 21), repo) == [2026, 2027]
    assert anios_a_consultar(Indicador.UF, date(2026, 11, 21), repo) == [2026]
    assert anios_a_consultar(Indicador.UTM, date(2026, 12, 21), RepoMemoria()) == [2025, 2026, 2027]
    assert anios_a_consultar(Indicador.UTM, date(2026, 6, 1), RepoMemoria()) == [2025, 2026]
