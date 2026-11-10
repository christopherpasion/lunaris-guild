export type { AuthUser } from "@/src/lib/auth";

export type ClassName =
  | "Lord Knight"
  | "Paladin"
  | "High Wizard"
  | "Professor"
  | "Druid"
  | "Sniper"
  | "Bard"
  | "Dancer"
  | "High Priest"
  | "Champion"
  | "Assassin X"
  | "Stalker"
  | "Whitesmith"
  | "Creator"
  | "Rebel";

export type RoleName =
  | "Healer"
  | "All-Rounder"
  | "DPS"
  | "Support"
  | "Breaker";

export type MemberStatus = "Active" | "Inactive" | "Retired";

export type WarMode = "GL" | "WOE";

export type AttendanceStatus =
  | "Confirmed"
  | "Excused"
  | "Late"
  | "No Show"
  | "AFK"
  | "Unavailable"
  | "Undecided"
  | "RSVP";

export type Grade = "S" | "A" | "B" | "C" | "Needs Improvement";

export type StatBlock = Record<string, number>;

export interface Member {
  id: string;
  ign: string;
  discord: string;
  discordId: string;
  mainClass: ClassName;
  secondaryClass?: ClassName;
  buildType: string;
  joinDate: string;
  rank: "Guild Leader" | "Officer" | "Core" | "Member" | "Trial" | "Leadership";
  status: MemberStatus;
  mainTeamAssignment: "Elite" | "Sub Raid 1" | "Sub Raid 2" | "Bench";
  notes: string;
  role: RoleName;
  stats: StatBlock;
  attendanceScore: number;
  allocationScore: number;
  performanceScore: number;
  hasUltimate?: boolean;
  hasHydra?: boolean;
  hasSkelWorker?: boolean;
  censusResponse?: string;
  previousIgns?: string[];
  pendingProofUrl?: string | null;
  pendingProofUrls?: string[];
  pendingProofCapturedAt?: string | null;
  pendingStats?: StatBlock | null;
}

export interface BenchmarkRequirement {
  key: string;
  label: string;
  min: number;
  recommended: number;
  weight: number;
  priority: "Critical" | "High" | "Medium";
}

export interface ClassBenchmark {
  id: string;
  className: ClassName;
  buildType: string;
  role: RoleName;
  requirements: BenchmarkRequirement[];
  isApproved?: boolean;
}

export interface RequirementResult extends BenchmarkRequirement {
  actual: number;
  ratio: number;
  passed: boolean;
}

export interface MemberBenchmarkScore {
  member: Member;
  score: number;
  grade: Grade;
  missingCritical: number;
  results: RequirementResult[];
}

export interface Event {
  id: string;
  name: string;
  type: "Guild League" | "Emperium Overrun" | "WoE" | "Raid" | "PvP";
  startsAt: string;
  teamSize: number;
  partyCount: number;
  attendanceRequirement: number;
}

export interface AttendanceRecord {
  memberId: string;
  memberIgn?: string;
  eventId: string;
  recordedAt: string | null;
  status?: AttendanceStatus | null;
  beforeStatus?: "Confirmed" | "Excused" | "Unavailable" | "Undecided" | null;
  duringStatus: AttendanceStatus | null;
  note?: string;
  penalty: number;
  penaltyCount: number;
}

export interface RosterSlot {
  id: string;
  role: RoleName;
  member?: Member;
  score?: number;
  locked?: boolean;
}

export interface RosterParty {
  id: string;
  number: number;
  slots: RosterSlot[];
  warnings: string[];
  strength: number;
}

export interface RosterRaid {
  id: string;
  name: "Elite Team" | "Sub Team";
  parties: RosterParty[];
}

export interface RosterPlan {
  raids: RosterRaid[];
  excluded: Member[];
  generatedAt: string;
}

export interface AuctionItem {
  id: string;
  eventId: string;
  name: string;
  category: string;
  quantity: number;
  priorityClasses: ClassName[];
  minBid: number;
  maxBid: number;
  perMemberLimit: number;
  eventRestriction?: string;
}

export interface Allocation {
  id: string;
  memberId: string;
  itemName: string;
  eventId: string;
  allocatedAt: string;
  value: number;
}

export interface BidEligibility {
  member: Member;
  item: AuctionItem;
  eligible: boolean;
  priority: number;
  reason: string;
  recentWins: number;
  totalWins: number;
}
