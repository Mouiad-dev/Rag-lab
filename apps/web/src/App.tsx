import { useState } from "react";
import { RouterProvider, type RouterHistory } from "@tanstack/react-router";
import type { ApiClient } from "./api/client.ts";
import { createAppRouter } from "./router.tsx";

export default function App({
  client,
  history,
  pollMs,
}: {
  client?: ApiClient;
  history?: RouterHistory;
  pollMs?: number;
}) {
  const [router] = useState(() =>
    createAppRouter({
      ...(client ? { client } : {}),
      ...(history ? { history } : {}),
      ...(pollMs ? { pollMs } : {}),
    }),
  );
  return <RouterProvider router={router} />;
}
