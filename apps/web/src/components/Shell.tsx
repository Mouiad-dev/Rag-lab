import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import ApiStatus from "./ApiStatus.tsx";
import LanguageSwitch from "./LanguageSwitch.tsx";
import PlannedNav from "./PlannedNav.tsx";
import "./Shell.css";

export default function Shell({ client, children }: { client?: ApiClient; children?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div className="shell">
      <header className="shell-header">
        <h1>{t("app.title")}</h1>
        <div className="shell-header-actions">
          <ApiStatus {...(client ? { client } : {})} />
          <LanguageSwitch />
        </div>
      </header>
      <PlannedNav />
      <main className="shell-main" tabIndex={-1}>
        {children ?? <p>{t("shell.main.empty")}</p>}
      </main>
    </div>
  );
}
