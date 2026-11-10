import type {
  Allocation,
  AttendanceRecord,
  AuctionItem,
  ClassBenchmark,
  ClassName,
  Event,
  Member,
  RoleName,
  StatBlock
} from "@/src/types";

const memberRosterByClass: Record<ClassName, string[]> = {
  "Lord Knight": [
    "Chona",
    "MurderIntent",
    "MethoD",
    "Tangkuloy",
    "DORKing",
    "watzupboi",
    "Remorse",
    "aw3w",
    "lmuZak",
    "KARGADOR",
    "Antimo",
    "Gahi",
    "LiMiTLeSs",
    "GojouW"
  ],
  Paladin: [],
  "High Wizard": [
    "dems",
    "meowi",
    "Shiriaru",
    "Neo-Queen",
    "Damon",
    "VII",
    "Ayza",
    "Jot",
    "eukarie_",
    "Handsome",
    "Bellingham",
    "zeepeezero"
  ],
  Professor: [],
  Druid: [],
  Sniper: [
    "Tey",
    "Zet",
    "Zagatto",
    "S7",
    "HaizeN",
    "JakeGaming",
    "Rickedd",
    "WarZone-RO",
    "Chimken",
    "Eyaa",
    "xBeerGinx",
    "Jabowski",
    "MarcoPogi",
    "PetWussy69",
    "Zerine",
    "Yuki-",
    "XioyanXioxio",
    "MoneyGha",
    "Endmin",
    "Chickenjoyce",
    "How2PlayROW",
    "xWaF",
    "필KID",
    "SIKECIL",
    "Ingrata",
    "Caerus",
    "Terashima",
    "Geoffrey",
    "BAHOGBILAT",
    "LUKAS12",
    "Alamat",
    "MerGAMING",
    "Isabeccannie",
    "GojoSaturday",
    "Mmmmmmm",
    "Arim",
    "LucuLucuan",
    "ARKI",
    "Lapits",
    "Notopup",
    "Smoothy98",
    "Aaverium",
    "Eleven",
    "Hela",
    "SUNKING",
    "NYXz",
    "AEsirSIG"
  ],
  Bard: [],
  Dancer: [],
  "High Priest": [
    "HealKita",
    "AshGG",
    "ShadowGaming",
    "Elyna",
    "Ava018",
    "Lurker",
    "Lanzhu",
    "GLOCKY",
    "Hell",
    "happypluto",
    "winito",
    "Gibran",
    "Alpheos",
    "Chinita",
    "Company",
    "Penshoppe",
    "ADOLF-HEALER",
    "Amethyst",
    "Audz",
    "Helios-",
    "Zzzephyy",
    "lea"
  ],
  Champion: [],
  "Assassin X": [
    "VooDoo",
    "Chioo",
    "TheaMabangis",
    "Durin",
    "One~Piece",
    "THEPizza",
    "MiTZuHa",
    "MartiNa",
    "Vicious",
    "CutieMoon",
    "Zell",
    "RCmejing",
    "Jivs"
  ],
  Stalker: [],
  Whitesmith: [
    "Sanemi",
    "ShadowQueen",
    "Braulio"
  ],
  Creator: [],
  Rebel: [
    "HikaruRin",
    "Noctis",
    "Kite",
    "Liei",
    "김몽망",
    "Aedan87",
    "chuv",
    "Sidapa",
    "TotoyBrown",
    "Smack",
    "NPA好KALBO",
    "XenGr",
    "Yahoo",
    "YenTa4",
    "All-slot",
    "Potchii",
    "RedHood",
    "Atot",
    "Barcybub",
    "Zyno",
    "emy",
    "GillGill"
  ]
};

const buildTypeByClass: Record<ClassName, string> = {
  "Lord Knight": "Frontline Tank",
  Paladin: "Tank",
  "High Wizard": "Arcane Control",
  Professor: "Magic Support",
  Druid: "Arcanist",
  Sniper: "Ranged DPS",
  Bard: "Song Support",
  Dancer: "Dance Support",
  "High Priest": "Support Healer",
  Champion: "Asura DPS",
  "Assassin X": "Burst DPS",
  Stalker: "Disruption DPS",
  Whitesmith: "Breaker Utility",
  Creator: "Alchemy DPS",
  Rebel: "Gunslinger DPS"
};

const roleByClass: Record<ClassName, RoleName> = {
  "Lord Knight": "All-Rounder",
  Paladin: "All-Rounder",
  "High Wizard": "DPS",
  Professor: "Support",
  Druid: "DPS",
  Sniper: "DPS",
  Bard: "Support",
  Dancer: "Support",
  "High Priest": "Healer",
  Champion: "DPS",
  "Assassin X": "DPS",
  Stalker: "DPS",
  Whitesmith: "All-Rounder",
  Creator: "DPS",
  Rebel: "DPS"
};

