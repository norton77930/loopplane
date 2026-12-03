/** The vocabulary key for the same enum, so the label reaches a reader in their own language. */
export function inspectionStatusKey(status: string | undefined): string {
  switch (status) {
    case "available":
    case "read_only":
    case "priced":
    case "unpriced":
    case "partially_unpriced":
    case "unavailable":
      return `inspectionStatus.${status}`;
    default:
      return "inspectionStatus.unknown";
  }
}

/** Maps only host-projected public status enums to stable display text. */
export function inspectionStatusLabel(status: string | undefined): string {
  switch (status) {
    case "available": return "Available";
    case "read_only": return "Read only";
    case "priced": return "Priced";
    case "unpriced": return "Unpriced";
    case "partially_unpriced": return "Partially unpriced";
    case "unavailable": return "Unavailable";
    default: return "Unknown";
  }
}
