/**
 * RedactionDiff.tsx: what the cloud would have seen (placeholders) next to what you typed,
 * with the placeholder map that never leaves the machine (M7).
 * Serves: M7. Connects: Playground, fed by x_nexus.redacted_preview or the redact endpoint.
 */
interface RedactionDiffProps {
  original: string;
  redacted: string;
  placeholders?: Record<string, string>;
}

/** Two columns: original and redacted; placeholders highlighted. */
export function RedactionDiff({ original, redacted, placeholders }: RedactionDiffProps) {
  const parts = redacted.split(/(<[A-Z_]+_\d+>)/g);
  return (
    <div className="grid gap-2 rounded-md border p-2 text-xs md:grid-cols-2">
      <div>
        <div className="mb-1 font-medium text-muted-foreground">You wrote (stays local)</div>
        <p className="whitespace-pre-wrap">{original}</p>
      </div>
      <div>
        <div className="mb-1 font-medium text-muted-foreground">The cloud would see</div>
        <p className="whitespace-pre-wrap">
          {parts.map((part, i) =>
            /^<[A-Z_]+_\d+>$/.test(part) ? (
              <mark
                key={i}
                className="rounded bg-amber-200 px-1 dark:bg-amber-800"
                title={placeholders?.[part]}
              >
                {part}
              </mark>
            ) : (
              <span key={i}>{part}</span>
            ),
          )}
        </p>
      </div>
    </div>
  );
}
