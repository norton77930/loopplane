/**
 * Provider settings (Unit A): the one screen that turns a fresh install into a
 * working app.
 *
 * Before this existed the only way to reach a real model was to export
 * `LOOPPLANE_MODEL=<python_module>:<attr>` before launching Electron, so anyone
 * who did not already know the runtime got "no provider is configured" forever.
 *
 * The key is write-only from here: it is sent once on save and never read back.
 * `port.get()` answers with a hint of the last four characters at most.
 */

import { useCallback, useEffect, useState } from "react";

import type {
  ProviderCatalogEntry,
  ProviderSaveResult,
  ProviderView,
} from "../global";
import { useTranslation } from "../i18n";

export type ProviderSettingsPort = {
  get(): Promise<ProviderView | null>;
  save(input: {
    provider: string;
    modelId: string;
    apiKey: string | null;
  }): Promise<ProviderSaveResult>;
  clear(): Promise<unknown>;
  restart(): Promise<unknown>;
  catalog(): Promise<ProviderCatalogEntry[]>;
};

type ProviderOption = {
  id: string;
  /** Product names stay as they are; only a descriptive part is translated. */
  label: string;
  /** Set when `label` carries words, not just a product name. */
  labelKey?: string;
  /** A real, current model id, so the field is not a guessing game. */
  example: string;
  keyless?: boolean;
};

const PROVIDERS: readonly ProviderOption[] = [
  { id: "anthropic", label: "Anthropic (Claude)", example: "claude-sonnet-5" },
  { id: "openai", label: "OpenAI", example: "gpt-4o" },
  { id: "gemini", label: "Google Gemini", example: "gemini-2.5-pro" },
  { id: "openrouter", label: "OpenRouter", example: "anthropic/claude-sonnet-5" },
  {
    id: "ollama",
    label: "Ollama (runs on this computer)",
    labelKey: "provider.option.ollama",
    example: "llama3",
    keyless: true,
  },
];

/**
 * A sentence per failure, as a translation key. The reason codes are fixed
 * strings chosen so nothing from the OS or the filesystem reaches the
 * renderer; they are not shown.
 */
const FAILURE_MESSAGES: Record<string, string> = {
  encryption_unavailable: "provider.failure.encryption_unavailable",
  invalid_provider: "provider.failure.invalid_provider",
  invalid_model_id: "provider.failure.invalid_model_id",
  missing_key: "provider.failure.missing_key",
  write_failed: "provider.failure.write_failed",
};
const GENERIC_FAILURE = "provider.failure.generic";

function optionFor(providerId: string): ProviderOption {
  return PROVIDERS.find((p) => p.id === providerId) ?? PROVIDERS[0]!;
}

function optionLabel(
  option: ProviderOption,
  t: (key: string) => string,
): string {
  return option.labelKey ? t(option.labelKey) : option.label;
}

