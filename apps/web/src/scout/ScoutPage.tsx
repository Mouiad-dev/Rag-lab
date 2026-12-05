import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";

export default function ScoutPage({ client }: { client: ApiClient }) {
  void client;
  const { t } = useTranslation();
  return (
    <section>
      <h1>{t("scout.title")}</h1>
      <p>{t("scout.stubNote")}</p>
    </section>
  );
}
