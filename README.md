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
| Scraper de las páginas web con chunking por estructura (`ingest/scrape_pages.py`) | Listo, con pruebas |
| Flujo de n8n | Listo (`n8n/flujo_chat.sdk.ts`), falta conectar credenciales |
| Chat web en Next.js | Listo (`web/`), falta desplegar en Vercel |
| Evals (juez + RAGAS) | Listo (`evals/`), falta correrlas contra el flujo real |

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
   Descarga las tres páginas de las cuentas, crea las tablas si no existen (incluida la extensión `vector`), extrae las comisiones, genera los
   embeddings y carga todo. Puedes volver a ejecutarlo cuando cambie un PDF: reemplaza los datos de esa
   fuente sin duplicarlos y reutiliza los embeddings que no cambiaron.
   Para probar sin gastar en OpenAI: `python -m ingest.run_pipeline --sin-embeddings`.
6. **Verifica en Neon** (SQL Editor):
   ```sql
   SELECT cuenta, count(*) FROM comisiones GROUP BY cuenta;   -- switch 11, priority 24, micuenta 98
   SELECT concepto, plan, modalidad, monto FROM comisiones
   WHERE cuenta = 'micuenta' AND concepto = 'Administración renta';
   ```

### Scraper de las páginas

`python -m ingest.scrape_pages` descarga las tres páginas (respeta `robots.txt`, que permite las páginas
pero no los PDFs, y espera 2 s entre peticiones), toma solo `<main>` y lo divide según su estructura:
una sección por título, un fragmento por pregunta frecuente, contacto y notas legales. Omite botones,
pestañas y secciones de venta cruzada de otros productos. Resultado: `data/processed/fragmentos_web.json`.

Si el sitio bloquea la descarga automática, guarda cada página desde el navegador como `switch.html`,
`micuenta.html` y `priority.html` en una carpeta y ejecuta `python -m ingest.scrape_pages --desde-html CARPETA`.
Para correr el pipeline sin la parte web: `python -m ingest.run_pipeline --sin-web`.

Para revisar la extracción antes de cargar: `python -m ingest.extract_pdfs` genera
`data/processed/comisiones.json` y `data/processed/fragmentos_pdf.json`.

## Flujo de n8n

El flujo vive en n8n Cloud ("Chatbot Banamex - cuentas de débito (POC)"); `n8n/flujo_chat.sdk.ts` es su código fuente (n8n Workflow SDK).

1. Webhook `POST /webhook/chat-banamex` con `{ "session_id": "...", "mensaje": "..." }` (`"debug": true` devuelve también el contexto, para las evals).
2. Lee las últimas 8 vueltas de la sesión en `conversaciones` (memoria por `session_id`, el flujo no guarda estado).
3. `gpt-5.4-mini` clasifica intención (consulta, saludo, despedida, no_autorizada) y cuenta (switch, micuenta, priority, todas, ninguna).
4. Saludo, despedida y fuera de alcance responden texto fijo. Consulta sin cuenta clara pide aclarar y guarda `pregunta_pendiente`.
5. Consulta: embedding de la pregunta, búsqueda pgvector filtrada por cuenta y, si es de comisiones, filas de `comisiones`; `gpt-5.4` responde con la URL de origen.
6. Guarda el turno y responde `{ respuesta, fuentes, intencion, cuenta, session_id }`.

Para activarlo: en n8n crea las credenciales **Neon Postgres** (SSL require) y **OpenAI**, asígnalas a los nodos Postgres, "Embeber pregunta", "Modelo de ruteo" y "Modelo RAG", y publica el flujo. Los modelos se cambian en el nodo "Normalizar entrada".

Prueba rápida:

```bash
curl -X POST https://<tu-instancia>.app.n8n.cloud/webhook/chat-banamex \
  -H "Content-Type: application/json" \
  -d '{"session_id":"prueba-1","mensaje":"¿Qué necesito para abrir una cuenta Switch?"}'
```

