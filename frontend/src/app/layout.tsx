import type { Metadata } from "next";
import "./globals.css";
import { AuthProvider } from "@/context/AuthContext";
import { TenantProvider } from "@/context/TenantContext";

export const metadata: Metadata = {
  title: "DCR Nexus — AI Business Intelligence & Predictive Analytics",
  description:
    "Multi-tenant SaaS combining Dynamic Context Compression, deterministic BI, and 4-engine Predictive ML.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="antialiased bg-[#FAFBFD] text-slate-900">
        <AuthProvider>
          <TenantProvider>{children}</TenantProvider>
        </AuthProvider>
      </body>
    </html>
  );
}
