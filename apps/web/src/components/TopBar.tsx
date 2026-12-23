import { useEffect, useRef, type ReactNode } from "react";
import { Link, useRouterState } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import LanguageSwitch from "./LanguageSwitch.tsx";
import ThemeToggle from "./ThemeToggle.tsx";

const PILLS = [
  { to: "/", key: "nav.ask", exact: true },
  { to: "/files", key: "nav.files", exact: false },
  { to: "/cost", key: "nav.cost", exact: false },
  { to: "/history", key: "nav.history", exact: false },
  { to: "/accuracy", key: "nav.accuracy", exact: false },
  { to: "/controls", key: "nav.controls", exact: false },
] as const;

const PILL_CLASS =
  "shrink-0 rounded-full px-3.5 py-2 text-sm font-bold text-secondary-foreground outline-none hover:bg-secondary focus-visible:ring-3 focus-visible:ring-ring aria-[current=page]:bg-primary aria-[current=page]:text-primary-foreground aria-[current=page]:hover:bg-primary";

export interface TopBarMe {
  actor_id: string;
  roles: string[];
}

export default function TopBar({
  me,
  hasToken,
  devMode,
  onSignIn,
  onSignOut,
  extraItems,
}: {
  me?: TopBarMe | undefined;
  hasToken: boolean;
  devMode: boolean;
  onSignIn: () => void;
  onSignOut: () => void;
  /** Extra account menu items (for example Change password). */
  extraItems?: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const navRef = useRef<HTMLElement>(null);
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  // On a narrow screen the pills scroll sideways: keep the current page's pill in view, also when
  // the web font arrives, the language changes or the window is resized.
  useEffect(() => {
    const show = () => {
      const nav = navRef.current;
      const pill = nav?.querySelector<HTMLElement>('[aria-current="page"]');
      if (!nav || !pill) return;
      const n = nav.getBoundingClientRect();
      const p = pill.getBoundingClientRect();
      if (p.left < n.left) nav.scrollLeft += Math.floor(p.left - n.left);
      else if (p.right > n.right) nav.scrollLeft += Math.ceil(p.right - n.right);
    };
    show();
    // jsdom has no document.fonts.
    const fonts = document.fonts as FontFaceSet | undefined;
    fonts?.addEventListener("loadingdone", show);
    window.addEventListener("resize", show);
    return () => {
      fonts?.removeEventListener("loadingdone", show);
      window.removeEventListener("resize", show);
    };
  }, [pathname, i18n.language]);
  const actor = me?.actor_id ?? "";
  const roles = me?.roles ?? [];
  const isAdmin = roles.includes("admin");
  return (
    <header className="flex min-h-16 flex-wrap items-center gap-3.5 px-7 py-2">
      <span className="text-lg font-extrabold">{t("app.title")}</span>
      <nav
        ref={navRef}
        aria-label={t("nav.pages")}
        className="order-last flex w-full gap-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden lg:order-none lg:w-auto lg:flex-1 lg:justify-center lg:overflow-visible"
      >
        {PILLS.map(({ to, key, exact }) => (
          <Link key={to} to={to} activeOptions={{ exact }} className={PILL_CLASS}>
            {t(key)}
          </Link>
        ))}
      </nav>
      <div className="ms-auto flex flex-wrap items-center gap-2 lg:ms-0">
        <LanguageSwitch />
        <ThemeToggle />
        <Button asChild variant="dev" className="h-9 px-3.5 text-sm font-semibold">
          <Link to="/dev">{t("nav.dev")}</Link>
        </Button>
        {!hasToken && !devMode ? (
          <Button type="button" variant="pill" className="h-9 px-3.5" onClick={onSignIn}>
            {t("auth.signin.open")}
          </Button>
        ) : (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="outline"
                className="h-9 gap-2 rounded-full ps-1 pe-3"
                aria-label={`${t("shell.account")}: ${actor}`}
              >
                {/* CSS content, so the button's visible text is only the name (WCAG 2.5.3). */}
                <span
                  aria-hidden="true"
                  data-initial={actor.slice(0, 1) || "?"}
                  className="grid size-7 place-items-center rounded-full bg-primary text-xs font-bold text-primary-foreground uppercase before:content-[attr(data-initial)]"
                />
                <span dir="ltr" className="max-w-20 truncate sm:max-w-32">
                  {actor}
                </span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56">
              <DropdownMenuLabel className="flex flex-col gap-1">
                <span dir="ltr" className="self-start text-sm font-bold break-all text-foreground">
                  {actor}
                </span>
                {roles.length > 0 && (
                  <span>{roles.map((r) => t(`role.${r}`, { defaultValue: r })).join(", ")}</span>
                )}
                {devMode && (
                  <Badge variant="destructive" data-testid="auth-status">
                    {t("auth.status.dev")}
                  </Badge>
                )}
              </DropdownMenuLabel>
              <DropdownMenuSeparator />
              {isAdmin && (
                <>
                  <DropdownMenuItem asChild>
                    <Link to="/users">{t("nav.users")}</Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link to="/inbox">{t("nav.inbox")}</Link>
                  </DropdownMenuItem>
                </>
              )}
              {extraItems}
              <DropdownMenuItem onSelect={onSignOut}>{t("auth.signout")}</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    </header>
  );
}
