import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { Card } from "@/components/ui/card";
import { apiClient, type ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import ApiStatus from "../components/ApiStatus.tsx";
import ModeToggle from "../components/ModeToggle.tsx";

const LAB_PAGES = [
  { to: "/dev/overview", key: "nav.overview" },
  { to: "/documents", key: "nav.documents" },
  { to: "/chunking", key: "nav.chunking" },
  { to: "/pipelines", key: "nav.pipelines" },
  { to: "/retrieval", key: "nav.retrieval" },
  { to: "/assistant", key: "nav.assistant" },
  { to: "/experiments", key: "nav.experiments" },
  { to: "/tasks", key: "nav.tasks" },
  { to: "/catalogue", key: "nav.catalogue" },
  { to: "/scout", key: "nav.scout" },
  { to: "/settings", key: "nav.settings" },
] as const;

export default function DevHome({ client = apiClient }: { client?: ApiClient }) {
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
      <ul className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
        {LAB_PAGES.map(({ to, key }) => (
          <li key={to}>
            <Card className="p-0">
              <Link
                to={to}
                className="block rounded-card p-4 font-bold outline-none hover:bg-secondary focus-visible:ring-3 focus-visible:ring-ring"
              >
                {t(key)}
              </Link>
            </Card>
          </li>
        ))}
      </ul>
    </section>
  );
}
