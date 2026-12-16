"""Pipeline de ingesta completo: extracción de PDFs -> carga en Neon.

Uso: python -m ingest.run_pipeline [--sin-embeddings]
(El scraper de las páginas web se agregará como etapa previa a la carga.)
"""
import sys

from ingest import extract_pdfs, load_neon


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    print("1/2 Extrayendo tablas de comisiones de data/pdfs/ ...")
    if extract_pdfs.main() != 0:
        return 1
    print("2/2 Cargando en Neon ...")
    return load_neon.main(argv)


if __name__ == "__main__":
    sys.exit(main())
