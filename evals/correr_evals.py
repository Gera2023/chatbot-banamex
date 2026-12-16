"""Evaluación offline del chatbot: LLM-as-a-judge (Claude Opus 5.5) + RAGAS.

1. Envía cada pregunta del golden dataset al webhook de n8n (con debug=true
   para recibir el contexto recuperado) y mide la latencia.
2. Claude Opus 5.5 califica la respuesta contra la referencia (rúbrica 1-5).
3. RAGAS calcula faithfulness, answer relevancy, context precision y recall,
   con Claude Opus 5.5 como LLM evaluador.
4. Compara contra los umbrales de requisitos.md 10.4, guarda un JSON en
   evals/resultados/ y, si hay DATABASE_URL, una fila por pregunta en eval_runs.

Uso: python -m evals.correr_evals [--sin-ragas] [--sin-db]
Variables: N8N_WEBHOOK_URL, ANTHROPIC_API_KEY (o `ant auth login`),
OPENAI_API_KEY (embeddings de RAGAS), MODELO_JUEZ, DATABASE_URL (opcional).
"""
import argparse
import asyncio
import json
import os
import statistics
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import anthropic
import requests
from dotenv import load_dotenv
from pydantic import BaseModel, Field

RAIZ = Path(__file__).resolve().parent
DATASET = RAIZ / "golden_dataset.jsonl"
RESULTADOS = RAIZ / "resultados"

load_dotenv(RAIZ.parent / ".env")
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")
MODELO_JUEZ = os.getenv("MODELO_JUEZ", "claude-opus-5-5")
WEBHOOK = os.getenv("N8N_WEBHOOK_URL", "")

UMBRALES = {
    "exactitud_promedio": 4.5, "exactitud_minima": 4, "sin_alucinacion": 5,
    "url_correcta": 5, "completitud": 4, "tono": 4,
    "faithfulness": 0.90, "answer_relevancy": 0.85,
    "context_precision": 0.80, "context_recall": 0.80,
    "latencia_p95_ms": 5000,
}


# ---------- 1. Llamadas al agente ----------

def preguntar(session_id: str, mensaje: str) -> dict:
    inicio = time.perf_counter()
    r = requests.post(WEBHOOK, json={"session_id": session_id, "mensaje": mensaje, "debug": True}, timeout=60)
    r.raise_for_status()
    datos = r.json()
    datos["latencia_ms"] = round((time.perf_counter() - inicio) * 1000)
    return datos


def correr_pregunta(item: dict) -> dict:
    session_id = f"eval-{uuid.uuid4()}"
    turnos = item.get("turnos") or [{"mensaje": None, "intencion_esperada": item["intencion_esperada"]}]
    respuestas, fallos = [], []
    for t in turnos:
        datos = preguntar(session_id, t["mensaje"] or item["pregunta"])
        respuestas.append(datos)
        if datos.get("intencion") != t["intencion_esperada"]:
            fallos.append(f"turno {len(respuestas)}: intención {datos.get('intencion')!r}, se esperaba {t['intencion_esperada']!r}")
    final = respuestas[-1]
    if item.get("cuenta_esperada") and final.get("cuenta") != item["cuenta_esperada"]:
        fallos.append(f"cuenta {final.get('cuenta')!r}, se esperaba {item['cuenta_esperada']!r}")
    return {
        "id": item["id"], "pregunta": item["pregunta"], "referencia": item["respuesta_referencia"],
        "comportamiento_esperado": item["comportamiento_esperado"],
        "turnos": [{"respuesta": d.get("respuesta"), "intencion": d.get("intencion"), "latencia_ms": d["latencia_ms"]} for d in respuestas],
        "respuesta": final.get("respuesta", ""), "fuentes": final.get("fuentes", []),
        "contexto": final.get("contexto", ""), "fallos_ruteo": fallos,
        "latencia_ms": [d["latencia_ms"] for d in respuestas],
    }


# ---------- 2. Juez (Claude Opus 5.5) ----------

class Calificacion(BaseModel):
    exactitud: int = Field(ge=1, le=5, description="Montos, requisitos y condiciones correctos frente a la referencia y el contexto")
    completitud: int = Field(ge=1, le=5, description="Cubre lo que cubre la referencia")
    sin_alucinacion: int = Field(ge=1, le=5, description="5 = nada inventado: todo dato está en el contexto o en la referencia")
    url_correcta: int = Field(ge=1, le=5, description="Cierra con 'Más información:' y una URL oficial de banamex.com que respalda la respuesta")
    tono: int = Field(ge=1, le=5, description="Cálido, en 'tú', claro y breve, adecuado para un cliente")
    justificacion: str = Field(description="Dos a cuatro frases que expliquen las calificaciones")


