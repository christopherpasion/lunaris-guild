"use client";

import React, { useEffect, useState } from "react";
import type { AuthUser } from "@/src/lib/auth";
import { AuthView } from "@/src/components/AuthView";
import { CalamityZoneView } from "@/src/components/CalamityZoneView";

export default function CalamityZonePage() {
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [isCheckingAuth, setIsCheckingAuth] = useState(true);

  useEffect(() => {
    let mounted = true;
    async function checkSession() {
      try {
        const res = await fetch("/api/auth/me", { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          if (mounted && data.user) {
            setAuthUser(data.user);
          } else if (mounted) {
            setAuthUser(null);
          }
        } else if (mounted) {
          setAuthUser(null);
        }
      } catch {
        if (mounted) {
          setAuthUser(null);
        }
      } finally {
        if (mounted) {
          setIsCheckingAuth(false);
        }
      }
    }
    void checkSession();
    return () => {
      mounted = false;
    };
  }, []);

  const handleSignOut = async () => {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } catch {}
    setAuthUser(null);
  };

  if (isCheckingAuth) {
    return (
      <div className="min-h-screen bg-[#050811] flex flex-col items-center justify-center text-slate-300 font-mono text-xs">
        <div className="flex items-center gap-3">
          <div className="w-4 h-4 border-2 border-amber-400 border-t-transparent rounded-full animate-spin" />
          <span>Checking your session...</span>
        </div>
      </div>
    );
  }

  if (!authUser) {
    return <AuthView redirectPath="/cz" onSuccess={(user) => setAuthUser(user)} />;
  }

  return (
    <main className="min-h-screen w-full bg-[#050811] text-slate-100">
      <CalamityZoneView currentUser={authUser} standalone={true} onSignOut={handleSignOut} />
    </main>
  );
}
