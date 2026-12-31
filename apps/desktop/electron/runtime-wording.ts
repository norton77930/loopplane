/**
 * What main says when the local runtime does not come up, in both languages of the app. Main
 * picks one for its native error boxes; the window gets the reason and words it when drawn, so
 * its text follows the language chosen there (#96). Both read this file, so it imports nothing.
 */

/** Why a start of the sidecar failed. */
export type SidecarStartCause = "incompatible" | "timeout" | "exited" | "spawn" | "other";

/** The stable codes sent to the window; `reinstall` is a bundled sidecar that cannot run at all. */
export type RuntimeFailureReason = SidecarStartCause | "reinstall";

export type MainLanguage = "en" | "zh-TW";

export const RUNTIME_FAILURE_TEXT: Record<RuntimeFailureReason, Record<MainLanguage, string>> = {
  incompatible: {
    en: "The local runtime is incompatible.",
    "zh-TW": "本機執行環境版本不相容。",
  },
  timeout: {
    en: "The local runtime is unavailable: it did not start in time. This can happen while the computer is busy.",
    "zh-TW": "本機執行環境無法使用:它沒有在時限內啟動。電腦忙碌時可能會這樣。",
  },
  exited: {
    en: "The local runtime is unavailable: it stopped while starting.",
    "zh-TW": "本機執行環境無法使用:它在啟動時停止了。",
  },
  spawn: {
    en: "The local runtime is unavailable: it could not be started.",
    "zh-TW": "本機執行環境無法使用:無法啟動它。",
  },
  other: {
    en: "The local runtime is unavailable.",
    "zh-TW": "本機執行環境無法使用。",
  },
  reinstall: {
    en: "The bundled sidecar could not be started. Reinstall LoopPlane.",
    "zh-TW": "無法啟動內附的本機執行環境。請重新安裝 LoopPlane。",
  },
};

export function isRuntimeFailureReason(value: unknown): value is RuntimeFailureReason {
  return typeof value === "string" && Object.hasOwn(RUNTIME_FAILURE_TEXT, value);
}

/** The other sentences main shows, each in an error box before it quits. */
export const ERROR_BOX_TEXT = {
  sidecarMissing: {
    en: "The bundled sidecar executable is missing; the installation may be corrupt.",
    "zh-TW": "找不到內附的本機執行環境,安裝可能已損毀。",
  },
  sidecarStdio: {
    en: "Failed to open sidecar stdio.",
    "zh-TW": "無法開啟本機執行環境的輸入與輸出。",
  },
  smokeInvalid: {
    en: "Packaged smoke configuration is invalid.",
    "zh-TW": "封裝冒煙測試的設定無效。",
  },
} as const satisfies Record<string, Record<MainLanguage, string>>;

/** The language of a native error box: Traditional Chinese by script or region, else English. */
export function mainLanguage(locale: string): MainLanguage {
  return /^zh-(hant|tw|hk|mo)\b/i.test(locale) ? "zh-TW" : "en";
}
