import { GET as getMembers } from "@/app/api/members/route";

export const dynamic = "force-dynamic";

export async function GET(request?: Request) {
  return getMembers(request);
}
