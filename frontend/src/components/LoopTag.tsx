export const LOOP_LABELS: Record<string, string> = {
  tower_defense: "Tower Defense",
  asymmetrical_horror: "Asymmetrical Horror",
  obby_parkour: "Obby / Parkour",
  rng_gacha: "RNG / Gacha",
  survival_extraction: "Survival / Extraction",
  pvp_arena: "PvP Arena",
  tycoon: "Tycoon",
  incremental_simulator: "Incremental / Simulator",
  social_hangout: "Social / Hangout",
  unclassified: "Unclassified",
};

export function LoopTag({ loop }: { loop: string }) {
  const muted = loop === "unclassified";
  return (
    <span
      className={`inline-block rounded border px-1.5 text-xs leading-5 whitespace-nowrap ${
        muted ? "border-line text-muted" : "border-accent/40 bg-accent/10 text-ink"
      }`}
    >
      {LOOP_LABELS[loop] ?? loop}
    </span>
  );
}
