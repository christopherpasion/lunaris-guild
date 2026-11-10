import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { RosterView, type RosterViewProps } from "@/src/features/roster/RosterView";
import { AttendanceView } from "@/src/features/attendance/AttendanceView";
import type { Member, Event, RosterRaid, ClassBenchmark, AttendanceRecord } from "@/src/types";

// Minimal stateful React 18 dispatcher harness for invoking real component handlers in Vitest node env
function mountFunctionComponent<P extends object>(
  Component: (props: P) => React.ReactElement | null,
  initialProps: P
) {
  const internals = (React as any).__SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED;
  const states: any[] = [];
  const refs: Array<{ current: any }> = [];
  const memos: Array<{ deps: any[] | undefined; value: any }> = [];
  const effects: Array<{ deps: any[] | undefined; create: () => void | (() => void); cleanup?: void | (() => void) }> = [];

  let currentProps = initialProps;
  let lastTree: React.ReactElement | null = null;

  const depsChanged = (prev: any[] | undefined, next: any[] | undefined) => {
    if (!prev || !next || prev.length !== next.length) return true;
    for (let i = 0; i < prev.length; i++) {
      if (!Object.is(prev[i], next[i])) return true;
    }
    return false;
  };

  const render = (nextProps?: P) => {
    if (nextProps) currentProps = nextProps;
    let stateIdx = 0;
    let refIdx = 0;
    let memoIdx = 0;
    let effectIdx = 0;
    const pendingEffects: Array<{ idx: number; create: () => void | (() => void) }> = [];

    const prevDispatcher = internals.ReactCurrentDispatcher.current;
    internals.ReactCurrentDispatcher.current = {
      useState(initial: any) {
        const idx = stateIdx++;
        if (!(idx in states)) {
          states[idx] = typeof initial === "function" ? initial() : initial;
        }
        const setState = (action: any) => {
          states[idx] = typeof action === "function" ? action(states[idx]) : action;
        };
        return [states[idx], setState];
      },
      useRef(initial: any) {
        const idx = refIdx++;
        if (!refs[idx]) {
          refs[idx] = { current: initial };
        }
        return refs[idx];
      },
      useMemo(factory: () => any, deps?: any[]) {
        const idx = memoIdx++;
        if (!memos[idx] || depsChanged(memos[idx].deps, deps)) {
          memos[idx] = { deps, value: factory() };
        }
        return memos[idx].value;
      },
      useCallback(cb: any, deps?: any[]) {
        const idx = memoIdx++;
        if (!memos[idx] || depsChanged(memos[idx].deps, deps)) {
          memos[idx] = { deps, value: cb };
        }
        return memos[idx].value;
      },
      useEffect(create: () => void | (() => void), deps?: any[]) {
        const idx = effectIdx++;
        if (!effects[idx] || depsChanged(effects[idx].deps, deps)) {
          effects[idx] = { ...effects[idx], deps, create };
          pendingEffects.push({ idx, create });
        }
      }
    };

    try {
      lastTree = Component(currentProps);
    } finally {
      internals.ReactCurrentDispatcher.current = prevDispatcher;
    }

    for (const eff of pendingEffects) {
      if (typeof effects[eff.idx]?.cleanup === "function") {
        (effects[eff.idx].cleanup as () => void)();
      }
      effects[eff.idx].cleanup = eff.create();
    }

    return lastTree;
  };

  render();

  return {
    rerender: render,
    getTree: () => lastTree,
    unmount: () => {
      for (const eff of effects) {
        if (typeof eff?.cleanup === "function") eff.cleanup();
      }
    }
  };
}

function findElements(
  node: any,
  predicate: (el: React.ReactElement<any>) => boolean,
  acc: Array<React.ReactElement<any>> = []
): Array<React.ReactElement<any>> {
  if (!node) return acc;
  if (Array.isArray(node)) {
    for (const item of node) findElements(item, predicate, acc);
    return acc;
  }
  if (typeof node === "object" && "type" in node && "props" in node) {
    if (predicate(node)) acc.push(node);
    if (node.props?.children) {
      findElements(node.props.children, predicate, acc);
    }
  }
  return acc;
}

function textOf(node: any): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (typeof node === "object" && node.props?.children !== undefined) {
    return textOf(node.props.children);
  }
  return "";
}

