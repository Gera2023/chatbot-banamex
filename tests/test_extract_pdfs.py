from pathlib import Path

import pytest

from ingest.config import DIR_PDFS
from ingest.extract_pdfs import parsear_valor, procesar_pdf, rellenar_combinadas, separar_notas


def test_parsear_valor():
    assert parsear_valor("$500(4)") == (True, 500.0, "MXN", ["4"])
    assert parsear_valor("8.00 USD(2)") == (True, 8.0, "USD", ["2"])
    assert parsear_valor("$ 15 USD") == (True, 15.0, "USD", [])
    assert parsear_valor("Sin costo") == (True, 0.0, "MXN", [])
    assert parsear_valor("No Aplica") == (False, None, None, [])


def test_separar_notas():
    assert separar_notas("Administración renta (11)") == ("Administración renta", ["11"])


def test_celdas_combinadas():
    fila = ["X", "Mensual", "$70", None, None, "No aplica", None, None]
    valores, verticales = rellenar_combinadas(fila, [2, 3, 4, 5, 6, 7], [[2, 3, 4], [5, 6, 7]])
    assert [valores[c] for c in range(2, 8)] == ["$70"] * 3 + ["No aplica"] * 3
    assert not verticales
    # Combinación vertical: la celda vacía tiene valor a su derecha
    fila = ["X", "Por evento", "3.5 USD", None, "3.5 USD", "3.5 USD", None, "3.5 USD"]
    _, verticales = rellenar_combinadas(fila, [2, 3, 4, 5, 6, 7], [[2, 3, 4], [5, 6, 7]])
    assert verticales == {3, 6}
    # Una sola celda que abarca toda la fila
    fila = ["X", "Por evento", "$108", None, None, None, None, None]
    valores, _ = rellenar_combinadas(fila, [2, 3, 4, 5, 6, 7], [[2, 3, 4], [5, 6, 7]])
    assert set(valores.values()) == {"$108"}


def _pdf(clave: str) -> Path:
    for p in DIR_PDFS.glob("*.pdf"):
        if clave in p.name.lower():
            return p
    pytest.skip(f"No hay PDF '{clave}' en data/pdfs/")


def buscar(filas, **kw):
    return [f for f in filas if all(getattr(f, k) == v for k, v in kw.items())]


def test_switch():
    filas, _ = procesar_pdf(_pdf("switch"))
    assert {f.cuenta for f in filas} == {"switch"}
    spei = buscar(filas, concepto="Transferencia envío SPEI ventanilla")[0]
    assert (spei.monto, spei.moneda) == (108.0, "MXN")
    swift = buscar(filas, concepto="Transferencia envío internacional SWIFT ventanilla")[0]
    assert (swift.monto, swift.moneda, swift.seccion) == (15.0, "USD", "Orden de Pago Internacional")


def test_priority_y_micuenta():
    filas, frags = procesar_pdf(_pdf("priority"))
    pen = buscar(filas, cuenta="priority",
                 concepto="Penalización por no mantener el saldo promedio mínimo mensual requerido")
    assert len(pen) == 1 and pen[0].monto == 500.0 and pen[0].notas == ["4"]
    renta = buscar(filas, cuenta="micuenta", concepto="Administración renta")
    assert {(f.plan, f.monto) for f in renta} == {("Renta", 70.0), ("Saldo", None)}
    retiro = buscar(filas, cuenta="micuenta", plan="Saldo", modalidad="Chequera",
                    concepto="Retiro de efectivo cajero automático del extranjero")
    assert retiro[0].aplica is False  # celda combinada verticalmente con "No aplica"
    spei = buscar(filas, cuenta="micuenta", concepto="Transferencia envío SPEI ventanilla")
    assert {f.monto for f in spei} == {108.0}
    corresponsal = buscar(filas, cuenta="micuenta", concepto="Depósito de efectivo 7 eleven")
    assert corresponsal and corresponsal[0].notas == ["13"]
    assert all(f["url_origen"].startswith("https://www.banamex.com/") for f in frags)
