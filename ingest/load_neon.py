"""Carga a Neon los datos extraídos (comisiones y fragmentos) con sus embeddings.

Cada fuente (PDF o página) se reemplaza completa dentro de una transacción, así
volver a ejecutar no duplica datos. Los embeddings de fragmentos que no cambiaron
(mismo hash) se reutilizan para no volver a pagarlos.

Uso: python -m ingest.load_neon [--sin-embeddings]
Requiere DATABASE_URL y, salvo --sin-embeddings, OPENAI_API_KEY.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import psycopg

from ingest.config import DIR_PROCESADOS

ESQUEMA = Path(__file__).with_name("schema.sql")


def cargar_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass


def embeddings(textos: list[str]) -> list[list[float]]:
    from openai import OpenAI

    modelo = os.environ.get("MODELO_EMBEDDINGS", "text-embedding-3-small")
    cliente = OpenAI()
    salida = []
    for i in range(0, len(textos), 100):
        r = cliente.embeddings.create(model=modelo, input=textos[i:i + 100])
        salida += [d.embedding for d in r.data]
    return salida


def vector_sql(v: list[float] | None) -> str | None:
    return None if v is None else "[" + ",".join(f"{x:.7f}" for x in v) + "]"


def leer(nombre: str) -> list[dict]:
    ruta = DIR_PROCESADOS / nombre
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else []


def agrupar_por_fuente(comisiones: list[dict], fragmentos: list[dict]) -> dict[str, dict]:
    fuentes: dict[str, dict] = {}
    for c in comisiones:
        f = fuentes.setdefault(c["pdf_origen"], {"tipo": "pdf", "comisiones": [], "fragmentos": []})
        f["comisiones"].append(c)
        f["fecha_documento"] = c.get("fecha_documento")
    for fr in fragmentos:
        tipo = "web" if fr["fuente"].startswith("http") else "pdf"
        f = fuentes.setdefault(fr["fuente"], {"tipo": tipo, "comisiones": [], "fragmentos": []})
        f["fragmentos"].append(fr)
        if tipo == "web":
            f["url"] = fr["url_origen"]
            f["titulo"] = fr.get("titulo")
    return fuentes


def cargar(conn: psycopg.Connection, con_embeddings: bool = True) -> dict[str, int]:
    conn.execute(ESQUEMA.read_text(encoding="utf-8"))
    fuentes = agrupar_por_fuente(
        leer("comisiones.json"), leer("fragmentos_pdf.json") + leer("fragmentos_web.json"))

    existentes = {
        h: e for h, e in conn.execute(
            "SELECT hash, embedding::text FROM fragmentos WHERE embedding IS NOT NULL")
    }
    totales = {"fuentes": 0, "comisiones": 0, "fragmentos": 0, "embeddings_nuevos": 0}

    for fuente, datos in fuentes.items():
        frags = datos["fragmentos"]
        faltan = [f for f in frags if f["hash"] not in existentes]
        if con_embeddings and faltan:
            for f, v in zip(faltan, embeddings([f["texto"] for f in faltan])):
                existentes[f["hash"]] = vector_sql(v)
            totales["embeddings_nuevos"] += len(faltan)

        contenido = json.dumps([datos["comisiones"], [f["hash"] for f in frags]], sort_keys=True)
        with conn.transaction():
            conn.execute("DELETE FROM paginas WHERE fuente = %s", (fuente,))
            pagina_id = conn.execute(
                """INSERT INTO paginas (fuente, tipo, url, titulo, fecha_documento, hash_contenido)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (fuente, datos["tipo"], datos.get("url"), datos.get("titulo"),
                 datos.get("fecha_documento"), hashlib.sha256(contenido.encode()).hexdigest()),
            ).fetchone()[0]
            for orden, f in enumerate(frags):
                conn.execute(
                    """INSERT INTO fragmentos (pagina_id, cuenta, seccion, subseccion, tipo_contenido,
                           orden, texto, url_origen, hash, embedding)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
                       ON CONFLICT (hash) DO NOTHING""",
                    (pagina_id, f["cuenta"], f["seccion"], f["subseccion"], f["tipo_contenido"],
                     orden, f["texto"], f["url_origen"], f["hash"], existentes.get(f["hash"])),
                )
            for c in datos["comisiones"]:
                conn.execute(
                    """INSERT INTO comisiones (pagina_id, cuenta, plan, modalidad, seccion, subseccion,
                           concepto, periodicidad, aplica, monto, moneda, valor_original, notas,
                           condiciones, pagina_pdf, url_origen, fecha_documento)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (pagina_id, c["cuenta"], c["plan"], c["modalidad"], c["seccion"], c["subseccion"],
                     c["concepto"], c["periodicidad"], c["aplica"], c["monto"], c["moneda"],
                     c["valor_original"], c["notas"], c["condiciones"], c["pagina"],
                     c["url_origen"], c["fecha_documento"]),
                )
        totales["fuentes"] += 1
        totales["comisiones"] += len(datos["comisiones"])
        totales["fragmentos"] += len(frags)
    return totales


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sin-embeddings", action="store_true",
                        help="Carga sin generar embeddings (útil para probar sin API key)")
    args = parser.parse_args(argv)
    cargar_env()
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("Falta DATABASE_URL (cadena de conexión de Neon). Revisa .env.example.")
        return 1
    with psycopg.connect(url) as conn:
        totales = cargar(conn, con_embeddings=not args.sin_embeddings)
    print("Carga completa:", totales)
    return 0


if __name__ == "__main__":
    sys.exit(main())
