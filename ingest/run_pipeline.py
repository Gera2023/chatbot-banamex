"""Pipeline de ingesta completo: scraper web + extracción de PDFs -> carga en Neon.

Uso: python -m ingest.run_pipeline [--sin-embeddings] [--sin-web]
"""
import sys

from ingest import extract_pdfs, load_neon, scrape_pages


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    sin_web = "--sin-web" in argv
    if sin_web:
        argv.remove("--sin-web")
    if not sin_web:
        print("1/3 Descargando y fragmentando las páginas de las cuentas ...")
        if scrape_pages.main([]) != 0:
            print("  ! Falló el scraper; se continúa con los PDFs (usa --sin-web para omitirlo).")
    print("2/3 Extrayendo tablas de comisiones de data/pdfs/ ...")
    if extract_pdfs.main() != 0:
        return 1
    print("3/3 Cargando en Neon ...")
    return load_neon.main(argv)


if __name__ == "__main__":
    sys.exit(main())
