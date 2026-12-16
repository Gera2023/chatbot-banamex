# POC ChatBot – Cuentas de débito Banamex

Prueba de concepto de un chatbot que responde dudas sobre **Switch Banamex**, **MiCuenta Banamex** y
**Cuenta Priority Banamex**. Los requisitos completos están en [docs/requisitos.md](docs/requisitos.md).

> Demo no oficial. No está afiliada a Banamex y la información puede no estar actualizada.

## Arquitectura

```
PDFs (manual) + Scraper web  -->  Neon (Postgres + pgvector)
                                          ^
Chat web (Next.js en Vercel) --> Webhook n8n Cloud --> GPT-5.4 mini (ruteo) / GPT-5.4 (RAG)
```

## Estado

| Etapa | Estado |
|-------|--------|
| Esquema de Neon (`ingest/schema.sql`) | Listo |
| Extracción de comisiones de PDFs (`ingest/extract_pdfs.py`) | Listo, con pruebas |
| Carga a Neon con embeddings (`ingest/load_neon.py`) | Listo |
| Scraper de las páginas web | Pendiente |
| Flujo de n8n | Pendiente |
| Chat web en Next.js | Pendiente |
| Evals (juez + RAGAS) | Pendiente |

## Cómo subir los PDFs a Neon

Los PDFs **no se suben como archivos** a Neon. El pipeline lee sus tablas y guarda en Neon los datos ya
estructurados (tabla `comisiones`) y fragmentos de texto con embeddings (tabla `fragmentos`).

1. **Crea la base en Neon.** En [console.neon.tech](https://console.neon.tech) crea un proyecto, entra a
   *Connect* y copia la cadena de conexión **directa** (la que no dice `-pooler`).
2. **Configura las variables.** Copia `.env.example` a `.env` y pega `DATABASE_URL` y `OPENAI_API_KEY`.
3. **Instala las dependencias** (Python 3.10 o superior):
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # En Windows: .venv\Scripts\activate
   pip install -r ingest/requirements.txt
   ```
4. **Coloca los PDFs** en `data/pdfs/`. Se reconocen por su nombre: debe contener `switch` o `priority`
   (por ejemplo `Anexo-de-Comisiones-Switch.pdf` y `Cuenta_Priority.pdf`). No se suben al repositorio.
5. **Ejecuta el pipeline:**
   ```bash
   python -m ingest.run_pipeline
   ```
   Crea las tablas si no existen (incluida la extensión `vector`), extrae las comisiones, genera los
   embeddings y carga todo. Puedes volver a ejecutarlo cuando cambie un PDF: reemplaza los datos de esa
   fuente sin duplicarlos y reutiliza los embeddings que no cambiaron.
   Para probar sin gastar en OpenAI: `python -m ingest.run_pipeline --sin-embeddings`.
6. **Verifica en Neon** (SQL Editor):
   ```sql
   SELECT cuenta, count(*) FROM comisiones GROUP BY cuenta;   -- switch 11, priority 24, micuenta 98
   SELECT concepto, plan, modalidad, monto FROM comisiones
   WHERE cuenta = 'micuenta' AND concepto = 'Administración renta';
   ```

Para revisar la extracción antes de cargar: `python -m ingest.extract_pdfs` genera
`data/processed/comisiones.json` y `data/processed/fragmentos_pdf.json`.

## Pruebas

```bash
pip install -r ingest/requirements.txt
python -m pytest tests
```
Las pruebas de extracción usan los PDFs de `data/pdfs/`; si no están, se omiten.
