import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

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
        <li>
          <Link to="/experiments">{t("nav.experiments")}</Link>
        </li>
        <li>
          <Link to="/catalogue">{t("nav.catalogue")}</Link>
        </li>
        <li>
          <Link to="/scout">{t("nav.scout")}</Link>
        </li>
      </ul>
    </nav>
  );
}
