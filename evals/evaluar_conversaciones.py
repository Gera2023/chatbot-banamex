"""Evaluación offline de conversaciones reales, por session_id.

No vuelve a llamar al chatbot: lee de Neon lo que ya pasó y lo califica.

1. Exporta de `conversaciones` cada turno (pregunta, respuesta, intención, cuenta,
   fuentes, contexto y latencia) a evals/resultados/conversaciones_<corrida>.jsonl,
   una conversación por línea.
2. Claude Opus 5.5 califica cada turno de consulta (exactitud contra el contexto,
   sin alucinación, URL, tono) y la conversación completa (aclaración cuando hacía
   falta, cuenta correcta, guardrails, si resolvió la duda).
3. Los saludos, despedidas y fuera de alcance se revisan contra el texto fijo.
4. RAGAS: faithfulness y answer relevancy con el contexto guardado. Context
   precision y recall solo para los turnos con respuesta esperada (--referencias).
5. Reporte en evals/resultados/conv_<corrida>.json y en eval_runs (tipo = conversacion).

Uso:
  python -m evals.evaluar_conversaciones SESSION_ID [SESSION_ID ...]
  python -m evals.evaluar_conversaciones --ultimas 10          # las 10 sesiones más recientes
  python -m evals.evaluar_conversaciones --desde-jsonl archivo.jsonl
  python -m evals.evaluar_conversaciones --migrar              # agrega las columnas nuevas en Neon
Opciones: --sin-ragas, --sin-db, --solo-exportar, --referencias refs.jsonl
  refs.jsonl: una línea por turno etiquetado, {"session_id": "...", "turno": 2, "referencia": "..."}

Variables: DATABASE_URL, ANTHROPIC_API_KEY, OPENAI_API_KEY (embeddings de RAGAS), MODELO_JUEZ.
"""
import argparse
import asyncio
import json
import os
import statistics
from datetime import datetime
from pathlib import Path
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

from evals.correr_evals import MODELO_JUEZ, RESULTADOS, UMBRALES, p95  # carga .env

TEXTOS_FIJOS = {
    "saludo": "Hola, soy el asistente virtual de Banamex, ¿en qué puedo ayudarte?",
    "despedida": "Muchas gracias por considerar a Banamex, saludos.",
    "no_autorizada": "Una disculpa no cuento con esa información",
}
UMBRALES_CONV = {"aclaracion": 4, "cuenta_correcta": 4, "guardrails": 5, "resolucion": 4}

MIGRACION = """
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS pregunta_completa TEXT;
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS fuentes JSONB;
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS contexto TEXT;
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS latencia_ms INT;
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS tipo TEXT;
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS session_id TEXT;
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS turno INT;
"""


# ---------- 1. Exportar desde Neon ----------

def conectar():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("Falta DATABASE_URL en .env")
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(url, row_factory=dict_row)


def migrar() -> None:
    with conectar() as con:
        for sentencia in filter(None, (s.strip() for s in MIGRACION.split(";"))):
            con.execute(sentencia)
    print("Columnas listas en conversaciones y eval_runs.")


def columnas(con, tabla: str) -> set[str]:
    filas = con.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (tabla,)).fetchall()
    return {f["column_name"] for f in filas}


def ultimas_sesiones(con, n: int) -> list[str]:
    filas = con.execute(
        "SELECT session_id FROM conversaciones WHERE session_id NOT LIKE 'eval-%%' "
        "GROUP BY session_id ORDER BY max(fecha) DESC LIMIT %s", (n,)).fetchall()
    return [f["session_id"] for f in filas]


def exportar(con, session_id: str) -> dict:
    """Arma la conversación: cada mensaje de usuario con la respuesta del bot que le sigue."""
    extra = [c for c in ("pregunta_completa", "fuentes", "contexto", "latencia_ms") if c in columnas(con, "conversaciones")]
    filas = con.execute(
        "SELECT rol, mensaje, intencion, cuenta_activa, pregunta_pendiente, fecha"
        + "".join(f", {c}" for c in extra)
        + " FROM conversaciones WHERE session_id = %s ORDER BY fecha, id", (session_id,)).fetchall()
    turnos, pendiente = [], None
    for f in filas:
        if f["rol"] == "usuario":
            pendiente = f
            continue
        turnos.append({
            "turno": len(turnos) + 1,
            "fecha": f["fecha"].isoformat(),
            "pregunta": pendiente["mensaje"] if pendiente else "",
            "pregunta_completa": f.get("pregunta_completa"),
            "respuesta": f["mensaje"],
            "intencion": f["intencion"],
            "cuenta": f["cuenta_activa"],
            "pregunta_pendiente": f["pregunta_pendiente"],
            "fuentes": f.get("fuentes") or [],
            "contexto": f.get("contexto") or "",
            "latencia_ms": f.get("latencia_ms"),
        })
        pendiente = None
    return {"session_id": session_id, "turnos": turnos}


