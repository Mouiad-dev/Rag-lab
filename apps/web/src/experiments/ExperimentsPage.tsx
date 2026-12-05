import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";

export default function ExperimentsPage({ client }: { client: ApiClient }) {
  void client;
  const { t } = useTranslation();
  return (
    <section>
      <h1>{t("experiments.title")}</h1>
      <p>{t("experiments.stubNote")}</p>
    </section>
  );
}
