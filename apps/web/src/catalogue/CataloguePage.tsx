import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";

export default function CataloguePage({ client }: { client: ApiClient }) {
  void client;
  const { t } = useTranslation();
  return (
    <section>
      <h1>{t("catalogue.title")}</h1>
      <p>{t("catalogue.stubNote")}</p>
    </section>
  );
}
