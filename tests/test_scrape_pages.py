from pathlib import Path

from ingest.scrape_pages import fragmentar

HTML = (Path(__file__).parent / "fixtures" / "pagina_ejemplo.html").read_text(encoding="utf-8")


def frags():
    _, fs = fragmentar(HTML, "micuenta", "https://www.banamex.com/personas/cuentas/micuenta-debito")
    return fs


def test_ignora_fuera_de_main_y_botones():
    todo = "\n".join(f["texto"] for f in frags())
    assert "Menú que no debe aparecer" not in todo
    assert "Pie que no debe aparecer" not in todo
    assert "La quiero" not in todo and "Ver más" not in todo
    assert "Servicios digitales" not in todo  # etiquetas de pestañas


def test_excluye_venta_cruzada():
    assert not any("No debe aparecer" in f["texto"] for f in frags())


def test_secciones_y_subsecciones():
    fs = frags()
    saldo = [f for f in fs if f["subseccion"] == "En el Plan de Saldo:"][0]
    assert saldo["tipo_contenido"] == "comisiones"
    assert "$165 mensuales" in saldo["texto"]
    req = [f for f in fs if f["tipo_contenido"] == "requisitos"][0]
    assert "Monto mínimo de apertura: $1,000. Para cuenta de nómina: $0" in req["texto"]
    beneficio = [f for f in fs if f["seccion"] == "Checa todos los beneficios"][0]
    assert "Transferencias 24/7 (1): Envía y recibe" in beneficio["texto"]


def test_faq_una_por_pregunta():
    faq = [f for f in frags() if f["tipo_contenido"] == "faq"]
    assert [f["subseccion"] for f in faq] == [
        "¿Cuáles son los planes de comisiones?", "¿Cómo activo mi tarjeta?"]
    assert "Si recibes tu nómina no pagas comisión." in faq[0]["texto"]


def test_contacto_y_legales():
    fs = frags()
    assert "55 1226 2639" in [f for f in fs if f["tipo_contenido"] == "contacto"][0]["texto"]
    legales = [f for f in fs if f["tipo_contenido"] == "legales"][0]["texto"]
    assert "(1) Estas operaciones" in legales and "(5) El saldo integral" in legales


def test_metadatos():
    for f in frags():
        assert f["cuenta"] == "micuenta"
        assert f["url_origen"].startswith("https://www.banamex.com/")
        assert f["texto"].startswith("MiCuenta Banamex - ")