function createEmptyRaids(): RosterRaid[] {
  return [
    {
      id: "elite",
      name: "Elite Team",
      parties: [
        {
          id: "elite-party-1",
          number: 1,
          slots: [
            { id: "elite-p1-s1", role: "DPS", locked: false },
            { id: "elite-p1-s2", role: "Healer", locked: false },
            { id: "elite-p1-s3", role: "Support", locked: false },
            { id: "elite-p1-s4", role: "All-Rounder", locked: false },
            { id: "elite-p1-s5", role: "DPS", locked: false }
          ],
          strength: 0,
          warnings: []
        }
      ]
    },
    {
      id: "sub",
      name: "Sub Team",
      parties: []
    }
  ];
}

const sampleMember: Member = {
  id: "11111111-1111-4111-8111-111111111111",
  ign: "SayMyNamE",
  discord: "saymyname",
  discordId: "1234567890",
  mainClass: "Bard",
  role: "Support",
  status: "Active",
  buildType: "Support",
  joinDate: "2026-01-01",
  rank: "Member",
  mainTeamAssignment: "Sub Raid 1",
  notes: "",
  attendanceScore: 95,
  allocationScore: 92,
  performanceScore: 90,
  stats: {}
};

const futureIso1 = new Date(Date.now() + 12 * 3600 * 1000).toISOString();
const futureIso2 = new Date(Date.now() + 60 * 3600 * 1000).toISOString();

const sampleEvents: Event[] = [
  {
    id: "e070bb57-e8d4-4bc7-972d-94f4e0b45394",
    name: "Guild League (2026-11-05)",
    type: "Guild League",
    startsAt: futureIso1,
    teamSize: 60,
    partyCount: 12,
    attendanceRequirement: 80
  },
  {
    id: "f180cc68-f9e5-4cd8-883e-85a5f1c56405",
    name: "Guild League (2026-11-07)",
    type: "Guild League",
    startsAt: futureIso2,
    teamSize: 60,
    partyCount: 12,
    attendanceRequirement: 80
  }
];

