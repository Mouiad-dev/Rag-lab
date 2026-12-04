import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

// Surfaces from PROJECT_ARCH section 2, each owned by a later P9 step.
const PLANNED = [
  { key: "experiments", phase: "P9.5" },
  { key: "catalogue", phase: "P9.5" },
  { key: "scout", phase: "P9.5" },
] as const;

export default function PlannedNav() {
  const { t } = useTranslation();
  return (
    <nav className="shell-nav" aria-label={t("nav.label")}>
      <ul>
        <li>
          <Link to="/documents">{t("nav.documents")}</Link>
        </li>
        <li>
          <Link to="/chunking">{t("nav.chunking")}</Link>
        </li>
        <li>
          <Link to="/settings">{t("nav.settings")}</Link>
        </li>
        <li>
          <Link to="/pipelines">{t("nav.pipelines")}</Link>
        </li>
        <li>
          <Link to="/retrieval">{t("nav.retrieval")}</Link>
        </li>
        <li>
          <Link to="/tasks">{t("nav.tasks")}</Link>
        </li>
        <li>
          <Link to="/assistant">{t("nav.assistant")}</Link>
        </li>
        {PLANNED.map(({ key, phase }) => {
          const label = t(`nav.${key}`);
          const planned = t("nav.planned", { phase });
          return (
            <li key={key}>
              <button type="button" aria-disabled="true">
                {label} <span className="planned-tag">{planned}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
