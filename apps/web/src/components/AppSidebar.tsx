import { Link } from "@tanstack/react-router";
import {
  BookOpen,
  Compass,
  Database,
  FileText,
  FlaskConical,
  LayoutDashboard,
  ListChecks,
  MessageSquare,
  Scissors,
  Search,
  Settings,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";

type Item = { to: string; key: string; icon: LucideIcon };
type Group = { id: string; steps?: string; items: Item[] };

const GROUPS: Group[] = [
  { id: "ingest", steps: "1-4", items: [{ to: "/documents", key: "documents", icon: FileText }] },
  { id: "chunk", steps: "5", items: [{ to: "/chunking", key: "chunking", icon: Scissors }] },
  { id: "index", steps: "6", items: [{ to: "/pipelines", key: "pipelines", icon: Database }] },
  { id: "retrieve", steps: "7-8", items: [{ to: "/retrieval", key: "retrieval", icon: Search }] },
  {
    id: "generate",
    steps: "9-11",
    items: [{ to: "/assistant", key: "assistant", icon: MessageSquare }],
  },
  {
    id: "evaluate",
    steps: "12",
    items: [{ to: "/experiments", key: "experiments", icon: FlaskConical }],
  },
  { id: "agents", items: [{ to: "/tasks", key: "tasks", icon: ListChecks }] },
  {
    id: "learn",
    items: [
      { to: "/catalogue", key: "catalogue", icon: BookOpen },
      { to: "/scout", key: "scout", icon: Compass },
    ],
  },
  { id: "settings", items: [{ to: "/settings", key: "settings", icon: Settings }] },
];

export default function AppSidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useTranslation();
  return (
    <nav aria-label={t("nav.label")} className="flex flex-col gap-4 p-3">
      <Link
        to="/flow"
        onClick={onNavigate}
        className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm font-medium text-foreground outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current=page]:bg-accent"
      >
        <LayoutDashboard aria-hidden="true" className="size-4 shrink-0" />
        {t("nav.overview")}
      </Link>
      {GROUPS.map((group) => {
        const headingId = `nav-group-${group.id}`;
        return (
          <div key={group.id}>
            <h2
              id={headingId}
              className="mb-1 flex items-center gap-2 px-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase"
            >
              {t(`nav.group.${group.id}`)}
              {group.steps !== undefined && (
                <span className="rounded-sm bg-muted px-1 font-mono text-[0.7rem] normal-case">
                  {group.steps}
                </span>
              )}
            </h2>
            <ul aria-labelledby={headingId} className="flex flex-col gap-0.5">
              {group.items.map(({ to, key, icon: Icon }) => (
                <li key={to}>
                  <Link
                    to={to}
                    onClick={onNavigate}
                    className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-foreground outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 aria-[current=page]:bg-accent aria-[current=page]:font-medium"
                  >
                    <Icon aria-hidden="true" className="size-4 shrink-0" />
                    {t(`nav.${key}`)}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </nav>
  );
}
