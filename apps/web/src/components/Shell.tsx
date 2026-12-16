import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate, useRouter } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { onAuthEvent } from "../api/authEvents.ts";
import { apiClient, type ApiClient } from "../api/client.ts";
import { session as defaultSession, type Session } from "../api/session.ts";
import { clearToken, getToken, getTokenKind, subscribe } from "../api/token.ts";
import { safeRedirect } from "../auth/safeRedirect.ts";
import { PROJECT_ID } from "../config.ts";
import { Menu } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { InspectorProvider } from "../inspector/InspectorContext.tsx";
import AppSidebar from "./AppSidebar.tsx";
import TopBar from "./TopBar.tsx";
import { useMe } from "./useMe.ts";

type Notice = { kind: "not-configured" } | { kind: "rate-limited"; seconds: number | null };

export default function Shell(props: {
  client?: ApiClient;
  session?: Session;
  children?: ReactNode;
}) {
  return (
    <InspectorProvider client={props.client}>
      <ShellLayout {...props} />
    </InspectorProvider>
  );
}

function ShellLayout({
  client = apiClient,
  session = defaultSession,
  children,
}: {
  client?: ApiClient;
  session?: Session;
  children?: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const dir = i18n.dir(i18n.resolvedLanguage);
  const mainRef = useRef<HTMLElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const queryClient = useQueryClient();
  const hasToken = useSyncExternalStore(subscribe, () => getToken() !== null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const router = useRouter();
  const navigate = useNavigate();
  // One refresh and one navigation for any number of parallel 401s or a sign out.
  const busy = useRef(false);

  const goToLogin = async (reason?: "expired" | "token_invalid") => {
    // Only the current path (never an origin); safeRedirect drops anything unsafe.
    const redirect = safeRedirect(router.state.location.href);
    const search: { redirect?: string; reason?: "expired" | "token_invalid" } = {};
    if (redirect !== undefined) search.redirect = redirect;
    if (reason !== undefined) search.reason = reason;
    await navigate({ to: "/login", search });
  };

  useEffect(() => {
    if (getToken() === null) {
      void session.refresh().then((ok) => {
        if (ok) void queryClient.invalidateQueries();
      });
    }
    // Startup only: a failed refresh leaves dev mode and token setups as they are.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(
    () =>
      onAuthEvent((event) => {
        if (event.type === "auth-required") {
          const current = getToken();
          // A late 401 for an older token (or none) must not touch a newer token.
          if (current !== null && event.sentToken !== current) return;
          if (busy.current) return;
          busy.current = true;
          const api = getTokenKind() === "api";
          const hadToken = current !== null;
          void (async () => {
            try {
              if (!api && (await session.refresh())) {
                void queryClient.invalidateQueries();
                return;
              }
              clearToken();
              queryClient.clear();
              // A first-time visitor (no token at all) gets no "sign in again" message.
              await goToLogin(api ? "token_invalid" : hadToken ? "expired" : undefined);
            } finally {
              busy.current = false;
            }
          })();
        } else if (event.type === "signed-out") {
          if (busy.current) return;
          busy.current = true;
          queryClient.clear();
          void goToLogin().finally(() => {
            busy.current = false;
          });
        } else if (event.type === "auth-not-configured") {
          setNotice({ kind: "not-configured" });
        } else if (event.type === "auth-rate-limited") {
          setNotice({ kind: "rate-limited", seconds: event.retryAfterSeconds });
        }
      }),
    // goToLogin only reads stable router and navigate handles.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [queryClient, session],
  );

  const me = useMe(client);
  const meData = me.data;
  const mismatch =
    meData !== undefined &&
    Array.isArray(meData.project_ids) &&
    !meData.project_ids.includes(PROJECT_ID);

  let noticeText: string | null = null;
  if (notice?.kind === "not-configured") noticeText = t("auth.not_configured");
  else if (notice?.kind === "rate-limited") {
    noticeText =
      notice.seconds === null
        ? t("auth.rate_limited")
        : t("auth.rate_limited_seconds", { seconds: notice.seconds });
  }

  let body: ReactNode;
  if (mismatch) {
    body = (
      <Alert variant="destructive">
        <AlertDescription>{t("auth.project_mismatch")}</AlertDescription>
      </Alert>
    );
  } else body = children ?? <p>{t("shell.main.empty")}</p>;

  return (
    <div className="min-h-screen bg-background text-foreground">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:start-2 focus:top-2 focus:z-100 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
        onClick={(e) => {
          e.preventDefault();
          mainRef.current?.focus();
        }}
      >
        {t("shell.skip")}
      </a>
      <TopBar
        client={client}
        hasToken={hasToken}
        devMode={meData?.mode === "dev"}
        onSignIn={() => {
          void goToLogin();
        }}
        onSignOut={() => {
          // Never ignored, even while a 401 is being handled.
          busy.current = true;
          void (async () => {
            try {
              await session.logout();
              queryClient.clear();
              await navigate({ to: "/login", search: {} });
            } finally {
              busy.current = false;
            }
          })();
        }}
        menu={
          <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
            <SheetTrigger asChild>
              <Button
                type="button"
                variant="outline"
                size="icon"
                className="md:hidden"
                aria-label={t("shell.menu")}
              >
                <Menu aria-hidden="true" />
              </Button>
            </SheetTrigger>
            <SheetContent
              side={dir === "rtl" ? "right" : "left"}
              className="overflow-y-auto motion-reduce:animate-none! motion-reduce:transition-none!"
            >
              <SheetTitle className="px-4 pt-4">{t("shell.menu")}</SheetTitle>
              <SheetDescription className="sr-only">{t("nav.label")}</SheetDescription>
              <AppSidebar
                onNavigate={() => {
                  setMenuOpen(false);
                }}
              />
            </SheetContent>
          </Sheet>
        }
      />
      <div className="grid md:grid-cols-[16rem_minmax(0,1fr)]">
        <aside className="hidden border-e md:block">
          <AppSidebar />
        </aside>
        <main id="main-content" ref={mainRef} tabIndex={-1} className="min-w-0 p-4 outline-none">
          <div className="flex flex-col gap-4">
            {meData?.mode === "dev" && <Alert role="status">{t("auth.dev_banner")}</Alert>}
            {noticeText !== null && (
              <Alert variant="destructive">
                <AlertDescription>{noticeText}</AlertDescription>
              </Alert>
            )}
            {body}
          </div>
        </main>
      </div>
    </div>
  );
}
