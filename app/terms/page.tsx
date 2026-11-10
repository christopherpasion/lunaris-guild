import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

export const metadata: Metadata = {
  title: "Terms of Service | LUNARIS Guild Portal & Discord Bot",
  description: "Terms of Service for the Lunaris Guild Member Portal and LUNARIS Discord Bot."
};

export default function TermsOfServicePage() {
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
            <span className="text-xs text-slate-500">· Terms of Service</span>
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
              Terms of Service
            </h1>
            <p className="mt-1 text-xs text-slate-400">
              Applies to the Lunaris Guild Member Portal (lunaris-guild.online) and the LUNARIS Discord Bot · Last Updated: November 2026
            </p>
          </div>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              1. Acceptance & Eligibility
            </h2>
            <p>
              By accessing the Lunaris Guild Member Portal (<span className="font-mono text-slate-200">lunaris-guild.online</span>) or using the <span className="font-mono text-slate-200">LUNARIS Bot</span> on Discord, you agree to these Terms of Service. Access to the member portal and bot features is restricted to verified members and officers of the Lunaris guild. If you leave the guild or your roster status is changed to Inactive or Retired, your portal access is automatically revoked.
            </p>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              2. Account & Sign-In Security
            </h2>
            <ul className="list-disc pl-5 space-y-1.5 text-slate-300">
              <li>
                One-time login links, 6-digit PIN codes, and web passwords generated through the <span className="font-mono text-slate-200">#member-portal</span> channel in Discord are strictly for your personal guild account.
              </li>
              <li>
                Do not share your login links, PIN codes, or password with anyone outside your account, and do not share internal party lineups or guild roster information with non-members.
              </li>
            </ul>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              3. Acceptable Use of Portal & Discord Bot Features
            </h2>
            <ul className="list-disc pl-5 space-y-1.5 text-slate-300">
              <li>
                <span className="font-semibold text-white">Accurate Submissions:</span> Character stats, equipment levels, and uploaded screenshots must reflect your actual unbuffed in-game character stats. Submitting altered or falsified screenshots is prohibited.
              </li>
              <li>
                <span className="font-semibold text-white">Guild Auction & Attendance:</span> Auction item requests, event attendance signups, and absence notices must be submitted honestly and in accordance with guild rules.
              </li>
              <li>
                <span className="font-semibold text-white">System Integrity:</span> Do not attempt to spam bot commands, bypass rate limits, probe API endpoints, or interfere with the operation of the web portal or Discord bot.
              </li>
            </ul>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              4. Service Availability & Modifications
            </h2>
            <p>
              The portal and Discord bot are provided on an &ldquo;as-is&rdquo; basis for guild coordination. Guild leadership may update features, reset auction queues, adjust party assignments, or restrict access at any time as needed for guild management.
            </p>
          </section>

          <section className="space-y-2 text-xs sm:text-sm leading-relaxed text-slate-300">
            <h2 className="text-sm sm:text-base font-semibold text-white">
              5. Non-Affiliation Disclaimer
            </h2>
            <p>
              Lunaris is an independent player community. Neither the Lunaris Guild Member Portal nor the LUNARIS Discord Bot is affiliated with, endorsed by, or sponsored by Gravity Co., Ltd. or Discord Inc. All game names, classes, and item references belong to their respective owners.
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
            <Link href="/privacy" className="hover:text-slate-300 transition">
              Privacy Policy
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
