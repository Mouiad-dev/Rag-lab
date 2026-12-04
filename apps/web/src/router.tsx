import {
  Outlet,
  createRootRoute,
  createRoute,
  createRouter,
  redirect,
  type RouterHistory,
} from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { apiClient, type ApiClient } from "./api/client.ts";
import Shell from "./components/Shell.tsx";
import DocumentsPage from "./documents/DocumentsPage.tsx";
import VersionPage from "./documents/VersionPage.tsx";

function ChunkingPlaceholder() {
  const { t } = useTranslation();
  return (
    <section>
      <h2>{t("chunking.title")}</h2>
      <p>{t("chunking.planned")}</p>
    </section>
  );
}

export interface AppRouterOptions {
  client?: ApiClient;
  history?: RouterHistory;
  pollMs?: number;
}

export function createAppRouter({
  client = apiClient,
  history,
  pollMs = 1000,
}: AppRouterOptions = {}) {
  const rootRoute = createRootRoute({
    component: () => (
      <Shell client={client}>
        <Outlet />
      </Shell>
    ),
  });
  const indexRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/",
    beforeLoad: () => {
      throw redirect({ to: "/documents" });
    },
  });
  const documentsRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/documents",
    component: () => <DocumentsPage client={client} />,
  });
  const versionRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/documents/$documentId/versions/$versionId",
    component: function VersionRoute() {
      const { documentId, versionId } = versionRoute.useParams();
      return (
        <VersionPage
          key={versionId}
          client={client}
          documentId={documentId}
          versionId={versionId}
          pollMs={pollMs}
        />
      );
    },
  });
  const chunkingRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/chunking",
    component: ChunkingPlaceholder,
  });
  const routeTree = rootRoute.addChildren([
    indexRoute,
    documentsRoute,
    versionRoute,
    chunkingRoute,
  ]);
  return createRouter({ routeTree, ...(history ? { history } : {}) });
}

export type AppRouter = ReturnType<typeof createAppRouter>;

declare module "@tanstack/react-router" {
  interface Register {
    router: AppRouter;
  }
}
