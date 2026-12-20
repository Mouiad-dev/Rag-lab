import { lazy, Suspense } from "react";
import {
  Outlet,
  createRootRoute,
  createRoute,
  createRouter,
  type RouterHistory,
} from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { apiClient, type ApiClient } from "./api/client.ts";
import { session as defaultSession, type Session } from "./api/session.ts";
import LoginPage from "./auth/LoginPage.tsx";
import { safeRedirect } from "./auth/safeRedirect.ts";
import DirectionSync from "./components/DirectionSync.tsx";
import { UiPrefsProvider } from "./prefs/UiPrefs.tsx";
import AskPage from "./ask/AskPage.tsx";
import AssistantPage from "./assistant/AssistantPage.tsx";
import CataloguePage from "./catalogue/CataloguePage.tsx";
import ControlsPage from "./controls/ControlsPage.tsx";
import CostPage from "./cost/CostPage.tsx";
import HistoryPage from "./cost/HistoryPage.tsx";
import AccuracyPage from "./accuracy/AccuracyPage.tsx";
import ChunkingPage from "./chunking/ChunkingPage.tsx";
import HowItWorksPage from "./flow/HowItWorksPage.tsx";
import CalmStub from "./components/CalmStub.tsx";
import DevHome from "./dev/DevHome.tsx";
import { LoadingState } from "./components/states.tsx";
import Shell from "./components/Shell.tsx";
import DocumentsPage from "./documents/DocumentsPage.tsx";
import ExperimentsPage from "./experiments/ExperimentsPage.tsx";
import ScoutPage from "./scout/ScoutPage.tsx";
import VersionPage from "./documents/VersionPage.tsx";
import PipelinesPage from "./pipelines/PipelinesPage.tsx";
import RetrievalPage from "./retrieval/RetrievalPage.tsx";
import SettingsPage from "./settings/SettingsPage.tsx";
import TasksPage from "./tasks/TasksPage.tsx";
import UsersPage from "./users/UsersPage.tsx";

// xyflow ships as its own chunk; only the overview page needs it.
const FlowPage = lazy(() => import("./flow/FlowPage.tsx"));

export interface AppRouterOptions {
  client?: ApiClient;
  history?: RouterHistory;
  pollMs?: number;
  session?: Session;
}

export interface LoginSearch {
  redirect?: string;
  reason?: "expired" | "token_invalid";
}

export { safeRedirect };

export function validateLoginSearch(search: Record<string, unknown>): LoginSearch {
  const out: LoginSearch = {};
  const redirectTo = safeRedirect(search.redirect);
  if (redirectTo !== undefined) out.redirect = redirectTo;
  if (search.reason === "expired" || search.reason === "token_invalid") out.reason = search.reason;
  return out;
}

function RootLayout() {
  const { i18n } = useTranslation();
  const dir = i18n.dir(i18n.resolvedLanguage);
  return (
    <UiPrefsProvider>
      <DirectionSync>
        <TooltipProvider>
          <Outlet />
          <Toaster dir={dir} />
        </TooltipProvider>
      </DirectionSync>
    </UiPrefsProvider>
  );
}

export interface VersionSearch {
  view?: string;
  block?: string;
  start?: number;
  end?: number;
}

const ID_RE = /^[A-Za-z0-9_.:-]{1,128}$/;

function parseId(v: unknown): string | undefined {
  return typeof v === "string" && ID_RE.test(v) ? v : undefined;
}

function parseCount(v: unknown): number | undefined {
  const n = typeof v === "string" && /^[0-9]{1,15}$/.test(v) ? Number(v) : v;
  return typeof n === "number" && Number.isSafeInteger(n) && n >= 0 ? n : undefined;
}

/** Invalid values are dropped, never thrown. */
export function validateVersionSearch(search: Record<string, unknown>): VersionSearch {
  const out: VersionSearch = {};
  const view = parseId(search.view);
  const block = parseId(search.block);
  if (view !== undefined) out.view = view;
  if (block !== undefined) {
    out.block = block;
    const start = parseCount(search.start);
    const end = parseCount(search.end);
    if (start !== undefined && end !== undefined && start <= end) {
      out.start = start;
      out.end = end;
    }
  }
  return out;
}

