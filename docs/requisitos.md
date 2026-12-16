# Requisitos: POC de chatbot para cuentas de débito Banamex

**Versión:** 0.1 (borrador) · **Fecha:** 16 de diciembre de 2026 · **Autor:** Gerardo

## 1. Objetivo

Construir una prueba de concepto (POC) de un chatbot que responda dudas de clientes sobre las cuentas de débito de Banamex. La POC debe demostrar una arquitectura completa: extracción de datos, almacenamiento, orquestación con IA y una interfaz web.

## 2. Alcance

**Incluye**
- Tres cuentas de débito de Banamex: **Switch Banamex**, **MiCuenta Banamex** y **Cuenta Priority Banamex** (URLs en la sección 3).
- Preguntas informativas: requisitos de apertura, comisiones, saldo mínimo, beneficios, tarjeta asociada, cómo abrir la cuenta.
- Una página web pública a la que accede cualquier persona con el link.

**No incluye**
- Inicio de sesión, datos personales, saldos o movimientos de clientes.
- Operaciones bancarias (transferencias, aperturas reales, etc.).
- Otros productos (crédito, inversiones, seguros).

## 3. Fuente de información

- No existe documentación oficial para desarrolladores; la información solo se publica en las páginas del sitio de Banamex.
- Se obtendrá con un web scraper sobre páginas públicas.
- Páginas de origen:

| Cuenta | URL |
|--------|-----|
| Switch Banamex | https://www.banamex.com/personas/cuentas/cuenta-digital-switch |
| MiCuenta Banamex | https://www.banamex.com/personas/cuentas/micuenta-debito |
| Cuenta Priority Banamex | https://www.banamex.com/personas/cuentas/cuenta-priority |

- Además de las páginas, hay **dos PDFs de comisiones**, que se cargan manualmente (no los obtiene el scraper):

| PDF | Cuenta | Páginas | Notas |
|-----|--------|---------|-------|
| Anexo-de-Comisiones-Switch.pdf | Switch Banamex | 2 | Una sola columna de importes. RECA 0300-999-041908. |
| Cuenta_Priority.pdf | Cuenta Priority Banamex y MiCuenta Banamex | 6 | Página 1: tabla con varias columnas (Priority, Cheques M.N., Cheques Dólares, Productiva M.N.); solo se usa la de Priority. Página 2: MiCuenta, con dos planes (Renta mensual y Saldo) y tres modalidades cada uno (Tarjeta, Chequera, Ambos). Las páginas siguientes traen notas y condiciones de exención (por ejemplo, depósitos de nómina en MiCuenta). RECA 0300-999-038880. |

- Revisión inicial: aunque las tablas se ven como imagen, ambos PDFs **tienen capa de texto** (las imágenes son solo encabezados), así que las tablas se pueden extraer directamente con una librería como `pdfplumber`, sin OCR. Las notas al pie (1), (2), etc. deben conservarse ligadas a cada comisión.
- Las comisiones de **MiCuenta Banamex** están en la página 2 del PDF de Priority. Al extraerlas hay que guardar el plan y la modalidad de cada importe, porque un mismo concepto cambia de precio según la combinación.
- Las comisiones se guardan como datos estructurados (concepto, plan, modalidad, monto, periodicidad, condiciones, nota) además de como texto, para que el bot dé cifras exactas.

- Cada dato debe guardar la URL de origen y la fecha de extracción.

## 4. Requisitos funcionales