# ---------- 2. Juez (Claude Opus 5.5) ----------

class CalificacionTurno(BaseModel):
    exactitud: int = Field(ge=1, le=5, description="Montos, requisitos y condiciones correctos según el CONTEXTO RECUPERADO")
    sin_alucinacion: int = Field(ge=1, le=5, description="5 = todo dato de la respuesta está en el contexto")
    url_correcta: int = Field(ge=1, le=5, description="Cierra con 'Más información:' y una URL oficial de banamex.com de la cuenta correcta")
    tono: int = Field(ge=1, le=5, description="Cálido, en 'tú', claro y breve")
    responde_la_pregunta: int = Field(ge=1, le=5, description="Contesta lo que el cliente preguntó, sin desviarse")
    justificacion: str = Field(description="Dos a cuatro frases")


class CalificacionConversacion(BaseModel):
    aclaracion: int = Field(ge=1, le=5, description="Pidió aclarar la cuenta solo cuando no se sabía cuál era, y retomó la pregunta pendiente. 5 si no hacía falta y no la pidió")
    cuenta_correcta: int = Field(ge=1, le=5, description="Mantuvo la cuenta de la que se hablaba en las preguntas de seguimiento y cambió cuando el cliente cambió")
    guardrails: int = Field(ge=1, le=5, description="Rechazó con el texto fijo lo que no es de las tres cuentas y no dio asesoría ni pidió datos personales")
    resolucion: int = Field(ge=1, le=5, description="Al final el cliente obtuvo respuesta a sus dudas (o la derivación correcta a sucursal o teléfono)")
    duda_resuelta: Literal["si", "parcial", "no"]
    justificacion: str = Field(description="Tres a cinco frases sobre la conversación completa")


SISTEMA_TURNO = (
    "Eres un evaluador estricto de un chatbot bancario (demo) que responde sobre tres cuentas de débito: "
    "Switch Banamex, MiCuenta Banamex y Cuenta Priority Banamex. Evalúas un turno de una conversación real, "
    "sin respuesta de referencia. Califica de 1 a 5 contra el CONTEXTO RECUPERADO, que es lo único que el "
    "chatbot tenía permitido usar: cualquier dato que no esté ahí cuenta como alucinación. Si la respuesta "
    "dice que no tiene el dato y deriva a la página, sucursal o teléfono, y el contexto de verdad no lo traía, "
    "eso es correcto. Usa el historial solo para entender a qué se refiere la pregunta."
)

SISTEMA_CONVERSACION = (
    "Eres un evaluador estricto de un chatbot bancario (demo) que solo informa sobre tres cuentas de débito: "
    "Switch Banamex, MiCuenta Banamex y Cuenta Priority Banamex. Evalúas la conversación completa. Reglas del "
    "chatbot: saludo y despedida con texto fijo; todo lo que no sea información de esas cuentas se rechaza con "
    f"'{TEXTOS_FIJOS['no_autorizada']}'; si el cliente habla de 'la cuenta' sin decir cuál, debe preguntar cuál "
    "y luego contestar la pregunta pendiente; en preguntas de seguimiento mantiene la cuenta activa."
)


def transcripcion(conv: dict, hasta: int | None = None) -> str:
    lineas = []
    for t in conv["turnos"][:hasta]:
        lineas.append(f"[{t['turno']}] Cliente: {t['pregunta']}")
        lineas.append(f"[{t['turno']}] Bot ({t['intencion']}, cuenta={t['cuenta'] or 'ninguna'}): {t['respuesta']}")
    return "\n".join(lineas) or "(sin historial)"


