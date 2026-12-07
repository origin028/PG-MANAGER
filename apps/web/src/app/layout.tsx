import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

const sans = Geist({ variable: "--font-geist-sans", subsets: ["latin"], display: "swap" });
const mono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"], display: "swap" });

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL ?? "http://localhost:3000"),
  title: { default: "Smart Group PGs | Furnished PG homes with meals included", template: "%s | Smart Group PGs" },
  description: "Furnished co-living and women-only PG homes. One monthly rent with home-cooked meals, housekeeping and fingerprint entry.",
  icons: { icon: "/logo.png", apple: "/logo.png" },
  openGraph: {
    title: "Smart Group PGs",
    description: "Furnished PG homes. Meals, housekeeping and secure entry in one monthly rent.",
    images: ["/logo.png"],
  },
};

export const viewport: Viewport = { themeColor: "#f5f5f1", colorScheme: "light" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`}>
      <body className="grain min-h-[100dvh] font-sans">{children}</body>
    </html>
  );
}