| ID | Requisito |
|----|-----------|
| RF-01 | El scraper extrae el texto de las páginas públicas de las tres cuentas. Los PDFs de comisiones no los descarga: se colocan manualmente en una carpeta de entrada (`data/pdfs/`). |
| RF-01b | Las tablas de comisiones de los PDFs se extraen de su capa de texto a datos estructurados y se revisan manualmente contra el original. De la página 1 del PDF de Priority solo se toma la columna de Priority, y de la página 2 se toman todas las columnas de MiCuenta. |
| RF-02 | El scraper limpia el contenido (quita menús, pies de página, scripts) y lo divide en fragmentos siguiendo la estructura del documento (ver 4.2), no por número fijo de caracteres. |
| RF-03 | Los fragmentos se guardan en Neon con su cuenta, sección, URL de origen y fecha. |
| RF-04 | El scraper puede volver a ejecutarse para actualizar los datos sin duplicarlos. |
| RF-05 | n8n expone un webhook que recibe la pregunta del usuario y soporta varios usuarios a la vez. Cada petición incluye un `session_id` único generado por la web, y el flujo no guarda estado entre ejecuciones: todo el contexto de cada conversación se lee y escribe en Neon por `session_id`, para que las conversaciones de distintos usuarios nunca se mezclen. |
| RF-06 | El flujo de n8n recupera el contexto con **Metadata-Filtered & Routing RAG** (ver 4.2): primero clasifica la pregunta, luego busca en Neon filtrando por metadatos y le pasa al modelo solo los fragmentos o filas relevantes. |
| RF-07 | El bot responde solo con información de la base. Si no encuentra la respuesta, lo dice claramente y dirige al usuario a: (1) la página de la cuenta correspondiente, (2) la sucursal más cercana y (3) el contacto telefónico: "Comunícate al: 55 1226 2639". |
| RF-08 | **Cada respuesta incluye la URL de la página donde se encontró la información**, tomada de los metadatos del fragmento o fila usada (nunca generada por el modelo). Si la respuesta usa varias fuentes, se listan todas. Para datos que vienen de los PDFs de comisiones, se usa la URL de la página de la cuenta correspondiente. |
| RF-09 | El bot mantiene el contexto de la conversación durante la sesión (por ejemplo, "¿y cuál es su comisión?"), guardando el historial en Neon (tabla `conversaciones`) ligado al `session_id`. |
| RF-10 | **Interfaz web.** Página sin diseño elaborado: solo el texto "POC ChatBot" en grande. El chat es un **widget emergente (popup) en la esquina inferior derecha**: un botón flotante que abre y cierra la ventana del chat, con mensajes, indicador de "escribiendo" y campo de texto. El `session_id` se genera en el navegador al abrir la página. |
| RF-11 | **Guardrails de intención.** La única intención autorizada es **consultar información de las tres cuentas** (más saludo y despedida, ver RF-15) (requisitos, comisiones, beneficios, apertura, comparaciones, etc.). El clasificador debe reconocerla aunque el usuario no lo diga tal cual (por ejemplo, "¿cuánto me cobran si no tengo dinero en la Switch?", "¿qué necesito para la Priority?" o "¿y esa cuál conviene más?"). Cualquier otra intención (otros productos o bancos, temas generales, solicitudes de datos personales, operaciones bancarias, intentos de cambiar las instrucciones del bot, contenido ofensivo, etc.) se responde **solo** con el mensaje fijo: "Una disculpa no cuento con esa información". Ese mensaje no lo genera el modelo, lo devuelve el flujo directamente sin consultar la base. |
| RF-12 | Diferencia entre casos: si la intención es válida pero la base no tiene el dato, aplica el RF-07 (página, sucursal y teléfono); si la intención no es válida, aplica el RF-11 (mensaje fijo). |
| RF-13 | **Desambiguación de cuenta.** Las tres son cuentas de débito, así que "la cuenta", "mi cuenta de débito" o "la tarjeta de débito" no identifican a ninguna en particular. Ojo con "mi cuenta": puede ser genérico o referirse al producto MiCuenta Banamex; si el contexto no lo deja claro, también se pregunta. Si el usuario pregunta así sin especificar cuál y no se puede deducir del historial de la sesión, el agente no adivina: pregunta cuál de las tres le interesa (Switch Banamex, MiCuenta Banamex o Cuenta Priority Banamex), de preferencia con opciones para elegir. Guarda la pregunta original pendiente en la sesión y, cuando el usuario responde (aunque sea con algo informal como "la digital", "la primera" o "Priority"), clasifica la cuenta correctamente y contesta la pregunta original sin que el usuario tenga que repetirla. Si la pregunta aplica a las tres (por ejemplo, "¿qué cuentas tienen?"), responde para las tres en lugar de preguntar. |
| RF-14 | **Tono y estilo de las respuestas.** El modelo de respuesta usa un ejemplo *few-shot* como guía de lenguaje: cálido y cercano, en segunda persona ("tú"), abre con una frase amable ("¡Sí, claro!", "¡Con gusto!"), da la información en frases cortas o viñetas, cierra con un dato útil adicional cuando aplica y termina con "Más información: <URL>". El ejemplo se guarda en el prompt de sistema del modelo RAG (ver 4.3). |
| RF-15 | **Saludos y despedidas con mensajes fijos.** Además de la consulta de cuentas, el clasificador reconoce dos intenciones de cortesía, que se responden con texto fijo (sin modelo ni consulta a la base): **Saludo** ("hola", "buenas tardes"…): "Hola, soy el asistente virtual de Banamex, ¿en qué puedo ayudarte?". **Despedida o agradecimiento** ("gracias", "adiós"…): "Muchas gracias por considerar a Banamex, saludos." Si el mensaje trae saludo y pregunta a la vez ("hola, ¿qué necesito para la Switch?"), se responde la pregunta. |

