import { useTranslation } from "../../i18n/i18n";

/**
 * Why a settings form cannot be saved right now. Shown next to the dimmed controls and wired to
 * them with `aria-describedby`, so a greyed control is never left unexplained. The shared
 * settings service reports one fact, `canMutate`; this says what it means for the reader.
 */
export function DisabledReason({
  id,
  message,
}: {
  id: string;
  message: string | null;
}) {
  if (!message) return null;
  return (
    <p className="capability-reason" id={id}>
      {message}
    </p>
  );
}

/** The reason for a form that is off because editing is unavailable, or null when it is on. */
export function useEditingReason(canMutate: boolean): string | null {
  const { t } = useTranslation();
  return canMutate ? null : t("settings.editingUnavailable");
}
