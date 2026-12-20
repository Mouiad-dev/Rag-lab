import { Link, Outlet } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { PageHeadingLevelContext } from "../components/PageHeadingLevel.tsx";
import { Card } from "@/components/ui/card";
import { apiClient, type ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import ApiStatus from "../components/ApiStatus.tsx";
import ModeToggle from "../components/ModeToggle.tsx";

const TABS = [
  { to: "/dev/keys", key: "dev.tabs.keys" },
  { to: "/dev/models", key: "dev.tabs.models" },
  { to: "/dev/overview", key: "dev.tabs.overview" },
  { to: "/dev/assistant", key: "dev.tabs.assistant" },
  { to: "/dev/pipelines", key: "dev.tabs.pipelines" },
  { to: "/dev/retrieval", key: "dev.tabs.retrieval" },
  { to: "/dev/chunking", key: "dev.tabs.chunking" },
  { to: "/dev/catalogue", key: "dev.tabs.catalogue" },
  { to: "/dev/scout", key: "dev.tabs.scout" },
  { to: "/dev/experiments", key: "dev.tabs.experiments" },
] as const;

const PILL =
  "rounded-full border border-border px-3.5 py-1.5 text-sm font-bold outline-none hover:bg-secondary focus-visible:ring-3 focus-visible:ring-ring";

export default function DevLayout({ client = apiClient }: { client?: ApiClient }) {
  const { t } = useTranslation();
  return (
    <section className="flex flex-col gap-3.5">
      <div>
        <h1 className="text-[28px] font-extrabold">{t("nav.dev")}</h1>
        <p className="text-sm text-muted-foreground">{t("dev.body")}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <ApiStatus client={client} />
        <span className="text-xs text-muted-foreground">
          {t("shell.project")}: <code dir="ltr">{PROJECT_ID}</code>
        </span>
        <ModeToggle />
      </div>
      <nav aria-label={t("dev.tabs.label")} className="flex flex-wrap gap-2">
        {TABS.map(({ to, key }) => (
          <Link
            key={to}
            to={to}
            className={PILL}
            activeProps={{
              className: `${PILL} border-primary bg-primary text-primary-foreground hover:bg-primary`,
            }}
          >
            {t(key)}
          </Link>
        ))}
      </nav>
      <Card className="gap-3.5 p-4">
        <PageHeadingLevelContext.Provider value={2}>
          <Outlet />
        </PageHeadingLevelContext.Provider>
      </Card>
    </section>
  );
}
