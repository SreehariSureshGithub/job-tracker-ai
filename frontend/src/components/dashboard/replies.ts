/** The numbers behind "Replies you got". Pure, so they can be checked on their own.
 *
 * Worked out from the status breakdown (display statuses, so computed ghosted rows count as Ghosted). "Replies" are the
 * same statuses the backend counts for the Replies tile, so the two always agree. */

type Breakdown = { status: string; count: number }[];

// Bar order. A colour is the one "Status breakdown" gives that status; the merged bar takes Moved to Next Stage's.
const BARS = [
  { label: "Rejected", statuses: ["Rejected"], color: "var(--st-bad)" },
  { label: "Under review", statuses: ["Under Review"], color: "var(--st-progress)" },
  { label: "Next stage or interview", statuses: ["Moved to Next Stage", "Interview Scheduled"], color: "var(--st-progress-2)" },
  { label: "Offer", statuses: ["Offer"], color: "var(--st-good-2)" },
];

export function repliesSummary(data: Breakdown) {
  const count = (...statuses: string[]) => data.reduce((a, d) => (statuses.includes(d.status) ? a + d.count : a), 0);
  const all = BARS.map((b) => ({ label: b.label, color: b.color, count: count(...b.statuses) }));
  const replies = all.reduce((a, b) => a + b.count, 0);
  const total = data.reduce((a, d) => a + d.count, 0);
  const ghosted = count("Ghosted");
  const noReply = count("Waiting for Reply") + ghosted;
  const withdrawn = count("Withdrawn");

  // A part that would only say "0" is left out.
  let sentence = `${replies} of ${total} answered.`;
  if (noReply) sentence += ` ${noReply} had no reply${ghosted ? `, ${ghosted} of them ghosted` : ""}.`;
  if (withdrawn) sentence += ` ${withdrawn} withdrawn.`;

  const bars = all.filter((b) => b.count > 0).map((b) => ({ ...b, share: b.count / replies }));
  return { replies, total, sentence, bars, max: Math.max(0, ...bars.map((b) => b.count)) };
}
