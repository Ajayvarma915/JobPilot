// A company's initials on a tint fixed by its name, so the same company is recognisable everywhere.
// (No logos: fetching them would tell an outside service which companies you are looking at.)
// [background, letters]
const COLOURS = [
  ["#e3f3ee", "#0f6b5c"], ["#e7eefc", "#1d4ed8"], ["#fbece4", "#9a3412"], ["#f0e9fc", "#6d28d9"],
  ["#fce8ed", "#be123c"], ["#e9edeb", "#1d2b25"], ["#f8efd9", "#854d0e"], ["#e2f2fa", "#0369a1"],
];

export function CompanyTile({ name, size = 40 }: { name: string | null | undefined; size?: number }) {
  const text = (name ?? "?").trim() || "?";
  const hash = [...text].reduce((sum, letter) => (sum * 31 + letter.charCodeAt(0)) >>> 0, 7);
  const words = text.split(/\s+/);
  const initials = (words.length > 1 ? words[0][0] + words[1][0] : text.slice(0, 2)).toUpperCase();
  const [background, color] = COLOURS[hash % COLOURS.length];

  return (
    <span
      aria-hidden="true"
      translate="no"
      className="inline-grid shrink-0 place-items-center rounded-lg font-display font-bold"
      style={{ width: size, height: size, fontSize: Math.max(12, size * 0.36), background, color }}
    >
      {initials}
    </span>
  );
}
