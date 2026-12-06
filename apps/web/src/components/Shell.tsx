import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { onAuthEvent } from "../api/authEvents.ts";
import { apiClient, type ApiClient } from "../api/client.ts";
import { clearToken, getToken, subscribe } from "../api/token.ts";
import { PROJECT_ID } from "../config.ts";
import ApiStatus from "./ApiStatus.tsx";
import LanguageSwitch from "./LanguageSwitch.tsx";
import PlannedNav from "./PlannedNav.tsx";
import SignInDialog from "./SignInDialog.tsx";
import { useMe } from "./useMe.ts";
import "./Shell.css";

type Notice = { kind: "not-configured" } | { kind: "rate-limited"; seconds: number | null };

export default function Shell({
  client = apiClient,
  children,
}: {
  client?: ApiClient;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const hasToken = useSyncExternalStore(subscribe, () => getToken() !== null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);

  useEffect(
    () =>
      onAuthEvent((event) => {
        if (event.type === "auth-required") {
          const current = getToken();
          // A late 401 for an older token (or none) must not touch a newer token.
          if (current !== null && event.sentToken !== current) return;
          if (current !== null) {
            // The server rejected the token we hold: drop it and its cached data.
            clearToken();
            queryClient.clear();
          }
          setInvalid((prev) => prev || event.invalid);
          setNotice(null);
          setDialogOpen(true);
        } else if (event.type === "auth-not-configured") {
          setNotice({ kind: "not-configured" });
        } else {
          setNotice({ kind: "rate-limited", seconds: event.retryAfterSeconds });
        }
      }),
    [queryClient],
  );

  const me = useMe(client);
  const meData = me.data;
  const mismatch =
    meData !== undefined &&
    Array.isArray(meData.project_ids) &&
    !meData.project_ids.includes(PROJECT_ID);

  const closeDialog = () => {
    setDialogOpen(false);
    setInvalid(false);
  };

  let noticeText: string | null = null;
  if (notice?.kind === "not-configured") noticeText = t("auth.not_configured");
  else if (notice?.kind === "rate-limited") {
    noticeText =
      notice.seconds === null
        ? t("auth.rate_limited")
        : t("auth.rate_limited_seconds", { seconds: notice.seconds });
  }

  let body: ReactNode;
  if (mismatch) body = <p role="alert">{t("auth.project_mismatch")}</p>;
  else body = children ?? <p>{t("shell.main.empty")}</p>;

  return (
    <div className="shell">
      <header className="shell-header">
        <h1>{t("app.title")}</h1>
        <div className="shell-header-actions">
          <ApiStatus client={client} />
          {hasToken ? (
            <button
              type="button"
              onClick={() => {
                clearToken();
                queryClient.clear();
              }}
            >
              {t("auth.signout")}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                setDialogOpen(true);
              }}
            >
              {t("auth.signin.open")}
            </button>
          )}
          <LanguageSwitch />
        </div>
      </header>
      <PlannedNav />
      <main className="shell-main" tabIndex={-1}>
        {meData?.mode === "dev" && (
          <div role="status" className="auth-dev-banner">
            {t("auth.dev_banner")}
          </div>
        )}
        {noticeText !== null && (
          <p role="alert" className="auth-notice">
            {noticeText}
          </p>
        )}
        {body}
      </main>
      {dialogOpen && (
        <SignInDialog
          invalid={invalid}
          onClose={closeDialog}
          onSignedIn={() => {
            closeDialog();
            setNotice(null);
            void queryClient.invalidateQueries();
          }}
        />
      )}
    </div>
  );
}
