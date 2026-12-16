"""Configuración de fuentes: cuentas, páginas web y PDFs de comisiones."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DIR_PDFS = RAIZ / "data" / "pdfs"
DIR_PROCESADOS = RAIZ / "data" / "processed"

CUENTAS = {
    "switch": {
        "nombre": "Switch Banamex",
        "marca": "Switch",
        "url": "https://www.banamex.com/personas/cuentas/cuenta-digital-switch",
    },
    "micuenta": {
        "nombre": "MiCuenta Banamex",
        "marca": "MiCuenta",
        "url": "https://www.banamex.com/personas/cuentas/micuenta-debito",
    },
    "priority": {
        "nombre": "Cuenta Priority Banamex",
        "marca": "Priority",
        "url": "https://www.banamex.com/personas/cuentas/cuenta-priority",
    },
}

# Cómo leer cada PDF. Se identifica por una palabra en el nombre del archivo,
# así el usuario puede colocarlo en data/pdfs/ con el nombre que traiga.
#
# "columnas" mapea el índice de columna de la tabla a (cuenta, plan, modalidad).
# Las columnas 0 y 1 son siempre concepto y periodicidad.
PDFS = [
    {
        "clave": "switch",
        "paginas": {
            1: {"columnas": {2: ("switch", None, None)}},
        },
    },
    {
        "clave": "priority",
        "paginas": {
            # Página 1: tabla multiproducto; solo la columna de Priority.
            1: {"columnas": {2: ("priority", None, None)}},
            # Página 2: MiCuenta, 2 planes x 3 modalidades.
            2: {
                "columnas": {
                    2: ("micuenta", "Renta", "Tarjeta"),
                    3: ("micuenta", "Renta", "Chequera"),
                    4: ("micuenta", "Renta", "Ambos"),
                    5: ("micuenta", "Saldo", "Tarjeta"),
                    6: ("micuenta", "Saldo", "Chequera"),
                    7: ("micuenta", "Saldo", "Ambos"),
                },
                # Grupos de columnas que comparten celdas combinadas horizontalmente.
                "grupos": [[2, 3, 4], [5, 6, 7]],
            },
            # Página 3: tabla común a todos los productos del anexo.
            3: {"columnas": {2: ("priority", None, None)}, "tambien": ["micuenta"]},
        },
    },
]
