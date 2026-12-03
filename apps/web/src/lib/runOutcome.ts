// What a settled submit says about the run it drove. The REST submit answers only once
// the run is over, with the server's RunResult; a transport that merely hands the prompt
// over (the live socket) answers with nothing, which says nothing about the run.
export interface RunOutcome {
  reason: string;
  turns?: number;
}

export function runOutcome(result: unknown): RunOutcome | null {
  if (typeof result !== "object" || result === null) return null;
  const { termination_reason: reason, turns_taken: turns } = result as Record<string, unknown>;
  if (typeof reason !== "string" || !reason) return null;
  return typeof turns === "number" ? { reason, turns } : { reason };
}