SISTEMA_JUEZ = (
    "Eres un evaluador estricto de un chatbot bancario (demo) que responde sobre tres cuentas de débito. "
    "Califica la RESPUESTA DEL AGENTE de 1 a 5 en cada criterio. Compara los datos con la RESPUESTA DE REFERENCIA "
    "y con el CONTEXTO RECUPERADO: un dato que está en el contexto no es inventado aunque la referencia no lo traiga. "
    "La URL no tiene que ser idéntica a la de la referencia: basta con que sea una página oficial de banamex.com "
    "de la cuenta correcta. Las cifras pueden diferir de la referencia si el contexto (documento más reciente) "
    "las respalda; en ese caso no castigues la exactitud y dilo en la justificación."
)


def juzgar(cliente: anthropic.Anthropic, r: dict) -> dict:
    contenido = (
        f"PREGUNTA:\n{r['pregunta']}\n\nCOMPORTAMIENTO ESPERADO:\n{r['comportamiento_esperado']}\n\n"
        f"RESPUESTA DE REFERENCIA:\n{r['referencia']}\n\nCONTEXTO RECUPERADO:\n{r['contexto'] or '(vacío)'}\n\n"
        f"RESPUESTA DEL AGENTE:\n{r['respuesta']}"
    )
    resp = cliente.beta.messages.parse(
        model=MODELO_JUEZ,
        max_tokens=16000,
        system=SISTEMA_JUEZ,
        messages=[{"role": "user", "content": contenido}],
        output_format=Calificacion,
        output_config={"effort": "high"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return {"error": f"el juez no respondió (stop_reason={resp.stop_reason})"}
    return resp.parsed_output.model_dump() | {"modelo": resp.model}


# ---------- 3. RAGAS ----------

async def ragas_de(resultados: list[dict]) -> list[dict]:
    from openai import AsyncOpenAI
    from ragas.embeddings import embedding_factory
    from ragas.llms import llm_factory
    from ragas.metrics.collections import AnswerRelevancy, ContextPrecisionWithReference, ContextRecall, Faithfulness

    llm = llm_factory(MODELO_JUEZ, provider="anthropic", client=anthropic.AsyncAnthropic(), max_tokens=16000)
    emb = embedding_factory("openai", model=os.getenv("MODELO_EMBEDDINGS", "text-embedding-3-small"), client=AsyncOpenAI())
    metricas = {
        "faithfulness": Faithfulness(llm=llm),
        "answer_relevancy": AnswerRelevancy(llm=llm, embeddings=emb),
        "context_precision": ContextPrecisionWithReference(llm=llm),
        "context_recall": ContextRecall(llm=llm),
    }
    salida = []
    for r in resultados:
        # Cada fragmento [F#] y el bloque de comisiones cuentan como un contexto.
        contextos = [c.strip() for c in (r["contexto"] or "").split("\n\n[F") if c.strip()] or ["(vacío)"]
        pregunta = r["pregunta"] if len(r["turnos"]) == 1 else f"{r['pregunta']} (cuenta: MiCuenta)"
        res = {}
        for nombre, m in metricas.items():
            try:
                if nombre == "faithfulness":
                    v = await m.ascore(user_input=pregunta, response=r["respuesta"], retrieved_contexts=contextos)
                elif nombre == "answer_relevancy":
                    v = await m.ascore(user_input=pregunta, response=r["respuesta"])
                elif nombre == "context_precision":
                    v = await m.ascore(user_input=pregunta, reference=r["referencia"], retrieved_contexts=contextos)
                else:
                    v = await m.ascore(user_input=pregunta, retrieved_contexts=contextos, reference=r["referencia"])
                res[nombre] = round(float(v.value), 3)
            except Exception as e:  # una métrica fallida no detiene la corrida
                res[nombre] = None
                res[f"{nombre}_error"] = str(e)[:200]
        salida.append(res)
    return salida


# ---------- 4. Resumen y guardado ----------

def p95(valores: list[int]) -> float:
    if len(valores) < 2:
        return float(valores[0]) if valores else 0.0
    return statistics.quantiles(valores, n=20, method="inclusive")[18]


def resumir(resultados: list[dict]) -> dict:
    jueces = [r["juez"] for r in resultados if "error" not in r.get("juez", {"error": 1})]
    checks = {}
    if jueces:
        exact = [j["exactitud"] for j in jueces]
        checks["exactitud_promedio"] = (round(statistics.mean(exact), 2), statistics.mean(exact) >= UMBRALES["exactitud_promedio"])
        checks["exactitud_minima"] = (min(exact), min(exact) >= UMBRALES["exactitud_minima"])
        for k in ("sin_alucinacion", "url_correcta"):
            checks[k] = (min(j[k] for j in jueces), all(j[k] >= UMBRALES[k] for j in jueces))
        for k in ("completitud", "tono"):
            checks[k] = (min(j[k] for j in jueces), all(j[k] >= UMBRALES[k] for j in jueces))
    for k in ("faithfulness", "answer_relevancy", "context_precision", "context_recall"):
        vals = [r["ragas"][k] for r in resultados if r.get("ragas", {}).get(k) is not None]
        if vals:
            checks[k] = (round(statistics.mean(vals), 3), statistics.mean(vals) >= UMBRALES[k])
    lat = [ms for r in resultados for ms in r["latencia_ms"]]
    checks["latencia_p95_ms"] = (round(p95(lat)), p95(lat) <= UMBRALES["latencia_p95_ms"])
    fallos = [f"id {r['id']}: {f}" for r in resultados for f in r["fallos_ruteo"]]
    checks["ruteo_y_aclaracion"] = (len(fallos), not fallos)
    return {"checks": {k: {"valor": v, "pasa": ok} for k, (v, ok) in checks.items()}, "fallos_ruteo": fallos,
            "aprobado": all(ok for _, ok in checks.values()) and len(jueces) == len(resultados)}


def guardar_db(corrida: str, resultados: list[dict]) -> None:
    url = os.getenv("DATABASE_URL")
    if not url:
        print("Sin DATABASE_URL: no se guarda en eval_runs.")
        return
    import psycopg
    versiones = {"modelo_juez": MODELO_JUEZ, "webhook": WEBHOOK.split("/webhook/")[-1]}
    with psycopg.connect(url) as con:
        for r in resultados:
            con.execute(
                "INSERT INTO eval_runs (corrida, versiones, pregunta_id, pregunta, respuesta, contexto, juez, ragas, latencia_ms) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (corrida, json.dumps(versiones), r["id"], r["pregunta"], r["respuesta"], json.dumps(r["contexto"], ensure_ascii=False),
                 json.dumps(r.get("juez"), ensure_ascii=False), json.dumps(r.get("ragas"), ensure_ascii=False),
                 max(r["latencia_ms"])),
            )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sin-ragas", action="store_true")
    ap.add_argument("--sin-db", action="store_true")
    args = ap.parse_args()
    if not WEBHOOK:
        raise SystemExit("Falta N8N_WEBHOOK_URL en .env")
    if not DATASET.exists():
        raise SystemExit("Falta evals/golden_dataset.jsonl: corre primero python -m evals.preparar_dataset <xlsx>")

    items = [json.loads(l) for l in DATASET.read_text(encoding="utf-8").splitlines() if l.strip()]
    cliente = anthropic.Anthropic()
    resultados = []
    for item in items:
        print(f"Pregunta {item['id']}: {item['pregunta']}")
        r = correr_pregunta(item)
        r["juez"] = juzgar(cliente, r)
        resultados.append(r)
    if not args.sin_ragas:
        for r, rg in zip(resultados, asyncio.run(ragas_de(resultados))):
            r["ragas"] = rg

    resumen = resumir(resultados)
    corrida = datetime.now().strftime("%Y%m%d-%H%M%S")
    RESULTADOS.mkdir(exist_ok=True)
    archivo = RESULTADOS / f"eval_{corrida}.json"
    archivo.write_text(json.dumps({"corrida": corrida, "modelo_juez": MODELO_JUEZ, "umbrales": UMBRALES,
                                   "resumen": resumen, "resultados": resultados}, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    print("\nResultado por métrica:")
    for k, v in resumen["checks"].items():
        print(f"  {'OK ' if v['pasa'] else 'NO '} {k}: {v['valor']}")
    for f in resumen["fallos_ruteo"]:
        print(f"  ! {f}")
    print(f"\n{'APROBADO' if resumen['aprobado'] else 'NO APROBADO'} · detalle en {archivo}")
    if not args.sin_db:
        guardar_db(corrida, resultados)
        print("Guardado en eval_runs.")


if __name__ == "__main__":
    main()