export function createAppRouter({
  client = apiClient,
  history,
  pollMs = 1000,
  session = defaultSession,
}: AppRouterOptions = {}) {
  const rootRoute = createRootRoute({ component: RootLayout });
  const appRoute = createRoute({
    getParentRoute: () => rootRoute,
    id: "app",
    component: () => (
      <Shell client={client} session={session}>
        <Outlet />
      </Shell>
    ),
  });
  const loginRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: "/login",
    validateSearch: validateLoginSearch,
    component: function LoginRoute() {
      const search = loginRoute.useSearch();
      return <LoginPage session={session} redirect={search.redirect} reason={search.reason} />;
    },
  });
  const stub = <P extends string>(path: P, key: string, labTo?: string) =>
    createRoute({
      getParentRoute: () => appRoute,
      path,
      component: () => <CalmStub titleKey={`nav.${key}`} bodyKey="stub.soon" labTo={labTo} />,
    });
  const indexRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/",
    component: () => <AskPage client={client} />,
  });
  const filesRoute = stub("/files", "files", "/documents");
  const historyRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/history",
    component: () => <HistoryPage client={client} />,
  });
  const accuracyRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/accuracy",
    component: () => <AccuracyPage client={client} />,
  });
  const controlsRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/controls",
    component: () => <ControlsPage client={client} />,
  });
  const inboxRoute = stub("/inbox", "inbox", "/tasks");
  const costRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/cost",
    validateSearch: (search: Record<string, unknown>): { run?: string } => {
      const run = parseId(search.run);
      return run === undefined ? {} : { run };
    },
    component: function CostRoute() {
      const search = costRoute.useSearch();
      return <CostPage key={search.run ?? ""} client={client} runId={search.run} />;
    },
  });
  const usersRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/users",
    component: () => <UsersPage client={client} />,
  });
  const devRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/dev",
    component: () => <DevHome client={client} />,
  });
  const flowRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/flow",
    component: () => <HowItWorksPage client={client} />,
  });
  const devOverviewRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/dev/overview",
    component: () => (
      <Suspense fallback={<LoadingState />}>
        <FlowPage client={client} />
      </Suspense>
    ),
  });
  const documentsRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/documents",
    component: () => <DocumentsPage client={client} />,
  });
  const versionRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/documents/$documentId/versions/$versionId",
    validateSearch: validateVersionSearch,
    component: function VersionRoute() {
      const { documentId, versionId } = versionRoute.useParams();
      // Parent matches pass the raw query string through, so validate again here.
      const search = validateVersionSearch(versionRoute.useSearch());
      return (
        <VersionPage
          key={versionId}
          client={client}
          documentId={documentId}
          versionId={versionId}
          pollMs={pollMs}
          initialView={search.view}
          initialTarget={
            search.view !== undefined && search.block !== undefined
              ? { blockId: search.block, start: search.start, end: search.end }
              : undefined
          }
        />
      );
    },
  });
  const chunkingRoute = createRoute({
    getParentRoute: () => appRoute,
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
    getParentRoute: () => appRoute,
    path: "/settings",
    component: () => <SettingsPage client={client} />,
  });
  const pipelinesRoute = createRoute({
    getParentRoute: () => appRoute,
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
    getParentRoute: () => appRoute,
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
  const tasksRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/tasks",
    component: () => <TasksPage client={client} />,
  });
  const assistantRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/assistant",
    component: () => <AssistantPage client={client} />,
  });
  const experimentsRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/experiments",
    component: () => <ExperimentsPage client={client} />,
  });
  const catalogueRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/catalogue",
    validateSearch: (search: Record<string, unknown>): { id?: string } => {
      const id = parseId(search.id);
      return id === undefined ? {} : { id };
    },
    component: function CatalogueRoute() {
      const search = catalogueRoute.useSearch();
      return <CataloguePage client={client} selectedId={search.id} />;
    },
  });
  const scoutRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/scout",
    component: () => <ScoutPage client={client} />,
  });
  const routeTree = rootRoute.addChildren([
    loginRoute,
    appRoute.addChildren([
      indexRoute,
      filesRoute,
      costRoute,
      historyRoute,
      accuracyRoute,
      controlsRoute,
      inboxRoute,
      usersRoute,
      devRoute,
      flowRoute,
      devOverviewRoute,
      documentsRoute,
      versionRoute,
      chunkingRoute,
      settingsRoute,
      pipelinesRoute,
      retrievalRoute,
      tasksRoute,
      assistantRoute,
      experimentsRoute,
      catalogueRoute,
      scoutRoute,
    ]),
  ]);
  return createRouter({ routeTree, ...(history ? { history } : {}) });
}

export type AppRouter = ReturnType<typeof createAppRouter>;

declare module "@tanstack/react-router" {
  interface Register {
    router: AppRouter;
  }
}
