// The login screen: capture an access token for the unit-022 secured backend
// (login-auth-gate.md). Redesign (#79): a brand panel beside the form. The token stays masked
// and an empty value is rejected — the 023 behavior is unchanged. When the backend refused the
// token the form says why and what to do next, and that a message typed before it is kept. It
// says the same when the host cannot be reached at log in (#85), without blaming the token.

import { useId, useState } from "react";

import { useTranslation } from "../i18n/i18n";

export function Login({
  onSubmit,
  rejected = false,
  unreachable = false,
  checking = false,
  messageKept = false,
}: {
  onSubmit: (token: string) => void;
  /** The backend refused the last token: say why and what to do next. */
  rejected?: boolean;
  /** The host gave no answer at log in: say so and what to do next. */
  unreachable?: boolean;
  /** The token is being tried against the host. */
  checking?: boolean;
  /** A message typed before the token was refused waits for the next login. */
  messageKept?: boolean;
}) {
  const [value, setValue] = useState("");
  const { t } = useTranslation();
  const inputId = useId();
  const noteId = useId();

  return (
    <div className="login-screen">
      <div className="login-brand">
        <svg className="login-mark" viewBox="0 0 32 32" width="44" height="44" aria-hidden="true">
          <rect x="1.5" y="1.5" width="29" height="29" rx="8" fill="currentColor" />
          <path
            d="M9 21V11M9 21h14M13 17h6"
            fill="none"
            stroke="var(--brand)"
            strokeWidth="2.2"
          />
        </svg>
        <h2 className="login-name">LoopPlane</h2>
        <div className="login-lines" aria-hidden="true">
          <div><i /><u style={{ width: "40%" }} /></div>
          <div><i /><u style={{ width: "62%" }} /></div>
          <div><i /><u style={{ width: "28%" }} /></div>
        </div>
      </div>
      <div className="login-card">
        <h1>{t("login.submit")}</h1>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const token = value.trim();
            if (token) onSubmit(token);
          }}
        >
          <label className="login-label" htmlFor={inputId}>
            {t("login.token")}
          </label>
          <input
            id={inputId}
            aria-label={t("login.tokenLabel")}
            aria-invalid={rejected || undefined}
            aria-describedby={noteId}
            type="password"
            autoComplete="off"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
          {rejected || unreachable ? (
            <div className="login-error" role="alert" id={noteId}>
              <strong>{t(rejected ? "login.rejected" : "login.unreachable")}</strong>{" "}
              {t(rejected ? "login.rejectedNext" : "login.unreachableNext")}
              {messageKept ? <> {t("login.messageKept")}</> : null}
            </div>
          ) : (
            <small className="login-hint" id={noteId}>
              {t("login.hint")}
            </small>
          )}
          <button type="submit" className="primary" disabled={checking}>
            {t(checking ? "login.checking" : "login.submit")}
          </button>
        </form>
      </div>
    </div>
  );
}
