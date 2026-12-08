import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PROJECT_ID } from "../config.ts";
import type { ApiClient } from "../api/client.ts";
import ApiStatus from "./ApiStatus.tsx";
import LanguageSwitch from "./LanguageSwitch.tsx";
import ModeToggle from "./ModeToggle.tsx";
import ThemeToggle from "./ThemeToggle.tsx";

export default function TopBar({
  client,
  hasToken,
  devMode,
  onSignIn,
  onSignOut,
  menu,
}: {
  client: ApiClient;
  hasToken: boolean;
  devMode: boolean;
  onSignIn: () => void;
  onSignOut: () => void;
  menu?: ReactNode;
}) {
  const { t } = useTranslation();
  let status = t("auth.status.signed_out");
  if (devMode) status = t("auth.status.dev");
  else if (hasToken) status = t("auth.status.signed_in");
  return (
    <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b bg-background px-4 py-2">
      <div className="flex items-center gap-3">
        {menu}
        <span className="text-xl font-semibold">{t("app.title")}</span>
        <span className="text-xs text-muted-foreground">
          {t("shell.project")}: <code dir="ltr">{PROJECT_ID}</code>
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <ApiStatus client={client} />
        <Badge variant={devMode ? "destructive" : "secondary"} data-testid="auth-status">
          {status}
        </Badge>
        {hasToken ? (
          <Button type="button" variant="outline" size="sm" onClick={onSignOut}>
            {t("auth.signout")}
          </Button>
        ) : (
          <Button type="button" variant="outline" size="sm" onClick={onSignIn}>
            {t("auth.signin.open")}
          </Button>
        )}
        <LanguageSwitch />
        <ThemeToggle />
        <ModeToggle />
      </div>
    </header>
  );
}
