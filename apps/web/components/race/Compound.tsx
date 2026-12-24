const DOT: Record<string, string> = { SOFT: "bg-soft", MEDIUM: "bg-medium", HARD: "bg-hard", INTERMEDIATE: "bg-inter", WET: "bg-wet" };

/** Tyre colour, with the compound's initial so colour is not the only cue. */
export function Compound({ name, age }: { name: string; age: number | null }) {
  return (
    <span className="inline-flex items-center gap-1.5" title={`${name.toLowerCase()}, ${age ?? "?"} laps old`}>
      <span aria-hidden className={`size-2.5 rounded-full ${DOT[name] ?? "bg-muted"}`} />
      {name[0]} {age ?? "—"}
    </span>
  );
}
