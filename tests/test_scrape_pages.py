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


HTML_AEM = """
<html><body><main>
<div class="aem-Grid"><!-- body carrusel: distintivo + textos + botones -->
  <div class="nido"><!-- IMPORTANT: reenviamos item -->
    <h2 class="bnmx-nido__title">Abre tu cuenta en la sucursal más cercana</h2>
    <p class="bnmx-contenedor__tab-title">No olvides llevar contigo:</p>
    <ul><li><p class="item-title">Identificación Oficial vigente (INE).</p><p>Original y vigente.</p></li>
        <li><p class="item-title">Monto mínimo de apertura: $1,000</p><p>O $0 si recibes tu nómina.</p></li></ul>
  </div>
  <div class="cmp-preguntas-frecuentes"><!-- acordeón -->
    <h4 class="cmp-preguntas-frecuentes__titulo">Preguntas frecuentes</h4>
    <div class="cmp-preguntas-frecuentes__item">
      <p class="cmp-preguntas-frecuentes__header"><button class="cmp-preguntas-frecuentes__boton">
        <span class="cmp-preguntas-frecuentes__pregunta">¿Qué es una cuenta de débito digital?</span><svg></svg></button></p>
      <div class="cmp-preguntas-frecuentes__panel"><div class="cmp-preguntas-frecuentes__respuesta"><p>Es una cuenta que abres en línea.</p></div></div>
    </div>
    <div class="cmp-preguntas-frecuentes__item">
      <p class="cmp-preguntas-frecuentes__header"><button class="cmp-preguntas-frecuentes__boton">
        <span class="cmp-preguntas-frecuentes__pregunta">¿Cómo la abro?</span></button></p>
      <div class="cmp-preguntas-frecuentes__panel"><div class="cmp-preguntas-frecuentes__respuesta">Desde la App con tu INE y CURP.</div></div>
    </div>
  </div>
</div>
</main></body></html>
"""


def test_comentarios_y_faq_en_boton():
    _, frags = fragmentar(HTML_AEM, "micuenta", "https://example.com/micuenta")
    secciones = [(f["seccion"], f.get("subseccion")) for f in frags]
    assert ("Abre tu cuenta en la sucursal más cercana", None) in secciones
    faqs = [f for f in frags if f["tipo_contenido"] == "faq"]
    assert [f["subseccion"] for f in faqs] == ["¿Qué es una cuenta de débito digital?", "¿Cómo la abro?"]
    assert "Desde la App con tu INE y CURP." in faqs[1]["texto"]
    req = next(f for f in frags if f["seccion"].startswith("Abre tu cuenta"))
    assert "Monto mínimo de apertura: $1,000. O $0 si recibes tu nómina." in req["texto"]
    assert all("reenviamos" not in f["texto"] for f in frags)


def test_legales_al_pie_y_lineas_largas():
    larga = " ".join(f"Oración número {i} de una nota legal sin marca." for i in range(80))
    html = f"""<html><body><main>
    <div class="cmp-preguntas-frecuentes__modulo-titulo">Contacto</div>
    <p>Llámanos al 55 2262 2570</p>
    <section class="cmp-legalesseo"><div class="cmp-legalesseo__text"><p>{larga}</p></div></section>
    </main></body></html>"""
    from ingest.scrape_pages import fragmentar, MAX_CHARS
    _, frags = fragmentar(html, "priority", "https://x")
    contacto = [f for f in frags if f["seccion"] == "Contacto"]
    legales = [f for f in frags if f["seccion"] == "Notas legales"]
    assert len(contacto) == 1 and "Oración" not in contacto[0]["texto"]
    assert len(legales) >= 2
    assert all(len(f["texto"]) <= MAX_CHARS + 100 for f in legales)