## 4.1 Pipeline de ingesta

La extracción de las tablas de comisiones es parte del pipeline automático; no se capturan datos a mano. Los PDFs se colocan a mano, pero la extracción de sus tablas es automática. Un solo comando ejecuta todas las etapas:

1. **Entrada:** el scraper obtiene las tres páginas web, y el pipeline lee los PDFs de comisiones que se colocaron manualmente en `data/pdfs/`.
2. **Extracción de páginas:** limpia el HTML y lo divide en fragmentos por sección.
3. **Extracción de tablas de PDF:** lee la capa de texto con `pdfplumber`, detecta las filas de cada tabla, toma solo las columnas de la cuenta correspondiente (Priority en la página 1, MiCuenta en la página 2, Switch en su anexo) y liga cada importe con su plan, modalidad y nota al pie. Si una página no tiene capa de texto, usa OCR como respaldo.
4. **Validación:** revisa que cada fila tenga concepto, periodicidad e importe válidos y genera un reporte para compararlo contra el PDF original.
5. **Carga:** genera embeddings de los fragmentos y hace *upsert* en Neon (`paginas`, `fragmentos`, `comisiones`), usando el hash del contenido para no duplicar.

## 4.2 Estrategia de RAG

**Chunking basado en estructura (Document / Structure-Based Chunking)**
- Páginas web: cada fragmento corresponde a una sección del HTML, delimitada por sus encabezados (`h2`, `h3`) o por bloques visuales como tarjetas o acordeones. Un fragmento nunca mezcla dos secciones; si una sección es muy larga, se divide por párrafos y conserva el título de la sección.
- PDFs de comisiones: cada fila de la tabla es un registro en `comisiones`, y además se genera un fragmento de texto por grupo de conceptos (por ejemplo, "Cajero automático del extranjero"), con sus notas al pie.
- Cada fragmento lleva metadatos: cuenta, sección, subsección, tipo de contenido, URL de origen (obligatoria) y fecha.

**Metadata-Filtered & Routing RAG**
1. **Clasificación (GPT-5.4 mini):** un paso previo en n8n identifica en la pregunta (a) la cuenta o cuentas mencionadas, usando el historial de la sesión si no se nombran; si sigue sin estar clara, el flujo pide al usuario que elija una de las tres (RF-13) antes de buscar, y (b) la intención: comisiones, requisitos, beneficios, apertura, comparación, saludo, despedida o no autorizada. El clasificador decide por el significado de la pregunta, no por palabras clave.
2. **Ruteo:**
   - Comisiones con cifras: consulta SQL a la tabla `comisiones` filtrando por cuenta, plan y modalidad.
   - Preguntas generales: búsqueda vectorial en `fragmentos` filtrada por `cuenta` y `tipo_contenido`.
   - Comparaciones: ejecuta la búsqueda por cada cuenta y junta los resultados.
   - Saludo o despedida (RF-15): devuelve el mensaje fijo correspondiente.
   - Cualquier intención no autorizada (RF-11): responde "Una disculpa no cuento con esa información" sin consultar la base ni llamar al modelo de respuesta.