export function ProviderSettings({
  port,
  runActive = false,
}: {
  port: ProviderSettingsPort;
  /** A provider switch relaunches the app, so it waits out an active run. */
  runActive?: boolean;
}) {
  const { t } = useTranslation();
  const [stored, setStored] = useState<ProviderView | null>(null);
  const [catalog, setCatalog] = useState<ProviderCatalogEntry[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [provider, setProvider] = useState("anthropic");
  const [modelId, setModelId] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const refresh = useCallback(async () => {
    const current = await port.get();
    setStored(current);
    // A provider from the environment is not a saved setting: leave the form
    // for the person to fill in rather than prefilling it with blanks.
    if (current && current.source !== "environment") {
      setProvider(current.provider);
      setModelId(current.modelId);
    }
    // The catalog is a typing aid; failing to load it must not block the
    // screen, so it degrades to an empty list.
    try {
      setCatalog(await port.catalog());
    } catch {
      setCatalog([]);
    }
    setLoaded(true);
  }, [port]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const option = optionFor(provider);
  const needsKey = !option.keyless;

  async function save(): Promise<boolean> {
    // The IPC boundary rejects a blank field outright rather than answering with
    // a reason, so check here first: otherwise an empty Model box produces a
    // rejected promise and a screen that silently does nothing.
    const trimmedModel = modelId.trim();
    const trimmedKey = apiKey.trim();
    if (!trimmedModel) {
      setFailure(t(FAILURE_MESSAGES.invalid_model_id!));
      return false;
    }
    // A stored key is reused only for the same provider, so switching provider
    // with an empty box is a local failure, not a round trip.
    const reusable = Boolean(stored?.hasKey && stored.provider === provider);
    if (needsKey && !trimmedKey && !reusable) {
      setFailure(t(FAILURE_MESSAGES.missing_key!));
      return false;
    }

    setBusy(true);
    setFailure(null);
    try {
      const result = await port.save({
        provider,
        modelId: trimmedModel,
        apiKey: needsKey ? trimmedKey || null : null,
      });
      if (result.ok) {
        setSaved(true);
        setApiKey("");
        await refresh();
        return true;
      }
      setFailure(t(FAILURE_MESSAGES[result.reason] ?? GENERIC_FAILURE));
    } catch {
      // A rejected invoke (stale handler, boundary validation) must still reach
      // the user; the rejection carries a fixed message key, never input text.
      setFailure(t(GENERIC_FAILURE));
    } finally {
      setBusy(false);
    }
    return false;
  }

  /**
   * One-step switch (083 W2-A): the existing save (stored key reused) then
   * the existing restart. The restart only follows a successful save.
   */
  async function saveAndRestart(): Promise<void> {
    const ok = await save();
    if (ok) {
      await port.restart();
    }
  }

  async function remove(): Promise<void> {
    setBusy(true);
    try {
      await port.clear();
      setSaved(true);
      setApiKey("");
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="provider-settings">
      <div className="capability-section-heading">
        <h2>{t("provider.tab")}</h2>
      </div>
      <p className="provider-current">
        {!loaded
          ? t("provider.checking")
          : stored?.source === "environment"
            ? t("provider.fromEnvironment")
            : stored
            ? stored.keyHint
              ? t("provider.usingWithKey", {
                  provider: optionLabel(optionFor(stored.provider), t),
                  model: stored.modelId,
                  hint: stored.keyHint,
                })
              : t("provider.using", {
                  provider: optionLabel(optionFor(stored.provider), t),
                  model: stored.modelId,
                })
            : t("provider.none")}
      </p>

      <label className="provider-field">
        <span>{t("provider.field.provider")}</span>
        <select
          value={provider}
          disabled={busy}
          onChange={(event) => {
            setProvider(event.target.value);
            setFailure(null);
          }}
        >
          {PROVIDERS.map((p) => (
            <option key={p.id} value={p.id}>
              {optionLabel(p, t)}
            </option>
          ))}
        </select>
      </label>

      <label className="provider-field">
        <span>{t("provider.field.model")}</span>
        <input
          type="text"
          value={modelId}
          disabled={busy}
          placeholder={option.example}
          list="provider-model-catalog"
          onChange={(event) => setModelId(event.target.value)}
        />
      </label>
      {/* A typing aid, never a gate: free-form ids stay valid, and an
          unknown provider simply has no options. */}
      <datalist id="provider-model-catalog">
        {(catalog.find((entry) => entry.provider === provider)?.models ?? []).map(
          (model) => (
            <option key={model.id} value={model.id} />
          ),
        )}
      </datalist>

      {needsKey && (
        <label className="provider-field">
          <span>{t("provider.field.apiKey")}</span>
          <input
            type="password"
            value={apiKey}
            disabled={busy}
            autoComplete="off"
            placeholder={
              // A key from the environment was not saved here, so it is not "stored" (#106).
              stored?.hasKey
                ? t(stored.source === "environment" ? "provider.keyFromEnvironment" : "provider.keyStored")
                : ""
            }
            onChange={(event) => setApiKey(event.target.value)}
          />
        </label>
      )}

      {failure && (
        <p className="provider-failure" role="alert">
          {failure}
        </p>
      )}

      <div className="provider-actions">
        <button type="button" className="primary" disabled={busy} onClick={() => void save()}>
          {t("provider.save")}
        </button>
        <button
          type="button"
          disabled={busy || runActive}
          onClick={() => void saveAndRestart()}
        >
          {t("provider.saveRestart")}
        </button>
        {stored && stored.source !== "environment" && (
          <button type="button" disabled={busy} onClick={() => void remove()}>
            {t("provider.remove")}
          </button>
        )}
      </div>

      {runActive && (
        <p className="provider-run-blocked" role="status">
          {t("provider.runBlocked")}
        </p>
      )}

      {saved && (
        <p className="provider-restart" role="status">
          {/* Saving stores the key; it does not check that the provider accepts
              it. That only shows up on the first reply, so do not imply more. */}
          {t("provider.saved")}{" "}
          <button type="button" disabled={busy} onClick={() => void port.restart()}>
            {t("provider.restart")}
          </button>
        </p>
      )}

      <p className="provider-note" data-testid="provider-storage-note">
        {t("provider.note")}
      </p>
    </div>
  );
}