const defaultStatsByClass: Record<ClassName, StatBlock> = {
  "Lord Knight": {
    hp: 920000,
    survivability: 8800,
    pvpReduction: 3400,
    patk: 7200,
    speed: 2400
  },
  Paladin: {},
  "High Wizard": {
    matk: 9000,
    control: 8800,
    ignoreMdef: 560,
    hp: 660000,
    debuffResistance: 2900
  },
  Professor: {},
  Druid: {},
  Sniper: {
    patk: 8500,
    sustainedDps: 9000,
    critRate: 180,
    speed: 3400,
    hp: 650000
  },
  Bard: {},
  Dancer: {},
  "High Priest": {
    healPower: 9000,
    survivability: 8000,
    hp: 760000,
    debuffResistance: 3200,
    speed: 2600
  },
  Champion: {},
  "Assassin X": {
    patk: 9200,
    burstDamage: 9800,
    ignorePdef: 2100,
    speed: 3200,
    hp: 700000
  },
  Stalker: {},
  Whitesmith: {
    patk: 8600,
    breakerPower: 9300,
    utility: 8200,
    hp: 740000,
    pvpReduction: 3100
  },
  Creator: {},
  Rebel: {
    patk: 8800,
    sustainedDps: 9200,
    burstDamage: 8400,
    speed: 3300,
    pvpReduction: 2900
  }
};

function makeMemberId(index: number) {
  return `member-${String(index + 1).padStart(3, "0")}`;
}

function buildMembersFromRoster(rosterByClass: Record<ClassName, string[]>): Member[] {
  const seen = new Set<string>();
  const members: Member[] = [];

  (Object.keys(rosterByClass) as ClassName[]).forEach((className) => {
    rosterByClass[className].forEach((rawIgn) => {
      const ign = rawIgn.trim();
      const duplicateKey = ign.toLowerCase();
      if (!ign || seen.has(duplicateKey)) return;
      seen.add(duplicateKey);
      members.push({
        id: makeMemberId(members.length),
        ign,
        discord: "",
        discordId: "",
        mainClass: className,
        buildType: buildTypeByClass[className],
        joinDate: "2026-06-04",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: roleByClass[className],
        stats: defaultStatsByClass[className],
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 100
      });
    });
  });

  return members;
}

export const members: Member[] = buildMembersFromRoster(memberRosterByClass);