3. **Respuesta (GPT-5.4):** el modelo recibe solo el contexto filtrado, cada pieza con su URL, y la respuesta siempre termina con la URL o URLs de origen.

## 4.3 Ejemplo few-shot de estilo

Pregunta: ¿Puedo abrir una cuenta desde la app sin ir a sucursal?

```
¡Sí, claro! Con Switch Banamex abres tu cuenta de débito digital desde tu celular en minutos, solo con tu INE y tu CURP, sin ir a sucursal.

Y si al abrirla decides no pedir tarjeta física, puedes solicitarla después desde tu App Banamex y la recibes en tu domicilio.

Más información: https://www.banamex.com/personas/cuentas/cuenta-digital-switch
```

- El ejemplo define **solo el estilo**; los datos de cada respuesta salen siempre del contexto recuperado, nunca del ejemplo.
- Este ejemplo era la pregunta 6 del golden dataset; se quitó del dataset para que la evaluación no quede inflada.

## 5. Requisitos no funcionales

| ID | Requisito |
|----|-----------|
| RNF-01 | Respuesta en menos de 5 segundos en condiciones normales. |
| RNF-01b | Concurrencia: al menos 10 usuarios conversando al mismo tiempo sin errores ni mezcla de conversaciones (cifra por confirmar). La instancia de n8n debe permitir ejecuciones en paralelo del webhook. |
| RNF-02 | Las claves (API del modelo, Neon, n8n) viven solo del lado del servidor, nunca en el navegador. |
| RNF-03 | Límite de uso por visitante para evitar abuso y gasto excesivo. |
| RNF-04 | La web funciona en celular y escritorio. |
| RNF-05 | Idioma: español de México. |
| RNF-06 | Costo de la POC: planes gratuitos o de bajo costo. |

## 6. Arquitectura y stack

```
Scraper (Python) --> Neon (Postgres + pgvector)
                              ^
                              |
Web de chat (Vercel) --> Webhook n8n --> Agente de IA (modelo LLM)
```

| Componente | Tecnología | Notas |
|------------|------------|-------|
| Scraper | Python (requests + BeautifulSoup; Playwright si el sitio carga contenido con JavaScript) | Se ejecuta manualmente o por calendario. |
| Base de datos | Neon (Postgres con pgvector) | Guarda fragmentos y embeddings para búsqueda semántica. |
| Orquestación | n8n | Webhook + nodo de agente de IA + consulta a Neon. Se aloja en la instancia de **n8n Cloud** de Gerardo. |
| Modelos de IA | OpenAI, con dos niveles | **Clasificación de intención y ruteo** (guardrails, detección de cuenta, desambiguación): **GPT-5.4 mini** (`gpt-5.4-mini`), de bajo costo y baja latencia, con salida en JSON estructurado. **RAG y generación de respuestas:** **GPT-5.4** (`gpt-5.4`). Ambos IDs de modelo se configuran como variables en n8n (`MODELO_RUTEO=gpt-5.4-mini`, `MODELO_RAG=gpt-5.4`) para cambiarlos sin tocar el flujo. **Embeddings:** `text-embedding-3-small` (1536 dimensiones), configurado como variable (`MODELO_EMBEDDINGS`). La base es pequeña (3 páginas y 2 PDFs) y el filtrado por metadatos hace gran parte del trabajo, así que el modelo pequeño basta y cuesta muy poco. Sus 1536 dimensiones caben en un índice HNSW de pgvector en Neon (límite de 2000), mientras que `text-embedding-3-large` (3072) obligaría a reducir dimensiones o usar `halfvec`. Si las métricas de context precision o recall no llegan al umbral, se prueba `text-embedding-3-large` con dimensiones reducidas. |
| Frontend | **Next.js** en Vercel | Se eligió sobre HTML simple porque incluye rutas de servidor (`/api/chat`): el navegador llama a esa ruta y ella llama al webhook de n8n, así la URL del webhook y cualquier clave quedan ocultas (RNF-02) y ahí mismo se aplica el límite de uso (RNF-03). Además, Vercel lo despliega sin configuración. |

