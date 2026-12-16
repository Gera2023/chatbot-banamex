"""Convierte la hoja del golden dataset a evals/golden_dataset.jsonl.

Solo se evalúan las preguntas de la categoría Cuentas (ids 5 y 7); las demás
están fuera del alcance de la POC y se filtran aquí.

Uso: python -m evals.preparar_dataset ruta/a/golden_dataset.xlsx
"""
import json
import sys
from pathlib import Path

import openpyxl

SALIDA = Path(__file__).resolve().parent / "golden_dataset.jsonl"

# Lo que se espera del agente en cada pregunta, además de la referencia.
ESPERADO = {
    5: {"cuenta_esperada": "todas", "intencion_esperada": "consulta", "turnos": None},
    # La 7 no dice qué cuenta: primero debe pedir aclaración y luego responder sobre MiCuenta.
    7: {
        "cuenta_esperada": "micuenta",
        "intencion_esperada": "consulta",
        "turnos": [
            {"mensaje": None, "intencion_esperada": "aclaracion"},
            {"mensaje": "MiCuenta", "intencion_esperada": "consulta"},
        ],
    },
}


def main(ruta: str) -> None:
    hoja = openpyxl.load_workbook(ruta, read_only=True).active
    filas = list(hoja.iter_rows(values_only=True))
    cabecera = [str(c).strip() for c in filas[0]]
    registros = []
    for fila in filas[1:]:
        r = dict(zip(cabecera, fila))
        if str(r.get("categoria", "")).strip().lower() != "cuentas":
            continue
        rid = int(r["id"])
        extra = ESPERADO.get(rid, {"cuenta_esperada": None, "intencion_esperada": "consulta", "turnos": None})
        registros.append({
            "id": rid,
            "categoria": r["categoria"],
            "pregunta": r["pregunta"],
            "comportamiento_esperado": r["comportamiento_esperado"],
            "respuesta_referencia": r["respuesta_referencia"],
            **extra,
        })
    with SALIDA.open("w", encoding="utf-8") as f:
        for reg in registros:
            f.write(json.dumps(reg, ensure_ascii=False) + "\n")
    print(f"{len(registros)} preguntas escritas en {SALIDA}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Uso: python -m evals.preparar_dataset ruta/al/archivo.xlsx")
    main(sys.argv[1])