describe("RosterView OCC Revision Lifecycle, Event Sync, Draft Recovery & Attendance OCC Sync", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it("1. sends expectedRevision on Save Lineup and advances revision on consecutive saves", async () => {
    const fetchCalls: Array<{ url: string; body?: any }> = [];
    let currentServerRev = 1;

    globalThis.fetch = vi.fn(async (input: any, init?: any) => {
      const url = String(input);
      const parsedBody = init?.body ? JSON.parse(init.body) : undefined;
      fetchCalls.push({ url, body: parsedBody });

      if (url === "/api/roster/save") {
        currentServerRev += 1;
        return new Response(
          JSON.stringify({
            success: true,
            eventId: parsedBody.eventId,
            rosterId: "roster-uuid-1",
            revision: currentServerRev,
            updatedAt: "2026-11-05T05:00:00.000Z"
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }

      return new Response(JSON.stringify({ success: true, activeOfficers: [], activities: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" }
      });
    }) as any;

    let trackedMeta: RosterViewProps["loadedRosterMeta"] = {
      eventId: sampleEvents[0].id,
      rosterId: "roster-uuid-1",
      revision: 1
    };

    const setMeta: NonNullable<RosterViewProps["onRosterRevisionChange"]> = (next) => {
      trackedMeta = typeof next === "function" ? next(trackedMeta ?? null) : next;
    };

    const baseProps: RosterViewProps = {
      authUser: { id: "admin-1", ign: "OfficerOne", username: "OfficerOne", role: "admin" } as any,
      guildMembers: [sampleMember],
      classBenchmarks: [] as ClassBenchmark[],
      guildEvents: sampleEvents,
      rosters: createEmptyRaids(),
      setRosters: vi.fn(),
      rosterLocked: false,
      setRosterLocked: vi.fn(),
      warMode: "GL",
      loadedRosterMeta: trackedMeta,
      onRosterRevisionChange: setMeta,
      onSyncFromSupabase: vi.fn().mockResolvedValue(undefined)
    };

    const mounted = mountFunctionComponent(RosterView, baseProps);

    // Find the real "Save Lineup" button in RosterView's rendered element tree
    const saveBtn1 = findElements(
      mounted.getTree(),
      (el) => el.type === "button" && textOf(el).includes("Save Lineup")
    )[0];
    expect(saveBtn1).toBeDefined();

    // First save: must send expectedRevision: 1
    await saveBtn1.props.onClick();

    const saveCallsAfterFirst = fetchCalls.filter((c) => c.url === "/api/roster/save");
    expect(saveCallsAfterFirst).toHaveLength(1);
    expect(saveCallsAfterFirst[0].body.expectedRevision).toBe(1);
    expect(trackedMeta?.revision).toBe(2);

    // Re-render with updated trackedMeta and click Save Lineup a SECOND time
    mounted.rerender({ ...baseProps, loadedRosterMeta: trackedMeta });
    const saveBtn2 = findElements(
      mounted.getTree(),
      (el) =>
        el.type === "button" &&
        (textOf(el).includes("Save Lineup") || textOf(el).includes("Saved"))
    )[0];
    await saveBtn2.props.onClick();

    const saveCallsAfterSecond = fetchCalls.filter((c) => c.url === "/api/roster/save");
    expect(saveCallsAfterSecond).toHaveLength(2);
    expect(saveCallsAfterSecond[1].body.expectedRevision).toBe(2);
    expect(trackedMeta?.revision).toBe(3);

    mounted.unmount();
  });

  it("2. hydrates expectedRevision from /api/roster/current when loadedRosterMeta is initially null", async () => {
    const saveBodies: any[] = [];

    globalThis.fetch = vi.fn(async (input: any, init?: any) => {
      const url = String(input);
      if (url.startsWith("/api/roster/current")) {
        return new Response(
          JSON.stringify({
            success: true,
            event: { id: sampleEvents[0].id },
            roster: { id: "roster-hydrated", revision: 4 }
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url === "/api/roster/save") {
        const parsed = JSON.parse(init.body);
        saveBodies.push(parsed);
        return new Response(
          JSON.stringify({
            success: true,
            eventId: parsed.eventId,
            rosterId: "roster-hydrated",
            revision: 5
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ success: true, activeOfficers: [], activities: [] }), {
        status: 200
      });
    }) as any;

    const onRosterRevisionChange = vi.fn();
    const mounted = mountFunctionComponent(RosterView, {
      authUser: { id: "admin-1", ign: "OfficerOne", username: "OfficerOne", role: "admin" } as any,
      guildMembers: [sampleMember],
      classBenchmarks: [],
      guildEvents: sampleEvents,
      rosters: createEmptyRaids(),
      setRosters: vi.fn(),
      rosterLocked: false,
      setRosterLocked: vi.fn(),
      warMode: "GL",
      loadedRosterMeta: null,
      onRosterRevisionChange
    });

    const saveBtn = findElements(
      mounted.getTree(),
      (el) => el.type === "button" && textOf(el).includes("Save Lineup")
    )[0];
    await saveBtn.props.onClick();

    expect(saveBodies).toHaveLength(1);
    expect(saveBodies[0].expectedRevision).toBe(4);
    expect(onRosterRevisionChange).toHaveBeenLastCalledWith({
      eventId: sampleEvents[0].id,
      rosterId: "roster-hydrated",
      revision: 5
    });

    mounted.unmount();
  });

  it("3. surfaces explicit Reload Latest & Overwrite Server actions on 409 conflict and retries with serverRevision", async () => {
    const saveBodies: any[] = [];
    let attempt = 0;

    globalThis.fetch = vi.fn(async (input: any, init?: any) => {
      const url = String(input);
      if (url === "/api/roster/save") {
        attempt += 1;
        const parsed = JSON.parse(init.body);
        saveBodies.push(parsed);
        if (attempt === 1) {
          return new Response(
            JSON.stringify({
              success: false,
              conflict: true,
              error: "The lineup was updated by another officer.",
              serverRevision: 7
            }),
            { status: 409, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify({
            success: true,
            eventId: parsed.eventId,
            rosterId: "roster-uuid-1",
            revision: 8
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ success: true, activeOfficers: [], activities: [] }), {
        status: 200
      });
    }) as any;

    const props: RosterViewProps = {
      authUser: { id: "admin-1", ign: "OfficerOne", username: "OfficerOne", role: "admin" } as any,
      guildMembers: [sampleMember],
      classBenchmarks: [],
      guildEvents: sampleEvents,
      rosters: createEmptyRaids(),
      setRosters: vi.fn(),
      rosterLocked: false,
      setRosterLocked: vi.fn(),
      warMode: "GL",
      loadedRosterMeta: { eventId: sampleEvents[0].id, rosterId: "roster-uuid-1", revision: 5 },
      onRosterRevisionChange: vi.fn()
    };

    const mounted = mountFunctionComponent(RosterView, props);
    const saveBtn = findElements(
      mounted.getTree(),
      (el) => el.type === "button" && textOf(el).includes("Save Lineup")
    )[0];
    await saveBtn.props.onClick();

    // Re-render to inspect conflict banner actions
    mounted.rerender();
    const overwriteBtn = findElements(
      mounted.getTree(),
      (el) => el.type === "button" && textOf(el).includes("Overwrite Server (Rev 7)")
    )[0];
    const reloadBtn = findElements(
      mounted.getTree(),
      (el) => el.type === "button" && textOf(el).includes("Reload Latest")
    )[0];

    expect(overwriteBtn).toBeDefined();
    expect(reloadBtn).toBeDefined();

    // Officer explicitly clicks Overwrite Server (Rev 7)
    await overwriteBtn.props.onClick();

    expect(saveBodies).toHaveLength(2);
    expect(saveBodies[0].expectedRevision).toBe(5);
    expect(saveBodies[1].expectedRevision).toBe(7);

    mounted.unmount();
  });

  it("4. invokes onSyncFromSupabase(nextEventId) when officer switches the Guild Event dropdown", () => {
    globalThis.fetch = vi.fn(async () =>
      new Response(JSON.stringify({ success: true, activeOfficers: [], activities: [] }), { status: 200 })
    ) as any;

    const onSyncFromSupabase = vi.fn().mockResolvedValue(undefined);
    const mounted = mountFunctionComponent(RosterView, {
      authUser: { id: "admin-1", ign: "OfficerOne", username: "OfficerOne", role: "admin" } as any,
      guildMembers: [sampleMember],
      classBenchmarks: [],
      guildEvents: sampleEvents,
      rosters: createEmptyRaids(),
      setRosters: vi.fn(),
      rosterLocked: false,
      setRosterLocked: vi.fn(),
      warMode: "GL",
      loadedRosterMeta: { eventId: sampleEvents[0].id, rosterId: "roster-uuid-1", revision: 1 },
      onSyncFromSupabase
    });

    const eventSelect = findElements(
      mounted.getTree(),
      (el) => el.type === "select" && el.props?.value === sampleEvents[0].id
    )[0];
    expect(eventSelect).toBeDefined();

    eventSelect.props.onChange({ target: { value: sampleEvents[1].id } });
    expect(onSyncFromSupabase).toHaveBeenCalledWith(sampleEvents[1].id);

    mounted.unmount();
  });

  it("5. renders cleanly in SSR and enforces OCC contracts in RosterView.tsx and AttendanceView.tsx", () => {
    const html = renderToStaticMarkup(
      <RosterView
        authUser={{ id: "admin-1", ign: "OfficerOne", username: "OfficerOne", role: "admin" } as any}
        guildMembers={[sampleMember]}
        classBenchmarks={[]}
        guildEvents={sampleEvents}
        rosters={createEmptyRaids()}
        setRosters={() => {}}
        rosterLocked={false}
        setRosterLocked={() => {}}
        warMode="GL"
        loadedRosterMeta={{ eventId: sampleEvents[0].id, rosterId: "r-1", revision: 2 }}
      />
    );
    expect(html).toContain("Save Lineup");

    const attHtml = renderToStaticMarkup(
      <AttendanceView
        guildEvents={sampleEvents}
        guildMembers={[sampleMember]}
        attendanceRecords={[] as AttendanceRecord[]}
        setAttendanceRecords={() => {}}
      />
    );
    expect(attHtml).toContain("SayMyNamE");

    // Verify source contracts so expectedRevision & serverUpdatedAt cannot regress silently
    const rosterSrc = fs.readFileSync(
      path.resolve(process.cwd(), "src/features/roster/RosterView.tsx"),
      "utf-8"
    );
    expect(rosterSrc).toContain("const expectedRevision = await resolveExpectedRevision(");
    expect(rosterSrc).toContain("commitRosterMeta({");
    expect(rosterSrc).toContain("Overwrite Server (Rev");

    const attendanceSrc = fs.readFileSync(
      path.resolve(process.cwd(), "src/features/attendance/AttendanceView.tsx"),
      "utf-8"
    );
    expect(attendanceSrc).toContain("const serverUpdatedAt = data?.record?.updated_at || data?.record?.updatedAt;");
    expect(attendanceSrc).toContain("recordedAt: serverUpdatedAt");
  });
});
