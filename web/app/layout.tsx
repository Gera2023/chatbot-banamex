import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "POC ChatBot",
  description: "Demo no oficial de un asistente para cuentas de débito.",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="es">
      <body>{children}</body>
    </html>
  );
}
