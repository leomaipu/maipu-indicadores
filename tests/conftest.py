"""Dobles de prueba: un servidor HTTP falso en 127.0.0.1 que imita a la CMF y al servicio."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

KEY_PRUEBA = "KEYDEPRUEBA0123456789abcdefSECRETA"  # gitleaks:allow (falsa, solo pruebas)
TOKEN_PRUEBA = "token-de-prueba-reservas-0123456789abcdef"


class ServidorFalso:
    """Responde según `rutas`: ruta sin query → (estado, cuerpo, segundos de espera, cabeceras)."""

    def __init__(self) -> None:
        self.rutas: dict[str, tuple] = {}
        self.pedidos: list[tuple[str, dict]] = []
        servidor = self

        class Manejador(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - nombre de http.server
                ruta = self.path.split("?", 1)[0]
                servidor.pedidos.append((self.path, dict(self.headers)))
                estado, cuerpo, espera, cabeceras = servidor.rutas.get(ruta, (404, b"{}", 0, {}))
                if isinstance(cuerpo, dict | list):
                    cuerpo = json.dumps(cuerpo).encode()
                    cabeceras = {"Content-Type": "application/json", **cabeceras}
                self.send_response(estado)
                for nombre, valor in cabeceras.items():
                    self.send_header(nombre, valor)
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                if espera:
                    # Gota a gota: cada pedazo llega antes del timeout por operación, pero el total no.
                    for byte in cuerpo:
                        time.sleep(espera)
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                else:
                    self.wfile.write(cuerpo)

            def log_message(self, *args):
                pass

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        self._hilo = threading.Thread(target=self._http.serve_forever, daemon=True)
        self._hilo.start()

    def responder(self, ruta: str, cuerpo, estado: int = 200, espera: float = 0, cabeceras: dict | None = None):
        self.rutas[ruta] = (estado, cuerpo, espera, cabeceras or {})

    def cerrar(self) -> None:
        self._http.shutdown()
        self._http.server_close()


@pytest.fixture
def servidor():
    falso = ServidorFalso()
    yield falso
    falso.cerrar()


def utm(*pares):
    """utm(("2026-12-01", "72.802"), ...) → cuerpo JSON como lo entrega la CMF."""
    return {"UTMs": [{"Valor": v, "Fecha": f} for f, v in pares]}


def uf(*pares):
    return {"UFs": [{"Valor": v, "Fecha": f} for f, v in pares]}


def dolar(*pares):
    return {"Dolares": [{"Valor": v, "Fecha": f} for f, v in pares]}