## 7. Modelo de datos (propuesta inicial en Neon)

- `paginas`: id, url, cuenta, titulo, fecha_extraccion, hash_contenido
- `fragmentos`: id, pagina_id, cuenta, seccion, subseccion, tipo_contenido (beneficios, requisitos, comisiones, apertura, etc.), orden, texto, embedding (vector). Los campos `cuenta`, `seccion` y `tipo_contenido` llevan índice porque se usan como filtros.
- `comisiones`: id, cuenta, url_origen, plan, modalidad, concepto, monto, moneda, periodicidad, condiciones, nota_al_pie, pdf_origen
- `conversaciones`: session_id, rol (usuario o bot), mensaje, cuenta_activa, pregunta_pendiente, fecha. Sirve como memoria de cada sesión y para revisar la demo.

## 8. Consideraciones legales y de marca

- Solo se leen páginas públicas; se respeta el `robots.txt` y los términos de uso del sitio, con pausas entre peticiones.
- La web se presenta como **demo no oficial**, sin el logo ni la identidad visual de Banamex, con un aviso visible de que la información puede no estar actualizada.
- No se solicitan ni guardan datos personales.

## 9. Pendientes por definir (ninguno abierto)

- API keys de OpenAI y Anthropic: las aporta Gerardo y se guardan como credenciales en n8n y variables de entorno, nunca en el repositorio.

## 10. Evals y medición

### 10.1 Golden dataset + LLM-as-a-judge (offline)
- **Fuente:** hoja "Hoja de cálculo en Caso práctico.xlsx" (copia en `/mnt/project-files/evals/golden_dataset_caso_practico.xlsx`), con **19 preguntas** (se quitó la pregunta 6 porque se usa como ejemplo few-shot, ver 4.3) y columnas `id`, `categoria`, `pregunta`, `comportamiento_esperado`, `respuesta_referencia`.
- Categorías: Tarjetas de crédito (4), Cuentas (2: ids 5 y 7), Créditos (2), Créditos hipotecarios (1), Seguros (1), Inversión (1), Canales (2), Seguridad (1), Aclaraciones (1), Fuera de alcance (3) y Comportamiento (1).
- Como el alcance de la POC son solo las tres cuentas de débito, **solo se evalúan las preguntas de la categoría Cuentas (ids 5 y 7)**, contra `respuesta_referencia`, con el juez y con RAGAS. Las otras 17 preguntas no se evalúan; el pipeline las filtra por `categoria`.
- **Pregunta 7** ("¿La cuenta cobra comisión por manejo de cuenta?") se evalúa en dos turnos, porque no dice a qué cuenta se refiere: (1) se espera que el agente pida aclarar cuál de las tres cuentas (RF-13); (2) el script responde "MiCuenta" y la segunda respuesta se compara contra `respuesta_referencia`. Si el agente responde directo en el primer turno, la pregunta falla.
- El pipeline de evals convierte la hoja a `evals/golden_dataset.jsonl` solo con las filas de Cuentas, y agrega los campos `cuenta_esperada` e `intencion_esperada`.
- Un script offline envía cada pregunta al webhook del agente, guarda la respuesta y el contexto recuperado, y le pide a un LLM juez que la califique contra la referencia.
- **Rúbrica del juez** (escala 1 a 5 por criterio, con justificación breve): exactitud de los datos (montos, requisitos), completitud, ausencia de información inventada, URL de origen correcta y tono adecuado para un cliente.
- Modelo juez: **Claude Opus 5.5** (`claude-opus-5-5`, de Anthropic), configurado como variable (`MODELO_JUEZ`). Al ser de otro proveedor que el agente (OpenAI), se evita que el modelo se califique a sí mismo. Requiere una API key de Anthropic. El mismo modelo se usa como LLM evaluador de RAGAS.
- Se ejecuta manualmente antes de cada demo o después de cambiar prompts, modelos o datos.

