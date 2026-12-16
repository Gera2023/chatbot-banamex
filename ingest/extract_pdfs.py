"""Extrae las tablas de comisiones de los PDFs (capa de texto, sin OCR).

Salida: data/processed/comisiones.json con una fila por (cuenta, plan, modalidad, concepto)
y data/processed/fragmentos_pdf.json con fragmentos de texto por sección para el RAG.

Uso: python -m ingest.extract_pdfs
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pdfplumber

from ingest.config import CUENTAS, DIR_PDFS, DIR_PROCESADOS, PDFS

RE_NOTA_FINAL = re.compile(r"\s*\((\d{1,2})\)")
RE_NOTA_DEF = re.compile(r"^\s*(\d{1,2})\)\s+(.*)")
RE_FECHA = re.compile(r"(\d{1,2})-+([A-Za-zé]+)-+(\d{4})")
CORTES_NOTA = (
    "IMPORTANTE", "El folleto", "Las tarifas", "PARA FINES", "OR-", "Productos de Captación",
    "Banco Nacional", "COMISION", "Pág.", "NOTAS", "Costos en Moneda", "indique.",
    "Los conceptos marcados", "El monto de las Comisiones", "El producto de MiCuenta", "PRIORITY es",
)
ENCABEZADOS = {"concepto", "concepto de comisión"}
PALABRAS_SUBSECCION = ("comisionista", "financiera para el bienestar")


@dataclass
class Comision:
    cuenta: str
    plan: str | None
    modalidad: str | None
    seccion: str | None
    subseccion: str | None
    concepto: str
    periodicidad: str
    aplica: bool
    monto: float | None
    moneda: str | None
    valor_original: str
    notas: list[str] = field(default_factory=list)
    condiciones: str = ""
    pdf_origen: str = ""
    pagina: int = 0
    url_origen: str = ""
    fecha_documento: str | None = None


def limpiar(texto: str | None) -> str:
    if not texto:
        return ""
    texto = texto.replace("\n", " ")
    texto = re.sub(r"Automático\s*del", "Automático del", texto)
    texto = re.sub(r"automático\s*del", "automático del", texto)
    return re.sub(r"\s+", " ", texto).strip()


def separar_notas(texto: str) -> tuple[str, list[str]]:
    """'Administración renta (11)' -> ('Administración renta', ['11'])."""
    notas = RE_NOTA_FINAL.findall(texto)
    return RE_NOTA_FINAL.sub("", texto).strip(), notas


def parsear_valor(valor: str) -> tuple[bool, float | None, str | None, list[str]]:
    """Convierte '$500(4)', '8.00 USD(2)', 'Sin costo', 'No aplica' en datos."""
    texto, notas = separar_notas(limpiar(valor))
    bajo = texto.lower()
    if bajo.startswith("no aplica"):
        return False, None, None, notas
    if bajo.startswith("sin costo"):
        return True, 0.0, "MXN", notas
    moneda = "USD" if "usd" in bajo else "MXN"
    numero = re.search(r"\d[\d,]*(?:\.\d+)?", texto)
    monto = float(numero.group().replace(",", "")) if numero else None
    return True, monto, moneda, notas


def leer_notas(paginas_texto: list[str]) -> dict[str, str]:
    """Busca las definiciones '1) ...' de las secciones NOTAS."""
    notas: dict[str, str] = {}
    actual = None
    for texto in paginas_texto:
        for linea in texto.splitlines():
            m = RE_NOTA_DEF.match(linea)
            if m:
                actual = m.group(1)
                notas[actual] = m.group(2).strip()
            elif actual and linea.strip().startswith(CORTES_NOTA):
                actual = None
            elif actual and linea.strip():
                notas[actual] += " " + linea.strip()
    return notas


def leer_importante(paginas_texto: list[str]) -> list[str]:
    """Bloques 'IMPORTANTE' (beneficios y exenciones), uno por aparición, sin duplicados."""
    bloques, actual = [], None
    for texto in paginas_texto:
        for linea in texto.splitlines():
            s = linea.strip()
            if s == "IMPORTANTE":
                actual = []
            elif actual is not None and (s.startswith(CORTES_NOTA) or RE_NOTA_DEF.match(s)):
                bloques.append(" ".join(actual))
                actual = None
            elif actual is not None and s:
                actual.append(s)
        if actual:
            bloques.append(" ".join(actual))
            actual = None
    vistos, unicos = set(), []
    for b in bloques:
        if b and b not in vistos:
            vistos.add(b)
            unicos.append(b)
    return unicos


def fecha_documento(paginas_texto: list[str]) -> str | None:
    for texto in reversed(paginas_texto):
        m = RE_FECHA.search(texto)
        if m:
            return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def es_encabezado(fila: list) -> bool:
    concepto = limpiar(fila[0]).lower()
    return separar_notas(concepto)[0] in ENCABEZADOS or concepto.startswith("banco nacional")


def rellenar_combinadas(
    fila: list, columnas: list[int], grupos: list[list[int]]
) -> tuple[dict[int, str | None], set[int]]:
    """Resuelve celdas combinadas.

    - Si solo la primera columna tiene valor, la celda abarca todo el ancho.
    - Si una celda es None y las siguientes de su grupo también, es combinación
      horizontal: hereda el valor de la izquierda.
    - Si hay valores a su derecha, es combinación vertical: se devuelve en el
      conjunto `verticales` para tomar el valor de la fila anterior.
    """
    valores = {c: (fila[c] if c < len(fila) else None) for c in columnas}
    verticales: set[int] = set()
    if valores[columnas[0]] is not None and all(valores[c] is None for c in columnas[1:]):
        return {c: valores[columnas[0]] for c in columnas}, verticales
    for grupo in grupos or [columnas]:
        for i, c in enumerate(grupo):
            if valores.get(c) is None:
                derecha = [valores.get(d) for d in grupo[i + 1:]]
                if all(v is None for v in derecha) and i > 0:
                    valores[c] = valores[grupo[i - 1]]
                elif not all(v is None for v in derecha):
                    verticales.add(c)
    return valores, verticales


def procesar_pdf(ruta: Path) -> tuple[list[Comision], list[dict]]:
    spec = next((p for p in PDFS if p["clave"] in ruta.name.lower()), None)
    if spec is None:
        print(f"  ! {ruta.name}: no coincide con ninguna configuración, se omite")
        return [], []

    with pdfplumber.open(ruta) as pdf:
        textos = [p.extract_text() or "" for p in pdf.pages]
        notas = leer_notas(textos)
        fecha = fecha_documento(textos)
        filas: list[Comision] = []
        for num_pagina, conf in spec["paginas"].items():
            pagina = pdf.pages[num_pagina - 1]
            columnas = sorted(conf["columnas"])
            seccion, subseccion = "Comisiones generales", None
            notas_seccion: list[str] = []
            previo_encabezado = False
            for tabla in pagina.extract_tables():
                anterior: dict[int, str | None] = {}
                for fila in tabla:
                    concepto_bruto = limpiar(fila[0])
                    periodicidad = limpiar(fila[1]) if len(fila) > 1 else ""
                    if not concepto_bruto or es_encabezado(fila):
                        continue
                    valores, verticales = rellenar_combinadas(fila, columnas, conf.get("grupos", []))
                    hay_valor = any(
                        v and limpiar(v).lower() not in ("monto", "importe") for v in valores.values()
                    )
                    if not periodicidad or periodicidad.lower() == "periodicidad" or not hay_valor:
                        if len(concepto_bruto) > 90 and not periodicidad:
                            continue  # aviso dentro de la tabla, ya está en el texto
                        nombre, notas_encabezado = separar_notas(concepto_bruto)
                        nombre = re.sub(r"^Concepto de Comisión\s*", "", nombre)
                        anterior = {}
                        if nombre.lower().startswith(PALABRAS_SUBSECCION) or previo_encabezado:
                            subseccion = nombre
                            notas_seccion = notas_seccion + notas_encabezado
                        else:
                            seccion, subseccion = nombre, None
                            notas_seccion = notas_encabezado
                        previo_encabezado = True
                        continue
                    previo_encabezado = False
                    concepto, notas_concepto = separar_notas(concepto_bruto)
                    for col in columnas:
                        valor = valores.get(col)
                        if valor is None and col in verticales:
                            valor = anterior.get(col)  # combinación vertical
                        if valor is None:
                            continue
                        aplica, monto, moneda, notas_valor = parsear_valor(valor)
                        ids = list(dict.fromkeys(notas_seccion + notas_concepto + notas_valor))
                        cuenta, plan, modalidad = conf["columnas"][col]
                        for c in [cuenta] + conf.get("tambien", []):
                            filas.append(Comision(
                                cuenta=c, plan=plan, modalidad=modalidad, seccion=seccion,
                                subseccion=subseccion, concepto=concepto,
                                periodicidad=periodicidad.capitalize(), aplica=aplica, monto=monto,
                                moneda=moneda, valor_original=limpiar(valor), notas=ids,
                                condiciones=" ".join(notas.get(n, "") for n in ids).strip(),
                                pdf_origen=ruta.name, pagina=num_pagina,
                                url_origen=CUENTAS[c]["url"], fecha_documento=fecha,
                            ))
                    anterior = {c: valores.get(c) or anterior.get(c) for c in columnas}

    cuentas = sorted({f.cuenta for f in filas})
    fragmentos = fragmentos_de_comisiones(filas, ruta.name, fecha, notas)
    for bloque in leer_importante(textos):
        for c in cuentas:
            otras = [v["marca"] for k, v in CUENTAS.items() if k != c]
            if any(o in bloque for o in otras) and CUENTAS[c]["marca"] not in bloque:
                continue  # el bloque habla de otra cuenta
            fragmentos.append(nuevo_fragmento(c, "Información importante", None, "beneficios",
                                              bloque, ruta.name))
    return filas, fragmentos


def nuevo_fragmento(cuenta, seccion, subseccion, tipo, texto, pdf) -> dict:
    return {
        "cuenta": cuenta, "seccion": seccion, "subseccion": subseccion,
        "tipo_contenido": tipo, "texto": texto, "url_origen": CUENTAS[cuenta]["url"],
        "fuente": pdf, "hash": hashlib.sha256(f"{cuenta}|{texto}".encode()).hexdigest(),
    }


def valor_texto(f: Comision) -> str:
    if not f.aplica:
        return "no aplica"
    if f.monto == 0:
        return "sin costo"
    return f"${f.monto:,.2f} {f.moneda}"


def describir(items: list[Comision]) -> list[str]:
    """Una línea por concepto; si hay planes/modalidades, se agrupan en la misma línea."""
    por_concepto: dict[str, list[Comision]] = {}
    for f in items:
        por_concepto.setdefault(f.concepto, []).append(f)
    lineas = []
    for concepto, fs in por_concepto.items():
        notas = sorted({n for f in fs for n in f.notas}, key=int)
        ref = f" (ver nota {', '.join(notas)})" if notas else ""
        if fs[0].plan:
            partes = "; ".join(f"Plan {f.plan} {f.modalidad}: {valor_texto(f)}" for f in fs)
        else:
            partes = valor_texto(fs[0])
        lineas.append(f"- {concepto} ({fs[0].periodicidad.lower()}): {partes}{ref}.")
    return lineas


def fragmentos_de_comisiones(filas: list[Comision], pdf: str, fecha: str | None,
                             notas: dict[str, str]) -> list[dict]:
    """Chunking por estructura: un fragmento por cuenta y sección de la tabla."""
    grupos: dict[tuple, list[Comision]] = {}
    for f in filas:
        grupos.setdefault((f.cuenta, f.seccion), []).append(f)
    salida = []
    for (cuenta, seccion), items in grupos.items():
        cabecera = (f"Comisiones de {CUENTAS[cuenta]['nombre']} - {seccion}. "
                    f"Montos sin IVA. Documento vigente al {fecha}.")
        texto = cabecera + "\n" + "\n".join(describir(items))
        ids = sorted({n for i in items for n in i.notas}, key=int)
        if ids:
            texto += "\nNotas:\n" + "\n".join(f"({n}) {notas.get(n, '')}" for n in ids)
        salida.append(nuevo_fragmento(cuenta, seccion, None, "comisiones", texto, pdf))
    return salida


def main(dir_pdfs: Path = DIR_PDFS, dir_salida: Path = DIR_PROCESADOS) -> int:
    pdfs = sorted(dir_pdfs.glob("*.pdf"))
    if not pdfs:
        print(f"No hay PDFs en {dir_pdfs}. Colócalos ahí y vuelve a ejecutar.")
        return 1
    todas, fragmentos = [], []
    for ruta in pdfs:
        filas, frags = procesar_pdf(ruta)
        print(f"  {ruta.name}: {len(filas)} comisiones, {len(frags)} fragmentos")
        todas += filas
        fragmentos += frags
    dir_salida.mkdir(parents=True, exist_ok=True)
    (dir_salida / "comisiones.json").write_text(
        json.dumps([asdict(f) for f in todas], ensure_ascii=False, indent=1), encoding="utf-8")
    (dir_salida / "fragmentos_pdf.json").write_text(
        json.dumps(fragmentos, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
