import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useRouter } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import type { Session } from "../api/session.ts";
import { getToken, setToken } from "../api/token.ts";
import { safeRedirect } from "./safeRedirect.ts";

type Problem =
  | { kind: "empty" }
  | { kind: "wrong" }
  | { kind: "rate_limited"; seconds: number | null }
  | { kind: "not_configured" }
  | { kind: "dev_mode" }
  | { kind: "network" };

const FIELD =
  "h-11.5 w-full rounded-[10px] border border-field-border bg-background px-3.5 text-[15px] text-foreground outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50";

export default function LoginPage({
  session,
  redirect,
  reason,
}: {
  session: Session;
  redirect?: string | undefined;
  reason?: "expired" | "token_invalid" | undefined;
}) {
  const { t } = useTranslation();
  const router = useRouter();
  const usernameRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [stay, setStay] = useState(false);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [tokenOpen, setTokenOpen] = useState(false);
  const [tokenValue, setTokenValue] = useState("");
  const [tokenBad, setTokenBad] = useState(false);

  const target = safeRedirect(redirect) ?? "/";
  const go = () => {
    router.history.replace(target);
  };

  useEffect(() => {
    if (getToken() !== null) router.history.replace(target);
    // Runs once on mount: an existing token means there is nothing to sign in to.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (pending) return;
    if (username.trim() === "" || password === "") {
      setProblem({ kind: "empty" });
      (username.trim() === "" ? usernameRef : passwordRef).current?.focus();
      return;
    }
    setProblem(null);
    setPending(true);
    void session
      .login({ username: username.trim(), password, staySignedIn: stay })
      .then((result) => {
        if (result.ok) {
          setPassword("");
          setPending(false);
          go();
          return;
        }
        setPending(false);
        switch (result.reason) {
          case "wrong":
            setProblem({ kind: "wrong" });
            usernameRef.current?.focus();
            break;
          case "rate_limited":
            setProblem({ kind: "rate_limited", seconds: result.retryAfterSeconds ?? null });
            break;
          case "not_configured":
            setProblem({ kind: "not_configured" });
            setTokenOpen(true);
            break;
          case "dev_mode":
            setProblem({ kind: "dev_mode" });
            break;
          default:
            setProblem({ kind: "network" });
        }
      });
  };

  const submitToken = (e: FormEvent) => {
    e.preventDefault();
    if (setToken(tokenValue.trim())) {
      setTokenValue("");
      setTokenBad(false);
      go();
    } else {
      setTokenBad(true);
    }
  };

  let message: string | null = null;
  if (problem !== null) {
    switch (problem.kind) {
      case "empty":
        message = t("login.empty");
        break;
      case "wrong":
        message = t("login.wrong");
        break;
      case "rate_limited":
        message =
          problem.seconds === null
            ? t("auth.rate_limited")
            : t("auth.rate_limited_seconds", { seconds: problem.seconds });
        break;
      case "not_configured":
        message = t("login.not_configured");
        break;
      case "dev_mode":
        message = t("login.dev_mode");
        break;
      case "network":
        message = t("login.network");
        break;
    }
  } else if (reason === "expired") message = t("login.expired");
  else if (reason === "token_invalid") message = t("auth.signin.invalid");

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-6 py-12 text-foreground">
      <Card className="w-full max-w-[400px] gap-[18px] rounded-card p-9">
        <form onSubmit={submit} noValidate className="flex flex-col gap-[18px]">
          <div className="flex items-center gap-2.5">
            <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
              <rect width="32" height="32" rx="8" className="fill-primary" />
              <path
                d="M9 21V11h7a4 4 0 0 1 0 8h-3l5 2"
                className="stroke-primary-foreground"
                strokeWidth="2.4"
                fill="none"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            <span className="text-lg font-bold">{t("app.title")}</span>
          </div>
          <div>
            <h1 className="m-0 text-[26px] font-bold">{t("login.title")}</h1>
            <p className="mt-1.5 text-sm text-muted-foreground">{t("login.subtitle")}</p>
          </div>
          {message !== null && (
            <div role="alert" className="text-sm text-destructive">
              <p>{message}</p>
              {problem?.kind === "dev_mode" && (
                <Link to="/" className="underline">
                  {t("login.open_app")}
                </Link>
              )}
            </div>
          )}
          <div className="flex flex-col gap-1.5">
            <label htmlFor="login-username" className="text-sm font-semibold">
              {t("login.username")}
            </label>
            <input
              id="login-username"
              ref={usernameRef}
              autoFocus
              name="username"
              type="text"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              dir="ltr"
              className={`${FIELD} text-start`}
              value={username}
              onChange={(e) => {
                setUsername(e.target.value);
              }}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="login-password" className="text-sm font-semibold">
              {t("login.password")}
            </label>
            <div className="flex gap-2">
              <input
                id="login-password"
                ref={passwordRef}
                name="password"
                type={show ? "text" : "password"}
                autoComplete="current-password"
                autoCapitalize="none"
                spellCheck={false}
                dir="ltr"
                className={`${FIELD} min-w-0 flex-1 text-start`}
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                }}
              />
              <Button
                type="button"
                variant="outline"
                className="h-11.5 min-w-18 rounded-[10px]"
                aria-label={show ? t("login.hide_aria") : t("login.show_aria")}
                onClick={() => {
                  setShow((v) => !v);
                }}
              >
                {show ? t("login.hide") : t("login.show")}
              </Button>
            </div>
          </div>
          <label className="flex min-h-11 items-center gap-2.5 text-sm text-muted-foreground">
            <input
              type="checkbox"
              className="size-4.5 accent-primary"
              checked={stay}
              onChange={(e) => {
                setStay(e.target.checked);
              }}
            />
            {t("login.stay")}
          </label>
          <Button type="submit" variant="pill" className="h-12 w-full text-base" disabled={pending}>
            {pending ? t("login.submitting") : t("login.submit")}
          </Button>
          <p className="m-0 text-center text-[13px] text-muted-foreground">{t("login.forgot")}</p>
        </form>
        <Collapsible open={tokenOpen} onOpenChange={setTokenOpen}>
          <CollapsibleTrigger asChild>
            <Button type="button" variant="link" className="h-auto p-0 text-sm">
              {t("login.token_toggle")}
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <form onSubmit={submitToken} className="mt-3 flex flex-col gap-2">
              <label htmlFor="login-token" className="text-sm font-semibold">
                {t("auth.signin.label")}
              </label>
              <input
                id="login-token"
                type="password"
                autoComplete="off"
                spellCheck={false}
                dir="ltr"
                className={`${FIELD} text-start`}
                value={tokenValue}
                onChange={(e) => {
                  setTokenValue(e.target.value);
                }}
              />
              {tokenBad && (
                <p role="alert" className="text-sm text-destructive">
                  {t("auth.signin.format")}
                </p>
              )}
              <Button type="submit" variant="outline">
                {t("login.token_submit")}
              </Button>
            </form>
          </CollapsibleContent>
        </Collapsible>
      </Card>
    </div>
  );
}
