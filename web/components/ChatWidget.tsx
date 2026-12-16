"use client";

import { useEffect, useRef, useState } from "react";

type Mensaje = { rol: "usuario" | "bot"; texto: string };

const SALUDO = "Hola, soy el asistente virtual de Banamex, ¿en qué puedo ayudarte?";

function idSesion(): string {
  const clave = "poc-chatbot-session";
  let id = sessionStorage.getItem(clave);
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem(clave, id);
  }
  return id;
}

// Convierte las URL del texto en enlaces, sin usar HTML crudo.
function ConEnlaces({ texto }: { texto: string }) {
  const partes = texto.split(/(https?:\/\/[^\s)]+)/g);
  return (
    <>
      {partes.map((p, i) => {
        if (!/^https?:\/\//.test(p)) return <span key={i}>{p}</span>;
        const url = p.replace(/[.,;]+$/, "");
        const resto = p.slice(url.length);
        return (
          <span key={i}>
            <a href={url} target="_blank" rel="noopener noreferrer">{url}</a>
            {resto}
          </span>
        );
      })}
    </>
  );
}

export default function ChatWidget() {
  const [abierto, setAbierto] = useState(false);
  const [mensajes, setMensajes] = useState<Mensaje[]>([{ rol: "bot", texto: SALUDO }]);
  const [entrada, setEntrada] = useState("");
  const [enviando, setEnviando] = useState(false);
  const finRef = useRef<HTMLDivElement>(null);
  const entradaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    finRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [mensajes, enviando]);

  useEffect(() => {
    if (abierto) entradaRef.current?.focus();
  }, [abierto]);

  async function enviar() {
    const texto = entrada.trim();
    if (!texto || enviando) return;
    setEntrada("");
    setMensajes((m) => [...m, { rol: "usuario", texto }]);
    setEnviando(true);
    try {
      const r = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: idSesion(), mensaje: texto }),
      });
      const datos = await r.json();
      setMensajes((m) => [...m, { rol: "bot", texto: datos.respuesta }]);
    } catch {
      setMensajes((m) => [
        ...m,
        { rol: "bot", texto: "Por ahora no puedo responder. Intenta de nuevo en un momento o comunícate al: 55 1226 2639." },
      ]);
    } finally {
      setEnviando(false);
      entradaRef.current?.focus();
    }
  }

  return (
    <>
      {abierto && (
        <section className="chat" role="dialog" aria-label="Asistente virtual">
          <header className="chat__header">
            <div>
              <strong>Asistente virtual</strong>
              <span className="chat__aviso">Demo no oficial · Cuentas de débito</span>
            </div>
            <button className="chat__cerrar" onClick={() => setAbierto(false)} aria-label="Cerrar chat">×</button>
          </header>
          <div className="chat__mensajes" aria-live="polite">
            {mensajes.map((m, i) => (
              <div key={i} className={`burbuja burbuja--${m.rol}`}>
                <ConEnlaces texto={m.texto} />
              </div>
            ))}
            {enviando && (
              <div className="burbuja burbuja--bot burbuja--escribiendo" aria-label="Escribiendo">
                <span /><span /><span />
              </div>
            )}
            <div ref={finRef} />
          </div>
          <form
            className="chat__form"
            onSubmit={(e) => {
              e.preventDefault();
              enviar();
            }}
          >
            <textarea
              ref={entradaRef}
              value={entrada}
              onChange={(e) => setEntrada(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  enviar();
                }
              }}
              placeholder="Escribe tu pregunta…"
              rows={1}
              maxLength={1000}
              aria-label="Mensaje"
            />
            <button type="submit" disabled={enviando || !entrada.trim()}>Enviar</button>
          </form>
        </section>
      )}
      <button
        className="lanzador"
        onClick={() => setAbierto((a) => !a)}
        aria-label={abierto ? "Cerrar chat" : "Abrir chat"}
      >
        {abierto ? "×" : (
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M4 5h16v11H8l-4 4V5z" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
          </svg>
        )}
      </button>
    </>
  );
}
