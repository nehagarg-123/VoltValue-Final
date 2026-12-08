import "./globals.css";
import type { ReactNode } from "react";

export const metadata = {
  title: "VoltValue · EV battery trade-in intelligence",
  description: "Evidence-backed EV battery health estimation and transparent trade-in valuation for dealerships.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
