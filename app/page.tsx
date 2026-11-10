import { cookies } from "next/headers";
import { LunarisCommandCenter } from "@/src/components/LunarisCommandCenter";
import {
  SESSION_COOKIE_NAME,
  validateServerSession,
  type AuthUser
} from "@/src/lib/auth";
import { supabase } from "@/src/lib/supabase";

export const dynamic = "force-dynamic";

export default async function Home() {
  let initialUser: AuthUser | null = null;
  let shouldRevalidateAuth = false;

  try {
    const cookieStore = await cookies();
    const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;

    if (token) {
      const session = await validateServerSession({
        token,
        supabaseClient: supabase,
        revalidateDiscord: false
      });

      if (session.ok && session.user) {
        initialUser = session.user;
        shouldRevalidateAuth = true;
      }
    }
  } catch {
    initialUser = null;
    shouldRevalidateAuth = false;
  }

  return (
    <LunarisCommandCenter
      initialUser={initialUser}
      initialAuthChecked={true}
      shouldRevalidateAuth={shouldRevalidateAuth}
    />
  );
}
