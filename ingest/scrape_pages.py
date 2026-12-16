"""Scraper de las páginas públicas de las tres cuentas con chunking por estructura.

Descarga cada página (respetando robots.txt y con pausa entre peticiones), toma solo
el contenido de <main> y lo divide en fragmentos según la estructura del sitio:
títulos de sección, preguntas frecuentes y notas legales.

Salida: data/processed/fragmentos_web.json

Uso:
  python -m ingest.scrape_pages                  # descarga del sitio
  python -m ingest.scrape_pages --desde-html DIR # usa HTML guardados (switch.html, micuenta.html, priority.html)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib import robotparser

import requests
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from ingest.config import CUENTAS, DIR_PROCESADOS

AGENTE = "Mozilla/5.0 (POC-Chatbot; scraper educativo)"
PAUSA_SEG = 2
MAX_CHARS = 1500

# Elementos que no aportan contenido.
QUITAR_TAGS = ["script", "style", "noscript", "svg", "img", "picture", "iframe", "form", "button"]
QUITAR_CLASES = re.compile(r"cmp-button__text|cmp-barra-fija|ver-mas-texto|cmp-badge|bnmx-tabs__label")
# Títulos de sección: encabezados o clases de título del sitio.
CLASE_TITULO = re.compile(r"(__title|__titulo|__nominal)$")
CLASE_NO_TITULO = re.compile(r"cardTitle|item-title|cmp-card__title|tab-title|containerTitle|hero-page__title")
CLASE_PREGUNTA = re.compile(r"cmp-preguntas-frecuentes__pregunta$")
CLASE_CONTACTO = re.compile(r"cmp-preguntas-frecuentes__modulo-titulo$")
# Bloque de notas legales al pie de la página (no siempre trae marcas "(1)").
CLASE_LEGALES = re.compile(r"^cmp-legalesseo$")
# Subtítulos dentro de una sección (p. ej. "En el Plan de Saldo:", "Si eres extranjero").
CLASE_SUBTITULO = re.compile(r"benefitsmodule__titulo-principal$|contenedor__seccion-subtitle$")
# Título corto de un elemento de lista, que se une con su descripción.
CLASE_ITEM_TITULO = re.compile(r"^item-(title|subtitle)$|cardTitle$|cmp-card__title$")
RE_NOTA_LEGAL = re.compile(r"^(\(\d{1,2}\)|\*{1,2}\s)")
# Secciones de venta cruzada de otros productos: fuera de alcance.
SECCIONES_EXCLUIDAS = (
    "descubre otras opciones", "solicita la tarjeta de crédito", "disfruta un mundo de beneficios",
)
BLOQUES = {"p", "li", "td", "th", "dd", "dt", "h5", "h6"}


def clases(tag: Tag) -> list[str]:
    return tag.get("class") or []


def coincide(tag: Tag, patron: re.Pattern) -> bool:
    return any(patron.search(c) for c in clases(tag))


def es_titulo(tag: Tag) -> bool:
    if coincide(tag, CLASE_NO_TITULO) or coincide(tag, CLASE_PREGUNTA):
        return False
    return tag.name in ("h1", "h2", "h3", "h4") or coincide(tag, CLASE_TITULO)


def texto(tag: Tag) -> str:
    return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()


def texto_propio(tag: Tag) -> str:
    return " ".join(s.strip() for s in tag.children
                    if isinstance(s, NavigableString) and not isinstance(s, Comment)).strip()


def es_hoja(tag: Tag) -> bool:
    """Un bloque de texto que no contiene otros bloques ni elementos estructurales."""
    for d in tag.find_all(True):
        if d.name in BLOQUES or d.name in ("div", "ul", "ol"):
            return False
        if any(p.search(c) for c in clases(d) for p in (CLASE_ITEM_TITULO, CLASE_PREGUNTA)):
            return False
    return True


def tipo_de(titulo: str) -> str:
    t = titulo.lower()
    if "pregunta" in t:
        return "faq"
    if any(k in t for k in ("comisi", "costos", "manejo de cuenta")):
        return "comisiones"
    if any(k in t for k in ("solicita", "abre", "obtén", "obten", "requisit", "sucursal más cercana")):
        return "requisitos"
    if any(k in t for k in ("beneficio", "disfruta", "premio", "promoc", "protegid", "experiencia")):
        return "beneficios"
    return "general"


class Chunker:
    """Recorre <main> en orden y arma secciones a partir de su estructura."""

    def __init__(self) -> None:
        self.secciones: list[dict] = []
        self.actual: dict | None = None
        self.excluida = False
        self.prefijo: str | None = None

    def nueva(self, seccion: str, tipo: str, subseccion: str | None = None) -> None:
        self.actual = {"seccion": seccion, "subseccion": subseccion, "tipo": tipo, "lineas": []}
        self.secciones.append(self.actual)

    def soltar_prefijo(self) -> None:
        if self.prefijo:
            prefijo, self.prefijo = self.prefijo, None
            self.agregar(prefijo)

    def agregar(self, linea: str) -> None:
        if self.excluida:
            self.prefijo = None
            return
        if len(linea) < 3:
            return
        if self.prefijo:
            sep = ". " if ":" in self.prefijo else ": "
            linea, self.prefijo = f"{self.prefijo.rstrip('.')}{sep}{linea}", None
        if RE_NOTA_LEGAL.match(linea) and (self.actual is None or self.actual["tipo"] != "legales"):
            self.nueva("Notas legales", "legales")
        if self.actual is None:
            self.nueva("Información general", "general")
        if not self.actual["lineas"] or self.actual["lineas"][-1] != linea:
            self.actual["lineas"].append(linea)

    def recorrer(self, nodo: Tag) -> None:
        for hijo in nodo.children:
            if not isinstance(hijo, Tag):
                continue
            if es_titulo(hijo):
                self.soltar_prefijo()
                titulo = texto(hijo)
                if not titulo:
                    continue
                self.excluida = any(k in titulo.lower() for k in SECCIONES_EXCLUIDAS)
                faq = "pregunta" in titulo.lower()
                self.nueva("Preguntas frecuentes" if faq else titulo, tipo_de(titulo))
            elif coincide(hijo, CLASE_SUBTITULO):
                self.soltar_prefijo()
                if self.actual and not self.excluida:
                    self.nueva(self.actual["seccion"], self.actual["tipo"], subseccion=texto(hijo))
            elif coincide(hijo, CLASE_ITEM_TITULO):
                self.soltar_prefijo()
                self.prefijo = texto(hijo) or None
            elif coincide(hijo, CLASE_PREGUNTA):
                self.soltar_prefijo()
                self.excluida = False
                self.nueva("Preguntas frecuentes", "faq", subseccion=texto(hijo))
            elif coincide(hijo, CLASE_LEGALES):
                self.soltar_prefijo()
                self.excluida = False
                self.nueva("Notas legales", "legales")
                self.recorrer(hijo)
            elif coincide(hijo, CLASE_CONTACTO):
                self.soltar_prefijo()
                self.excluida = False
                self.nueva("Contacto", "contacto")
            elif (hijo.name in BLOQUES or texto_propio(hijo)) and es_hoja(hijo) and \
                    hijo.name not in ("b", "strong", "sup", "a", "i", "em"):
                self.agregar(texto(hijo))
            elif texto_propio(hijo) and hijo.name not in ("b", "strong", "sup", "a", "i", "em"):
                self.agregar(texto(hijo))
            elif hijo.name in ("b", "strong", "a") and texto(hijo):
                self.agregar(texto(hijo))
            else:
                self.recorrer(hijo)


def partir_linea(linea: str, limite: int = MAX_CHARS) -> list[str]:
    """Parte una línea más larga que el límite en trozos que terminan en fin de oración."""
    if len(linea) <= limite:
        return [linea]
    trozos, actual = [], ""
    for oracion in re.split(r"(?<=[.;])\s+", linea):
        if actual and len(actual) + len(oracion) + 1 > limite:
            trozos.append(actual)
            actual = ""
        actual = f"{actual} {oracion}".strip()
    if actual:
        trozos.append(actual)
    return trozos


def dividir(lineas: list[str], limite: int = MAX_CHARS) -> list[list[str]]:
    partes, actual, tam = [], [], 0
    for linea in (t for l in lineas for t in partir_linea(l, limite)):
        if actual and tam + len(linea) > limite:
            partes.append(actual)
            actual, tam = [], 0
        actual.append(linea)
        tam += len(linea) + 1
    if actual:
        partes.append(actual)
    return partes


def fragmentar(html: str, cuenta: str, url: str) -> tuple[str, list[dict]]:
    soup = BeautifulSoup(html, "html.parser")
    titulo_pagina = soup.title.get_text(strip=True) if soup.title else CUENTAS[cuenta]["nombre"]
    main = soup.find("main") or soup.body or soup
    # El sitio (AEM) trae cientos de comentarios HTML; si se quedan, cuentan como texto propio
    # de los contenedores y secciones enteras terminan en una sola línea.
    for c in main.find_all(string=lambda t: isinstance(t, Comment)):
        c.extract()
    # Las preguntas frecuentes viven dentro de un <button> (acordeón): se conserva su texto.
    for b in main.find_all("button"):
        if b.find(class_=CLASE_PREGUNTA):
            b.unwrap()
    for t in main.find_all(QUITAR_TAGS):
        t.decompose()
    for t in main.find_all(class_=QUITAR_CLASES):
        t.decompose()

    chunker = Chunker()
    chunker.recorrer(main)
    chunker.soltar_prefijo()
    nombre = CUENTAS[cuenta]["nombre"]
    fragmentos = []
    for sec in chunker.secciones:
        if not sec["lineas"]:
            continue
        for parte in dividir(sec["lineas"]):
            encabezado = f"{nombre} - {sec['seccion']}"
            if sec["subseccion"]:
                encabezado += f" - {sec['subseccion']}"
            cuerpo = encabezado + "\n" + "\n".join(parte)
            fragmentos.append({
                "cuenta": cuenta, "seccion": sec["seccion"], "subseccion": sec["subseccion"],
                "tipo_contenido": sec["tipo"], "texto": cuerpo, "url_origen": url,
                "fuente": url, "titulo": titulo_pagina,
                "hash": hashlib.sha256(f"{cuenta}|{cuerpo}".encode()).hexdigest(),
            })
    return titulo_pagina, fragmentos


def permitido(url: str) -> bool:
    rp = robotparser.RobotFileParser()
    rp.set_url("https://www.banamex.com/robots.txt")
    try:
        rp.read()
    except OSError:
        return True
    return rp.can_fetch(AGENTE, url)


def descargar(url: str) -> str:
    r = requests.get(url, headers={"User-Agent": AGENTE, "Accept-Language": "es-MX"}, timeout=30)
    r.raise_for_status()
    return r.text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desde-html", type=Path,
                        help="Carpeta con switch.html, micuenta.html y priority.html ya guardados")
    parser.add_argument("--guardar-html", type=Path,
                        help="Guarda el HTML descargado en esta carpeta (para revisar o repetir sin red)")
    args = parser.parse_args(argv)

    todos = []
    for i, (cuenta, info) in enumerate(CUENTAS.items()):
        url = info["url"]
        if args.desde_html:
            ruta = args.desde_html / f"{cuenta}.html"
            if not ruta.exists():
                print(f"  ! Falta {ruta}, se omite {info['nombre']}")
                continue
            html = ruta.read_text(encoding="utf-8")
        else:
            if not permitido(url):
                print(f"  ! robots.txt no permite {url}, se omite")
                continue
            if i:
                time.sleep(PAUSA_SEG)
            try:
                html = descargar(url)
            except requests.RequestException as e:
                print(f"  ! No se pudo descargar {url}: {e}")
                continue
            if args.guardar_html:
                args.guardar_html.mkdir(parents=True, exist_ok=True)
                (args.guardar_html / f"{cuenta}.html").write_text(html, encoding="utf-8")
        _, frags = fragmentar(html, cuenta, url)
        print(f"  {info['nombre']}: {len(frags)} fragmentos")
        todos += frags

    if not todos:
        print("No se obtuvo contenido de ninguna página.")
        return 1
    DIR_PROCESADOS.mkdir(parents=True, exist_ok=True)
    (DIR_PROCESADOS / "fragmentos_web.json").write_text(
        json.dumps(todos, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
