import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

export const metadata: Metadata = {
  title: "Privacy Policy | LUNARIS Guild Portal & Discord Bot",
  description: "Privacy Policy for the Lunaris Guild Member Portal and LUNARIS Discord Bot."
};

export default function PrivacyPolicyPage() {
  return (
    <div className="min-h-screen w-full bg-[#050811] text-slate-100 flex flex-col justify-between">
      <header className="w-full border-b border-slate-800/80 bg-[#070b16]/90">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3.5 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5 hover:opacity-90 transition">
            <img
              src="/lunaris-logo-transparent.png"
              alt="LUNARIS Crest"
              width={28}
              height={28}
              loading="eager"
              className="h-7 w-7 object-contain drop-shadow-[0_0_8px_rgba(234,179,8,0.35)] select-none"
            />
            <span className="font-mono text-xs font-bold tracking-wider uppercase text-white">
              LUNARIS
            </span>
            <span className="text-xs text-slate-500">· Privacy Policy</span>
          </Link>
          <Link
            href="/"
            className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-white transition"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Back to Portal</span>
          </Link>
        </div>
      </header>

      <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-10 sm:px-6">
        <div className="border border-slate-800 bg-[#0a0f1d] p-6 sm:p-10 rounded-lg space-y-6">
          <div className="border-b border-slate-800 pb-5">
            <h1 className="text-2xl font-bold tracking-tight text-white">
              Privacy Policy
            </h1>
            <p className="mt-1 text-xs text-slate-400">
              Applies to the Lunaris Guild Member Portal (lunaris-guild.online) and the LUNARIS Discord Bot · Last Updated: November 2026
            </p>
          </div>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              1. Overview
            </h2>
            <p>
              This Privacy Policy explains what information is collected and stored when you use the Lunaris Guild Member Portal (<span className="font-mono text-slate-200">lunaris-guild.online</span>) or interact with the <span className="font-mono text-slate-200">LUNARIS Bot</span> in the Lunaris Discord server. These tools are operated strictly for internal guild administration, event organization, and member roster management.
            </p>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              2. Information We Collect
            </h2>
            <ul className="list-disc pl-5 space-y-1.5 text-slate-300">
              <li>
                <span className="font-semibold text-white">Discord Account Identifiers:</span> Your Discord User ID, Discord username, server display name, and assigned roles within the Lunaris Discord server.
              </li>
              <li>
                <span className="font-semibold text-white">In-Game Character Data:</span> Your registered in-game name (IGN), job class, character stats, equipment levels, weapon card ownership, and build notes submitted through the web portal or Discord bot commands.
              </li>
              <li>
                <span className="font-semibold text-white">Guild Activity Records:</span> Event attendance signups, absence notices (LOA), party assignments, and guild auction requests or item awards.
              </li>
              <li>
                <span className="font-semibold text-white">Uploaded Stat Screenshots:</span> In-game character stat screenshots uploaded for stat verification or character updates.
              </li>
            </ul>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              3. How We Use Information
            </h2>
            <p>
              Collected information is used solely by Lunaris guild leadership and automated guild systems to:
            </p>
            <ul className="list-disc pl-5 space-y-1.5 text-slate-300">
              <li>Verify active guild membership and control access to the member portal.</li>
              <li>Organize party lineups for War of Emperium, Guild League, and guild events.</li>
              <li>Maintain character stat records and synchronize Discord class roles and nicknames.</li>
              <li>Manage event attendance, absence requests, and guild item distribution.</li>
            </ul>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              4. Screenshot & Data Retention
            </h2>
            <p>
              Character stat screenshots uploaded through the portal are stored in private storage for officer verification and are automatically removed under our storage retention policy (24 hours after a review decision is recorded, or 2 hours for incomplete uploads). Roster and attendance records are retained for the duration of your membership in the guild.
            </p>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              5. Cookies & Session Security
            </h2>
            <p>
              The web portal uses strictly necessary <span className="font-mono text-slate-200">HttpOnly</span>, <span className="font-mono text-slate-200">Secure</span> cookies to maintain your signed-in session and protect against cross-site request forgery during Discord sign-in. We do not use third-party advertising, tracking, or marketing cookies.
            </p>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              6. Data Sharing
            </h2>
            <p>
              We do not sell, rent, or trade member information to third parties. Guild data is stored in our secured database (Supabase PostgreSQL) and synchronized with internal officer roster sheets restricted to authorized Lunaris guild officers.
            </p>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              7. Data Removal & Contact
            </h2>
            <p>
              If you leave the guild or wish to have your registered character profile and portal credentials removed, please contact a Guild Officer in the Lunaris Discord server.
            </p>
          </section>
        </div>
      </main>

      <footer className="w-full border-t border-slate-800/80 bg-[#070b16]/90">
        <div className="mx-auto flex flex-col sm:flex-row max-w-4xl items-center justify-between gap-2 px-4 py-4 sm:px-6 text-[11px] text-slate-500">
          <span>Lunaris Guild Member Portal</span>
          <div className="flex items-center gap-4">
            <Link href="/" className="hover:text-slate-300 transition">
              Portal Home
            </Link>
            <Link href="/terms" className="hover:text-slate-300 transition">
              Terms of Service
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