const coreBenchmarks: ClassBenchmark[] = [
  {
    id: "bench-priest",
    className: "High Priest",
    buildType: "Support Healer",
    role: "Healer",
    requirements: [
      { key: "healPower", label: "Heal Power", min: 7500, recommended: 9000, weight: 30, priority: "Critical" },
      { key: "survivability", label: "Survivability", min: 6500, recommended: 8000, weight: 25, priority: "High" },
      { key: "hp", label: "HP", min: 600000, recommended: 760000, weight: 20, priority: "High" },
      { key: "debuffResistance", label: "Debuff Resistance", min: 2500, recommended: 3200, weight: 15, priority: "Medium" },
      { key: "speed", label: "Speed", min: 2100, recommended: 2600, weight: 10, priority: "Medium" }
    ]
  },
  {
    id: "bench-knight",
    className: "Lord Knight",
    buildType: "Frontline Tank",
    role: "All-Rounder",
    requirements: [
      { key: "hp", label: "HP", min: 760000, recommended: 920000, weight: 30, priority: "Critical" },
      { key: "survivability", label: "Survivability", min: 7200, recommended: 8800, weight: 25, priority: "High" },
      { key: "pvpReduction", label: "PvP Reduction", min: 2700, recommended: 3400, weight: 20, priority: "High" },
      { key: "patk", label: "Physical Attack", min: 5800, recommended: 7200, weight: 15, priority: "Medium" },
      { key: "speed", label: "Speed", min: 1900, recommended: 2400, weight: 10, priority: "Medium" }
    ]
  },
  {
    id: "bench-wizard",
    className: "High Wizard",
    buildType: "Arcane Control",
    role: "DPS",
    requirements: [
      { key: "matk", label: "Magic Attack", min: 7400, recommended: 9000, weight: 30, priority: "Critical" },
      { key: "control", label: "Control", min: 7200, recommended: 8800, weight: 25, priority: "High" },
      { key: "ignoreMdef", label: "Ignore MDEF", min: 420, recommended: 560, weight: 20, priority: "High" },
      { key: "hp", label: "HP", min: 520000, recommended: 660000, weight: 15, priority: "Medium" },
      { key: "debuffResistance", label: "Debuff Resistance", min: 2200, recommended: 2900, weight: 10, priority: "Medium" }
    ]
  },
  {
    id: "bench-hunter",
    className: "Sniper",
    buildType: "Ranged DPS",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Physical Attack", min: 7000, recommended: 8500, weight: 25, priority: "Critical" },
      { key: "sustainedDps", label: "Sustained DPS", min: 7600, recommended: 9000, weight: 25, priority: "Critical" },
      { key: "critRate", label: "Crit Rate", min: 145, recommended: 180, weight: 20, priority: "High" },
      { key: "speed", label: "Speed", min: 2800, recommended: 3400, weight: 15, priority: "High" },
      { key: "hp", label: "HP", min: 520000, recommended: 650000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "bench-assassin",
    className: "Assassin X",
    buildType: "Burst DPS",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Physical Attack", min: 7600, recommended: 9200, weight: 25, priority: "Critical" },
      { key: "burstDamage", label: "Burst Damage", min: 8200, recommended: 9800, weight: 30, priority: "Critical" },
      { key: "ignorePdef", label: "Ignore PDEF", min: 1650, recommended: 2100, weight: 20, priority: "High" },
      { key: "speed", label: "Speed", min: 2600, recommended: 3200, weight: 15, priority: "High" },
      { key: "hp", label: "HP", min: 560000, recommended: 700000, weight: 10, priority: "Medium" }
    ]
  },
  {
    id: "bench-blacksmith",
    className: "Whitesmith",
    buildType: "Breaker Utility",
    role: "All-Rounder",
    requirements: [
      { key: "patk", label: "Physical Attack", min: 7000, recommended: 8600, weight: 25, priority: "High" },
      { key: "breakerPower", label: "Breaker Power", min: 7600, recommended: 9300, weight: 30, priority: "Critical" },
      { key: "utility", label: "Utility", min: 6500, recommended: 8200, weight: 20, priority: "High" },
      { key: "hp", label: "HP", min: 600000, recommended: 740000, weight: 15, priority: "Medium" },
      { key: "pvpReduction", label: "PvP Reduction", min: 2400, recommended: 3100, weight: 10, priority: "Medium" }
    ]
  },
  {
    id: "bench-rebel",
    className: "Rebel",
    buildType: "Gunslinger DPS",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Physical Attack", min: 7200, recommended: 8800, weight: 25, priority: "Critical" },
      { key: "sustainedDps", label: "Sustained DPS", min: 7600, recommended: 9200, weight: 25, priority: "Critical" },
      { key: "burstDamage", label: "Burst Damage", min: 6800, recommended: 8400, weight: 20, priority: "High" },
      { key: "speed", label: "Speed", min: 2600, recommended: 3300, weight: 15, priority: "High" },
      { key: "pvpReduction", label: "PvP Reduction", min: 2200, recommended: 2900, weight: 15, priority: "Medium" }
    ]
  }
];

const benchmarkParents: Array<[ClassName, ClassName]> = [
  ["Paladin", "Lord Knight"],
  ["Professor", "High Wizard"],
  ["Druid", "High Wizard"],
  ["Bard", "Sniper"],
  ["Dancer", "Sniper"],
  ["Champion", "High Priest"],
  ["Stalker", "Assassin X"],
  ["Creator", "Whitesmith"]
];

export const benchmarks: ClassBenchmark[] = [
  ...coreBenchmarks,
  ...benchmarkParents.map(([className, parentClass]) => {
    const parent = coreBenchmarks.find((entry) => entry.className === parentClass)!;
    return {
      ...parent,
      id: `bench-${className.toLowerCase().replace(/\s+/g, "-")}`,
      className,
      buildType: buildTypeByClass[className],
      role: roleByClass[className],
      requirements: parent.requirements.map((requirement) => ({ ...requirement }))
    };
  })
];

export const events: Event[] = [];

export const attendance: AttendanceRecord[] = [];

export const auctionItems: AuctionItem[] = [
  {
    id: "auction-001",
    eventId: "",
    name: "Puppet Fragment Opt. Album III",
    category: "Card",
    quantity: 2,
    priorityClasses: ["Assassin X", "Sniper", "Rebel", "Whitesmith"],
    minBid: 120,
    maxBid: 420,
    perMemberLimit: 1,
    eventRestriction: "Event attendance required"
  },
  {
    id: "auction-002",
    eventId: "",
    name: "Light-Dark Opt. Chest",
    category: "Feather",
    quantity: 3,
    priorityClasses: ["High Priest", "High Wizard"],
    minBid: 80,
    maxBid: 260,
    perMemberLimit: 1
  },
  {
    id: "auction-003",
    eventId: "",
    name: "Time-Space Opt. Chest",
    category: "Feather",
    quantity: 2,
    priorityClasses: ["Lord Knight", "Whitesmith"],
    minBid: 100,
    maxBid: 320,
    perMemberLimit: 1
  }
];

export const allocations: Allocation[] = [];
