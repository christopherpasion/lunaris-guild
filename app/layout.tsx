import type { Metadata } from "next";
import { Inter, Outfit } from "next/font/google";
import { Analytics } from "@vercel/analytics/next";
import { SpeedInsights } from "@vercel/speed-insights/next";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-inter",
  fallback: ["ui-sans-serif", "system-ui", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"]
});

const outfit = Outfit({
  subsets: ["latin"],
  display: "swap",
  variable: "--font-outfit",
  fallback: ["system-ui", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"]
});

const appUrl = process.env.NEXT_PUBLIC_APP_URL || "https://www.lunaris-guild.online";

export const metadata: Metadata = {
  metadataBase: new URL(appUrl),
  title: "LUNARIS Guild Portal",
  description: "Guild member roster, raid lineups, and operations.",
  openGraph: {
    title: "LUNARIS Guild Portal",
    description: "Guild member roster, raid lineups, and operations.",
    url: appUrl,
    siteName: "LUNARIS Guild Portal",
    images: [
      {
        url: "/lunaris-bg.png",
        width: 1920,
        height: 1080,
        alt: "LUNARIS Guild Portal"
      }
    ],
    locale: "en_US",
    type: "website"
  },
  twitter: {
    card: "summary_large_image",
    title: "LUNARIS Guild Portal",
    description: "Guild member roster, raid lineups, and operations.",
    images: ["/lunaris-bg.png"]
  }
};

export default function RootLayout({
  children
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning className={`${inter.variable} ${outfit.variable} dark`}>
      <head>
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{var t=localStorage.getItem("lunaris.theme.v1");if(t==="cream"){document.documentElement.dataset.theme="cream";document.documentElement.classList.remove("dark");}else{document.documentElement.dataset.theme="dark";}}catch(e){}})();`
          }}
        />
      </head>
      <body className="antialiased font-sans">
        {children}
        <Analytics />
        <SpeedInsights />
      </body>
    </html>
  );
}
