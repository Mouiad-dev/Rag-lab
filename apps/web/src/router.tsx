import { lazy, Suspense } from "react";
import {
  Outlet,
  createRootRoute,
  createRoute,
  createRouter,
  redirect,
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
import DevLayout from "./dev/DevLayout.tsx";
import KeysTab from "./dev/keys/KeysTab.tsx";
import { LoadingState } from "./components/states.tsx";
import Shell from "./components/Shell.tsx";
import FilesPage, { FilesStepPage } from "./files/FilesPage.tsx";
import ExperimentsPage from "./experiments/ExperimentsPage.tsx";
import ScoutPage from "./scout/ScoutPage.tsx";
import VersionPage from "./documents/VersionPage.tsx";
import PipelinesPage from "./pipelines/PipelinesPage.tsx";
import RetrievalPage from "./retrieval/RetrievalPage.tsx";
import SettingsPage from "./settings/SettingsPage.tsx";
import InboxPage from "./inbox/InboxPage.tsx";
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

export interface ChunkingSearch {
  documentId?: string;
  versionId?: string;
  viewId?: string;
}

export function validateChunkingSearch(search: Record<string, unknown>): ChunkingSearch {
  const out: ChunkingSearch = {};
  if (typeof search.documentId === "string") out.documentId = search.documentId;
  if (typeof search.versionId === "string") out.versionId = search.versionId;
  if (typeof search.viewId === "string") out.viewId = search.viewId;
  return out;
}

export function validatePipelineSearch(search: Record<string, unknown>): { pipelineId?: string } {
  return typeof search.pipelineId === "string" && search.pipelineId !== ""
    ? { pipelineId: search.pipelineId }
    : {};
}

export function validateCatalogueSearch(search: Record<string, unknown>): { id?: string } {
  const id = parseId(search.id);
  return id === undefined ? {} : { id };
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
  const indexRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/",
    component: () => <AskPage client={client} />,
  });
  const filesRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/files",
    component: () => <FilesPage client={client} />,
  });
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
  const inboxRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/inbox",
    component: () => <InboxPage client={client} />,
  });
  // Hidden until P11.7-13b moves the Tasks tab into /inbox.
  const tasksLegacyRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/tasks-legacy",
    component: () => <TasksPage client={client} />,
  });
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
  const flowRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/flow",
    component: () => <HowItWorksPage client={client} />,
  });
  const documentsRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/documents",
    beforeLoad: () => {
      throw redirect({ to: "/files", replace: true });
    },
  });
  const versionRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/files/$documentId/versions/$versionId",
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
  const oldVersionRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/documents/$documentId/versions/$versionId",
    validateSearch: validateVersionSearch,
    beforeLoad: ({ params, search }) => {
      throw redirect({
        to: "/files/$documentId/versions/$versionId",
        params,
        search: validateVersionSearch(search),
        replace: true,
      });
    },
  });
  const chunkingRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/chunking",
    validateSearch: validateChunkingSearch,
    beforeLoad: ({ search }) => {
      throw redirect({
        to: "/dev/chunking",
        search: validateChunkingSearch(search),
        replace: true,
      });
    },
  });
  const settingsRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/settings",
    beforeLoad: () => {
      throw redirect({ to: "/dev/models", replace: true });
    },
  });
  const pipelinesRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/pipelines",
    validateSearch: validatePipelineSearch,
    beforeLoad: ({ search }) => {
      throw redirect({
        to: "/dev/pipelines",
        search: validatePipelineSearch(search),
        replace: true,
      });
    },
  });
  const retrievalRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/retrieval",
    validateSearch: validatePipelineSearch,
    beforeLoad: ({ search }) => {
      throw redirect({
        to: "/dev/retrieval",
        search: validatePipelineSearch(search),
        replace: true,
      });
    },
  });
  const tasksRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/tasks",
    beforeLoad: () => {
      throw redirect({ to: "/inbox", replace: true });
    },
  });
  const assistantRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/assistant",
    beforeLoad: () => {
      throw redirect({ to: "/dev/assistant", replace: true });
    },
  });
  const experimentsRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/experiments",
    beforeLoad: () => {
      throw redirect({ to: "/dev/experiments", replace: true });
    },
  });
  const catalogueRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/catalogue",
    validateSearch: validateCatalogueSearch,
    beforeLoad: ({ search }) => {
      throw redirect({
        to: "/dev/catalogue",
        search: validateCatalogueSearch(search),
        replace: true,
      });
    },
  });
  const scoutRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/scout",
    beforeLoad: () => {
      throw redirect({ to: "/dev/scout", replace: true });
    },
  });
  const devRoute = createRoute({
    getParentRoute: () => appRoute,
    path: "/dev",
    component: () => <DevLayout client={client} />,
  });
  const devIndexRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/",
    beforeLoad: () => {
      throw redirect({ to: "/dev/keys", replace: true });
    },
  });
  // Hidden child route (not a tab): flow steps 1-4 open the Files content as a step page.
  const devFilesRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/files",
    component: () => <FilesStepPage client={client} />,
  });
  const devKeysRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/keys",
    component: () => <KeysTab client={client} />,
  });
  const devModelsRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/models",
    component: () => <SettingsPage client={client} />,
  });
  const devOverviewRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/overview",
    component: () => (
      <Suspense fallback={<LoadingState />}>
        <FlowPage client={client} />
      </Suspense>
    ),
  });
  const devAssistantRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/assistant",
    component: () => <AssistantPage client={client} />,
  });
  const devPipelinesRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/pipelines",
    validateSearch: validatePipelineSearch,
    component: function DevPipelinesRoute() {
      const search = devPipelinesRoute.useSearch();
      const navigate = devPipelinesRoute.useNavigate();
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
  const devRetrievalRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/retrieval",
    validateSearch: validatePipelineSearch,
    component: function DevRetrievalRoute() {
      const search = devRetrievalRoute.useSearch();
      const navigate = devRetrievalRoute.useNavigate();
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
  const devChunkingRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/chunking",
    validateSearch: validateChunkingSearch,
    component: function DevChunkingRoute() {
      const search = devChunkingRoute.useSearch();
      const key = `${search.documentId ?? ""}|${search.versionId ?? ""}|${search.viewId ?? ""}`;
      return <ChunkingPage key={key} client={client} initial={search} />;
    },
  });
  const devCatalogueRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/catalogue",
    validateSearch: validateCatalogueSearch,
    component: function DevCatalogueRoute() {
      const search = devCatalogueRoute.useSearch();
      return <CataloguePage client={client} selectedId={search.id} />;
    },
  });
  const devScoutRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/scout",
    component: () => <ScoutPage client={client} />,
  });
  const devExperimentsRoute = createRoute({
    getParentRoute: () => devRoute,
    path: "/experiments",
    component: () => <ExperimentsPage client={client} />,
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
      tasksLegacyRoute,
      usersRoute,
      devRoute.addChildren([
        devIndexRoute,
        devKeysRoute,
        devFilesRoute,
        devModelsRoute,
        devOverviewRoute,
        devAssistantRoute,
        devPipelinesRoute,
        devRetrievalRoute,
        devChunkingRoute,
        devCatalogueRoute,
        devScoutRoute,
        devExperimentsRoute,
      ]),
      flowRoute,
      documentsRoute,
      versionRoute,
      oldVersionRoute,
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
