import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { apiClient, type ApiClient } from "../api/client.ts";

export default function ApiStatus({ client = apiClient }: { client?: ApiClient }) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: ["health"],
    queryFn: async () => {
      const { data, error, response } = await client.GET("/health");
      if (error !== undefined || !response.ok || data === undefined) {
        throw new Error("health check failed");
      }
      return data;
    },
  });

  let text: string;
  if (query.isPending) {
    text = t("status.loading");
  } else if (query.isError) {
    text = t("status.unreachable");
  } else {
    text = t("status.ok", { version: query.data["version"] ?? "" });
  }
  return (
    <p role="status" className="text-sm text-muted-foreground">
      {text}
    </p>
  );
}
