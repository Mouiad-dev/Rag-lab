import { useState } from "react";
import { RouterProvider, type RouterHistory } from "@tanstack/react-router";
import type { ApiClient } from "./api/client.ts";
import type { Session } from "./api/session.ts";
import { createAppRouter } from "./router.tsx";

export default function App({
  client,
  history,
  pollMs,
  session,
}: {
  client?: ApiClient;
  history?: RouterHistory;
  pollMs?: number;
  session?: Session;
}) {
  const [router] = useState(() =>
    createAppRouter({
      ...(client ? { client } : {}),
      ...(session ? { session } : {}),
      ...(history ? { history } : {}),
      ...(pollMs ? { pollMs } : {}),
    }),
  );
  return <RouterProvider router={router} />;
}
