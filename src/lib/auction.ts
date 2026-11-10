import type { Allocation, AuctionItem, BidEligibility, Member } from "@/src/types";

function daysBetween(date: string, now = new Date()) {
  const delta = now.getTime() - new Date(date).getTime();
  return Math.floor(delta / (1000 * 60 * 60 * 24));
}

export function getBidEligibility(
  member: Member,
  item: AuctionItem,
  allocations: Allocation[]
): BidEligibility {
  const memberAllocations = allocations.filter((allocation) => allocation.memberId === member.id);
  const recentWins = memberAllocations.filter((allocation) => daysBetween(allocation.allocatedAt) <= 14).length;
  const classAllowed =
    item.priorityClasses.length === 0 || item.priorityClasses.includes(member.mainClass);
  const memberItemWins = memberAllocations.filter(
    (allocation) => allocation.itemName === item.name
  ).length;
  const underLimit = memberItemWins < item.perMemberLimit;
  const eligible = member.status === "Active" && classAllowed && underLimit;
  const pityBoost = Math.max(0, 100 - member.allocationScore) * 0.38;
  const attendanceWeight = member.attendanceScore * 0.34;
  const performanceWeight = member.performanceScore * 0.18;
  const cooldownPenalty = recentWins * 12;
  const priority = Math.round(attendanceWeight + performanceWeight + pityBoost - cooldownPenalty);

  let reason = "Eligible with balanced priority";
  if (member.status !== "Active") reason = "Member is inactive";
  else if (!classAllowed) reason = "Class is outside item priority";
  else if (!underLimit) reason = "Per-member item limit reached";
  else if (recentWins > 0 && eligible) reason = "Eligible, but recent reward cooldown applies";

  return {
    member,
    item,
    eligible,
    priority,
    reason,
    recentWins,
    totalWins: memberAllocations.length
  };
}

export function getAuctionDashboard(
  members: Member[],
  items: AuctionItem[],
  allocations: Allocation[]
) {
  return items.map((item) => {
    const bidders = members
      .map((member) => getBidEligibility(member, item, allocations))
      .sort((a, b) => b.priority - a.priority);

    return {
      item,
      eligible: bidders.filter((bidder) => bidder.eligible),
      blocked: bidders.filter((bidder) => !bidder.eligible),
      overdue: bidders.filter(
        (bidder) => bidder.eligible && bidder.totalWins === 0 && bidder.member.attendanceScore >= 82
      )
    };
  });
}
