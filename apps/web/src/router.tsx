import {
  Outlet,
  createRootRoute,
  createRoute,
  createRouter,
  redirect,
  type RouterHistory,
} from "@tanstack/react-router";
import { apiClient, type ApiClient } from "./api/client.ts";
import ChunkingPage from "./chunking/ChunkingPage.tsx";
import Shell from "./components/Shell.tsx";
import DocumentsPage from "./documents/DocumentsPage.tsx";
import VersionPage from "./documents/VersionPage.tsx";
import PipelinesPage from "./pipelines/PipelinesPage.tsx";
import RetrievalPage from "./retrieval/RetrievalPage.tsx";
import SettingsPage from "./settings/SettingsPage.tsx";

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
    validateSearch: (
      search: Record<string, unknown>,
    ): { documentId?: string; versionId?: string; viewId?: string } => {
      const out: { documentId?: string; versionId?: string; viewId?: string } = {};
      if (typeof search.documentId === "string") out.documentId = search.documentId;
      if (typeof search.versionId === "string") out.versionId = search.versionId;
      if (typeof search.viewId === "string") out.viewId = search.viewId;
      return out;
    },
    component: function ChunkingRoute() {
      const search = chunkingRoute.useSearch();
      const key = `${search.documentId ?? ""}|${search.versionId ?? ""}|${search.viewId ?? ""}`;
      return <ChunkingPage key={key} client={client} initial={search} />;
    },
  });
  const settingsRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/settings",
    component: () => <SettingsPage client={client} />,
  });
  const pipelinesRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/pipelines",
    validateSearch: (search: Record<string, unknown>): { pipelineId?: string } =>
      typeof search.pipelineId === "string" && search.pipelineId !== ""
        ? { pipelineId: search.pipelineId }
        : {},
    component: function PipelinesRoute() {
      const search = pipelinesRoute.useSearch();
      const navigate = pipelinesRoute.useNavigate();
      return (
        <PipelinesPage
          client={client}
          pipelineId={search.pipelineId}
          onOpen={(id) => {
            void navigate({ search: id === undefined ? {} : { pipelineId: id } });
          }}
        />
      );
    },
  });
  const retrievalRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/retrieval",
    validateSearch: (search: Record<string, unknown>): { pipelineId?: string } =>
      typeof search.pipelineId === "string" && search.pipelineId !== ""
        ? { pipelineId: search.pipelineId }
        : {},
    component: function RetrievalRoute() {
      const search = retrievalRoute.useSearch();
      const navigate = retrievalRoute.useNavigate();
      return (
        <RetrievalPage
          client={client}
          pipelineId={search.pipelineId}
          onPick={(id) => {
            void navigate({ search: id === undefined ? {} : { pipelineId: id } });
          }}
        />
      );
    },
  });
  const routeTree = rootRoute.addChildren([
    indexRoute,
    documentsRoute,
    versionRoute,
    chunkingRoute,
    settingsRoute,
    pipelinesRoute,
    retrievalRoute,
  ]);
  return createRouter({ routeTree, ...(history ? { history } : {}) });
}

export type AppRouter = ReturnType<typeof createAppRouter>;

declare module "@tanstack/react-router" {
  interface Register {
    router: AppRouter;
  }
}
