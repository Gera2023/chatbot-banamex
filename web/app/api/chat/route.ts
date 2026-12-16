import { NextRequest, NextResponse } from "next/server";

export const runtime = "nodejs";

const MAX_MENSAJE = 1000;
const VENTANA_MS = 60_000;
const MAX_POR_VENTANA = 20;
const ERROR_TEXTO =
  "Por ahora no puedo responder. Intenta de nuevo en un momento o comunícate al: 55 1226 2639.";

// Límite simple por IP. En Vercel vive por instancia: suficiente para una demo.
const visitas = new Map<string, number[]>();

function limitado(ip: string): boolean {
  const ahora = Date.now();
  const recientes = (visitas.get(ip) ?? []).filter((t) => ahora - t < VENTANA_MS);
  recientes.push(ahora);
  visitas.set(ip, recientes);
  return recientes.length > MAX_POR_VENTANA;
}

export async function POST(req: NextRequest) {
  const url = process.env.N8N_WEBHOOK_URL;
  if (!url) {
    return NextResponse.json({ respuesta: ERROR_TEXTO, error: "config" }, { status: 500 });
  }

  const ip = req.headers.get("x-forwarded-for")?.split(",")[0]?.trim() || "local";
  if (limitado(ip)) {
    return NextResponse.json(
      { respuesta: "Estás enviando muchos mensajes. Espera un momento, por favor.", error: "rate_limit" },
      { status: 429 },
    );
  }

  let body: { session_id?: unknown; mensaje?: unknown };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ respuesta: ERROR_TEXTO, error: "json" }, { status: 400 });
  }

  const sessionId = typeof body.session_id === "string" ? body.session_id.slice(0, 100) : "";
  const mensaje = typeof body.mensaje === "string" ? body.mensaje.trim().slice(0, MAX_MENSAJE) : "";
  if (!sessionId || !mensaje) {
    return NextResponse.json({ respuesta: "Escribe tu pregunta, por favor.", error: "vacio" }, { status: 400 });
  }

  try {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, mensaje }),
      signal: AbortSignal.timeout(30_000),
      cache: "no-store",
    });
    if (!r.ok) throw new Error(`n8n ${r.status}`);
    const datos = await r.json();
    return NextResponse.json({
      respuesta: typeof datos.respuesta === "string" ? datos.respuesta : ERROR_TEXTO,
      fuentes: Array.isArray(datos.fuentes) ? datos.fuentes : [],
    });
  } catch (e) {
    console.error("Fallo al llamar a n8n:", e);
    return NextResponse.json({ respuesta: ERROR_TEXTO, error: "upstream" }, { status: 502 });
  }
}