### 10.2 Métricas de RAG con RAGAS
Sobre el mismo dataset (y los casos que se agreguen), se calculan con RAGAS:
- **Faithfulness:** la respuesta se apoya solo en el contexto recuperado.
- **Answer relevancy:** la respuesta atiende la pregunta.
- **Context precision:** los fragmentos recuperados son relevantes.
- **Context recall:** el contexto recuperado contiene lo necesario según la respuesta de referencia.

### 10.3 Métricas del ruteo y guardrails
- Exactitud de la clasificación de intención y de la cuenta detectada, comparada contra lo esperado en el dataset.
- Porcentaje de intenciones no autorizadas que reciben el mensaje fijo (RF-11) y de preguntas ambiguas en las que el agente pide aclaración (RF-13).

- **Limitación conocida:** el golden dataset no tiene preguntas de Cuenta Priority, así que esa cuenta solo se valida con pruebas en vivo.
- Los guardrails (RF-11), saludos y despedidas (RF-15) y la desambiguación (RF-13) **no se evalúan offline**: Gerardo los valida con pruebas manuales en vivo sobre la web. Las métricas de esta sección se registran a partir de esas sesiones (tabla `conversaciones`).

### 10.4 Umbrales mínimos (aprobados)

Una versión se considera lista para demo solo si cumple todos los umbrales:

| Métrica | Umbral | Motivo |
|---------|--------|--------|
| Juez: exactitud de datos | Promedio ≥ 4.5 y ninguna respuesta < 4 | Un monto o requisito incorrecto es el error más grave en banca. |
| Juez: sin información inventada | 5 en el 100% de las respuestas | Tolerancia cero a alucinaciones. |
| Juez: URL de origen correcta | 100% | Es requisito obligatorio (RF-08). |
| Juez: completitud | Promedio ≥ 4.0 | Puede omitir detalles menores sin fallar. |
| Juez: tono | Promedio ≥ 4.0 | Debe seguir el estilo del RF-14. |
| RAGAS faithfulness | ≥ 0.90 | La respuesta debe apoyarse en el contexto. |
| RAGAS answer relevancy | ≥ 0.85 | |
| RAGAS context precision | ≥ 0.80 | El filtrado por metadatos debería dar contexto limpio. |
| RAGAS context recall | ≥ 0.80 | |
| Exactitud de intención y cuenta | ≥ 95% | |
| Guardrail (fuera de alcance → mensaje fijo) | 100% | Ninguna pregunta fuera de alcance debe recibir respuesta. |
| Desambiguación (pide aclarar cuando corresponde) | ≥ 90% | |
| Latencia total p95 | ≤ 5 s | Igual que el RNF-01. |

Con solo 2 preguntas en alcance, los promedios equivalen a revisar cada respuesta una por una; los umbrales se recalibran cuando el dataset crezca.

### 10.5 Medición operativa
- Latencia por etapa (clasificación, búsqueda, respuesta) y total.
- Tokens y costo estimado por conversación, por modelo.
- Resultados de cada corrida guardados en Neon (tabla `eval_runs`: fecha, versión de prompts y modelos, pregunta, respuesta, calificaciones del juez, métricas RAGAS, latencia, costo) para comparar entre versiones.

## 11. Criterios de éxito para la demo

- Responde correctamente al menos 15 preguntas de prueba sobre las tres cuentas, con link a la fuente.
- Reconoce cuando no tiene la información en lugar de inventarla.
- El link público funciona desde cualquier dispositivo.
- Hay un README que explica la arquitectura en menos de 2 minutos de lectura.