## Chat web (Next.js)

En `web/`: una página con el texto "POC ChatBot" y el chat como popup abajo a la derecha. El navegador llama a `/api/chat`, que reenvía a n8n (la URL del webhook no se expone), limita a 20 mensajes por minuto por IP y oculta el contexto.

```bash
cd web
npm install
cp .env.example .env.local   # pon N8N_WEBHOOK_URL
npm run dev                  # http://localhost:3000
```

En Vercel: importa el repo, elige `web` como Root Directory y agrega la variable `N8N_WEBHOOK_URL`.

## Evals

Solo se evalúan las preguntas de Cuentas del golden dataset (ids 5 y 7). La 7 se evalúa en dos turnos: primero el agente debe pedir aclaración y después responder sobre MiCuenta.

```bash
pip install -r evals/requirements.txt
python -m evals.preparar_dataset "ruta/a/Hoja de cálculo en Caso práctico.xlsx"   # genera evals/golden_dataset.jsonl
python -m evals.correr_evals            # juez + RAGAS; --sin-ragas o --sin-db para saltarlos
```

Necesita en `.env`: `N8N_WEBHOOK_URL`, `ANTHROPIC_API_KEY` (juez Claude Opus 5.5, `MODELO_JUEZ`), `OPENAI_API_KEY` (embeddings de RAGAS) y, opcional, `DATABASE_URL` para guardar en `eval_runs`. El reporte queda en `evals/resultados/` con cada métrica contra los umbrales de `docs/requisitos.md` 10.4.

### Evaluar conversaciones reales (offline, por `session_id`)

`evals/evaluar_conversaciones.py` no vuelve a llamar al chatbot: lee de Neon lo que ya se contestó y lo califica.

```bash
python -m evals.evaluar_conversaciones --migrar                 # una sola vez: agrega columnas en Neon
python -m evals.evaluar_conversaciones b6f1c2d4-...             # una o varias sesiones
python -m evals.evaluar_conversaciones --ultimas 10             # las 10 sesiones más recientes
python -m evals.evaluar_conversaciones <id> --solo-exportar     # solo genera el JSONL
```

1. Exporta cada conversación a `evals/resultados/conversaciones_<corrida>.jsonl` (pregunta, respuesta,
   intención, cuenta, fuentes, contexto y latencia de cada turno).
2. Claude Opus 5.5 califica cada consulta contra el contexto que vio el modelo (exactitud, sin alucinación,
   URL, tono, si respondió lo que se preguntó) y la conversación completa (aclaración, cuenta correcta,
   guardrails y si resolvió la duda). Saludo, despedida y fuera de alcance se comparan con el texto fijo.
3. RAGAS calcula faithfulness y answer relevancy con el contexto guardado. Context precision y recall
   necesitan respuesta esperada: pásala con `--referencias refs.jsonl`
   (`{"session_id": "...", "turno": 2, "referencia": "..."}` por línea).
4. El reporte queda en `evals/resultados/conv_<corrida>.json` y en `eval_runs` con `tipo = 'conversacion'`
   (una fila por turno y otra con `turno` NULL para la conversación completa).

Opciones: `--sin-ragas`, `--sin-db`, `--desde-jsonl archivo.jsonl` (reevalúa un export sin leer Neon).
El flujo de n8n guarda `pregunta_completa`, `fuentes`, `contexto` y `latencia_ms` en cada turno del bot; las
conversaciones anteriores a ese cambio no tienen contexto, así que solo reciben la calificación de la
conversación completa. Para saber el `session_id` de tu conversación en el chat web: DevTools > Application > Session Storage > `poc-chatbot-session` (o usa `--ultimas`).

## Pruebas

```bash
pip install -r ingest/requirements.txt
python -m pytest tests
```
Las pruebas de extracción usan los PDFs de `data/pdfs/`; si no están, se omiten.
