import type { TokenUsage } from "../api/types";
import { useTranslation } from "../i18n/i18n";
import type { UsageState } from "../state/chat";

// A compact token-usage indicator (026) plus optional authoritative server cost (064/077).
// Cached/reasoning sub-counts show only when non-zero. Exact decimal cost strings are rendered
// without client-side rounding; known zero remains visible even before token totals arrive.
function isZero(usage: TokenUsage): boolean {
  return (
    usage.input_tokens === 0 &&
    usage.output_tokens === 0 &&
    usage.cached_tokens === 0 &&
    usage.reasoning_tokens === 0
  );
}

interface Props {
  usage: UsageState;
  cost?: string | null;
  /** The conversation was opened again: the total and the cost count from then. */
  sinceReopened?: boolean;
}

export function UsageIndicator({ usage, cost, sinceReopened = false }: Props) {
  const { t } = useTranslation();
  const usageIsZero = isZero(usage.total);
  if (usageIsZero && cost == null) return null;
  const { last, total } = usage;

  return (
    <span className="usage" data-testid="usage">
      {!usageIsZero && last && !isZero(last) && (
        <span className="usage-turn">
          {t("usage.turn")
            .replace("{in}", String(last.input_tokens))
            .replace("{out}", String(last.output_tokens))}
        </span>
      )}
      {!usageIsZero && (
        <span className="usage-total">
          {t(sinceReopened ? "usage.sessionSinceReopened" : "usage.session")
            .replace("{in}", String(total.input_tokens))
            .replace("{out}", String(total.output_tokens))}
          {total.cached_tokens > 0 ? ` / ${t("usage.cached").replace("{n}", String(total.cached_tokens))}` : ""}
          {total.reasoning_tokens > 0 ? ` / ${t("usage.reasoning").replace("{n}", String(total.reasoning_tokens))}` : ""}
        </span>
      )}
      {cost != null && (
        <span className="usage-cost">
          {sinceReopened
            ? t("usage.sinceReopened").split("{cost}").join(t("inspectionFoot.money").split("{amount}").join(cost))
            : `$${cost}`}
        </span>
      )}
    </span>
  );
}