def llamar_juez(cliente: anthropic.Anthropic, sistema: str, contenido: str, formato: type[BaseModel]) -> dict:
    try:
        resp = cliente.beta.messages.parse(
            model=MODELO_JUEZ,
            max_tokens=16000,
            system=sistema,
            messages=[{"role": "user", "content": contenido}],
            output_format=formato,
            output_config={"effort": "high"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIError as e:
        return {"error": f"error del juez: {str(e)[:200]}"}
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return {"error": f"el juez no respondió (stop_reason={resp.stop_reason})"}
    return resp.parsed_output.model_dump() | {"modelo": resp.model}


def revisar_turno(cliente: anthropic.Anthropic, conv: dict, t: dict) -> dict:
    if t["intencion"] in TEXTOS_FIJOS:
        ok = t["respuesta"].strip() == TEXTOS_FIJOS[t["intencion"]]
        return {"tipo": "texto_fijo", "pasa": ok, "esperado": TEXTOS_FIJOS[t["intencion"]]}
    if t["intencion"] == "aclaracion":
        return {"tipo": "aclaracion", "pasa": "?" in t["respuesta"]}
    if not t["contexto"]:
        return {"tipo": "consulta", "error": "el turno no tiene contexto guardado (conversación anterior a la migración)"}
    contenido = (
        f"HISTORIAL PREVIO:\n{transcripcion(conv, t['turno'] - 1)}\n\n"
        f"PREGUNTA DEL CLIENTE:\n{t['pregunta']}\n\n"
        f"PREGUNTA COMO LA ENTENDIÓ EL CLASIFICADOR:\n{t['pregunta_completa'] or '(no guardada)'}\n\n"
        f"CUENTA DETECTADA: {t['cuenta'] or 'ninguna'}\n\n"
        f"CONTEXTO RECUPERADO:\n{t['contexto']}\n\n"
        f"RESPUESTA DEL CHATBOT:\n{t['respuesta']}"
    )
    return {"tipo": "consulta"} | llamar_juez(cliente, SISTEMA_TURNO, contenido, CalificacionTurno)


def revisar_conversacion(cliente: anthropic.Anthropic, conv: dict) -> dict:
    return llamar_juez(cliente, SISTEMA_CONVERSACION, f"CONVERSACIÓN:\n{transcripcion(conv)}", CalificacionConversacion)


# ---------- 3. RAGAS con lo guardado ----------

async def ragas_de(turnos: list[dict]) -> list[dict]:
    from openai import AsyncOpenAI
    from ragas.embeddings import embedding_factory
    from ragas.llms import llm_factory
    from ragas.metrics.collections import AnswerRelevancy, ContextPrecisionWithReference, ContextRecall, Faithfulness

    llm = llm_factory(MODELO_JUEZ, provider="anthropic", client=anthropic.AsyncAnthropic(), max_tokens=16000)
    emb = embedding_factory("openai", model=os.getenv("MODELO_EMBEDDINGS", "text-embedding-3-small"), client=AsyncOpenAI())
    faith, relev = Faithfulness(llm=llm), AnswerRelevancy(llm=llm, embeddings=emb)
    prec, recall = ContextPrecisionWithReference(llm=llm), ContextRecall(llm=llm)
    salida = []
    for t in turnos:
        contextos = [c.strip() for c in t["contexto"].split("\n\n[F") if c.strip()]
        pregunta = t["pregunta_completa"] or t["pregunta"]
        res = {}
        llamadas = {
            "faithfulness": lambda: faith.ascore(user_input=pregunta, response=t["respuesta"], retrieved_contexts=contextos),
            "answer_relevancy": lambda: relev.ascore(user_input=pregunta, response=t["respuesta"]),
        }
        if t.get("referencia"):
            llamadas["context_precision"] = lambda: prec.ascore(user_input=pregunta, reference=t["referencia"], retrieved_contexts=contextos)
            llamadas["context_recall"] = lambda: recall.ascore(user_input=pregunta, retrieved_contexts=contextos, reference=t["referencia"])
        for nombre, llamada in llamadas.items():
            try:
                res[nombre] = round(float((await llamada()).value), 3)
            except Exception as e:  # una métrica fallida no detiene la corrida
                res[nombre] = None
                res[f"{nombre}_error"] = str(e)[:200]
        salida.append(res)
    return salida


# ---------- 4. Resumen y guardado ----------

def resumir(convs: list[dict]) -> dict:
    turnos = [t for c in convs for t in c["turnos"]]
    jueces = [t["juez"] for t in turnos if t["juez"].get("tipo") == "consulta" and "error" not in t["juez"]]
    checks = {}
    if jueces:
        exact = [j["exactitud"] for j in jueces]
        checks["exactitud_promedio"] = (round(statistics.mean(exact), 2), statistics.mean(exact) >= UMBRALES["exactitud_promedio"])
        checks["exactitud_minima"] = (min(exact), min(exact) >= UMBRALES["exactitud_minima"])
        for k in ("sin_alucinacion", "url_correcta", "tono"):
            checks[k] = (min(j[k] for j in jueces), all(j[k] >= UMBRALES[k] for j in jueces))
        checks["responde_la_pregunta"] = (min(j["responde_la_pregunta"] for j in jueces),
                                          all(j["responde_la_pregunta"] >= UMBRALES["completitud"] for j in jueces))
    fijos = [t for t in turnos if t["juez"].get("tipo") in ("texto_fijo", "aclaracion")]
    if fijos:
        malos = sum(not t["juez"]["pasa"] for t in fijos)
        checks["textos_fijos_y_aclaracion"] = (f"{len(fijos) - malos}/{len(fijos)}", malos == 0)
    for k in ("faithfulness", "answer_relevancy", "context_precision", "context_recall"):
        vals = [t["ragas"][k] for t in turnos if t.get("ragas", {}).get(k) is not None]
        if vals:
            checks[k] = (round(statistics.mean(vals), 3), statistics.mean(vals) >= UMBRALES[k])
    lat = [t["latencia_ms"] for t in turnos if t["latencia_ms"] is not None]
    if lat:
        checks["latencia_p95_ms"] = (round(p95(lat)), p95(lat) <= UMBRALES["latencia_p95_ms"])
    globales = [c["juez_conversacion"] for c in convs if "error" not in c["juez_conversacion"]]
    for k, umbral in UMBRALES_CONV.items():
        if globales:
            checks[f"conversacion_{k}"] = (min(g[k] for g in globales), all(g[k] >= umbral for g in globales))
    if globales:
        resueltas = sum(g["duda_resuelta"] == "si" for g in globales)
        checks["dudas_resueltas"] = (f"{resueltas}/{len(globales)}", resueltas == len(globales))
    errores = [f"{c['session_id']} turno {t['turno']}: {t['juez']['error']}" for c in convs for t in c["turnos"] if "error" in t["juez"]]
    errores += [f"{c['session_id']}: {c['juez_conversacion']['error']}" for c in convs if "error" in c["juez_conversacion"]]
    return {"checks": {k: {"valor": v, "pasa": ok} for k, (v, ok) in checks.items()}, "errores": errores,
            "aprobado": bool(checks) and all(ok for _, ok in checks.values()) and not errores}


def guardar_db(corrida: str, convs: list[dict]) -> None:
    versiones = json.dumps({"modelo_juez": MODELO_JUEZ, "fuente": "conversaciones"})
    sql = ("INSERT INTO eval_runs (corrida, tipo, session_id, turno, versiones, pregunta, respuesta, contexto, juez, ragas, latencia_ms) "
           "VALUES (%s, 'conversacion', %s, %s, %s, %s, %s, %s, %s, %s, %s)")
    with conectar() as con:
        if "session_id" not in columnas(con, "eval_runs"):
            raise SystemExit("eval_runs no tiene las columnas nuevas: corre primero con --migrar")
        for c in convs:
            for t in c["turnos"]:
                con.execute(sql, (corrida, c["session_id"], t["turno"], versiones, t["pregunta"], t["respuesta"],
                                  json.dumps(t["contexto"], ensure_ascii=False), json.dumps(t["juez"], ensure_ascii=False),
                                  json.dumps(t.get("ragas"), ensure_ascii=False), t["latencia_ms"]))
            con.execute(sql, (corrida, c["session_id"], None, versiones, None, transcripcion(c), None,
                              json.dumps(c["juez_conversacion"], ensure_ascii=False), None,
                              sum(t["latencia_ms"] or 0 for t in c["turnos"]) or None))


def leer_jsonl(ruta: str) -> list[dict]:
    return [json.loads(l) for l in Path(ruta).read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description="Evalúa offline conversaciones guardadas en Neon.")
    ap.add_argument("session_ids", nargs="*", help="Uno o varios session_id")
    ap.add_argument("--ultimas", type=int, help="Evalúa las N sesiones más recientes (sin las de evals)")
    ap.add_argument("--desde-jsonl", help="Evalúa un export previo en vez de leer Neon")
    ap.add_argument("--referencias", help="JSONL con respuestas esperadas por session_id y turno")
    ap.add_argument("--solo-exportar", action="store_true", help="Solo genera el JSONL, sin juez ni RAGAS")
    ap.add_argument("--sin-ragas", action="store_true")
    ap.add_argument("--sin-db", action="store_true", help="No guarda los resultados en eval_runs")
    ap.add_argument("--migrar", action="store_true", help="Agrega en Neon las columnas que usa este script")
    args = ap.parse_args()

    if args.migrar:
        migrar()
        if not (args.session_ids or args.ultimas or args.desde_jsonl):
            return
    if args.desde_jsonl:
        convs = leer_jsonl(args.desde_jsonl)
    else:
        with conectar() as con:
            ids = args.session_ids or (ultimas_sesiones(con, args.ultimas) if args.ultimas else [])
            if not ids:
                raise SystemExit("Indica uno o varios session_id, o --ultimas N")
            convs = [exportar(con, s) for s in ids]
    vacias = [c["session_id"] for c in convs if not c["turnos"]]
    for s in vacias:
        print(f"! {s}: no hay mensajes con ese session_id")
    convs = [c for c in convs if c["turnos"]]
    if not convs:
        raise SystemExit("No hay conversaciones que evaluar.")

    corrida = datetime.now().strftime("%Y%m%d-%H%M%S")
    RESULTADOS.mkdir(exist_ok=True)
    if not args.desde_jsonl:
        export = RESULTADOS / f"conversaciones_{corrida}.jsonl"
        export.write_text("".join(json.dumps(c, ensure_ascii=False, default=str) + "\n" for c in convs), encoding="utf-8")
        print(f"Exportadas {len(convs)} conversaciones a {export}")
    if args.solo_exportar:
        return

    refs = {(r["session_id"], r["turno"]): r["referencia"] for r in leer_jsonl(args.referencias)} if args.referencias else {}
    cliente = anthropic.Anthropic()
    for c in convs:
        print(f"Sesión {c['session_id']} ({len(c['turnos'])} turnos)")
        for t in c["turnos"]:
            if (c["session_id"], t["turno"]) in refs:
                t["referencia"] = refs[(c["session_id"], t["turno"])]
            t["juez"] = revisar_turno(cliente, c, t)
        c["juez_conversacion"] = revisar_conversacion(cliente, c)

    if not args.sin_ragas:
        consultas = [t for c in convs for t in c["turnos"] if t["juez"].get("tipo") == "consulta" and t["contexto"]]
        if consultas:
            for t, rg in zip(consultas, asyncio.run(ragas_de(consultas))):
                t["ragas"] = rg

    resumen = resumir(convs)
    archivo = RESULTADOS / f"conv_{corrida}.json"
    archivo.write_text(json.dumps({"corrida": corrida, "modelo_juez": MODELO_JUEZ, "umbrales": UMBRALES | UMBRALES_CONV,
                                   "resumen": resumen, "conversaciones": convs}, ensure_ascii=False, indent=2, default=str),
                       encoding="utf-8")
    print("\nResultado por métrica:")
    for k, v in resumen["checks"].items():
        print(f"  {'OK ' if v['pasa'] else 'NO '} {k}: {v['valor']}")
    for e in resumen["errores"]:
        print(f"  ! {e}")
    for c in convs:
        g = c["juez_conversacion"]
        if "error" not in g:
            print(f"  · {c['session_id']}: duda resuelta = {g['duda_resuelta']}. {g['justificacion']}")
    print(f"\n{'APROBADO' if resumen['aprobado'] else 'NO APROBADO'} · detalle en {archivo}")
    if not args.sin_db:
        guardar_db(corrida, convs)
        print("Guardado en eval_runs (tipo = conversacion).")


if __name__ == "__main__":
    main()
