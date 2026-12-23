import { useRef, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { session as defaultSession, type Session } from "../api/session.ts";

type Problem =
  | { kind: "empty" }
  | { kind: "mismatch" }
  | { kind: "wrong" }
  | { kind: "policy"; reason: string | null }
  | { kind: "rate_limited"; seconds: number | null }
  | { kind: "session_only" }
  | { kind: "signed_out" }
  | { kind: "network" }
  | { kind: "unknown" };

const POLICY_REASONS = [
  "too_short",
  "too_long",
  "contains_username",
  "too_common",
  "one_char",
  "same_as_old",
];

const FIELD =
  "h-11.5 w-full rounded-[10px] border border-field-border bg-background px-3.5 text-[15px] text-foreground outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50";

export interface ChangePasswordDialogProps {
  open: boolean;
  /** Forced: cannot be dismissed except by changing the password or signing out. */
  forced: boolean;
  onClose: () => void;
  onSignOut: () => void;
  session?: Session;
}

export default function ChangePasswordDialog({
  open,
  forced,
  onClose,
  onSignOut,
  session = defaultSession,
}: ChangePasswordDialogProps) {
  const { t } = useTranslation();
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !forced) onClose();
      }}
    >
      <DialogContent dismissible={!forced} closeLabel={t("pw.close")}>
        <PasswordForm forced={forced} onClose={onClose} onSignOut={onSignOut} session={session} />
      </DialogContent>
    </Dialog>
  );
}

/** Mounted only while the dialog is open, so every typed password is dropped on close. */
function PasswordForm({
  forced,
  onClose,
  onSignOut,
  session,
}: {
  forced: boolean;
  onClose: () => void;
  onSignOut: () => void;
  session: Session;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const currentRef = useRef<HTMLInputElement>(null);
  const newRef = useRef<HTMLInputElement>(null);
  const againRef = useRef<HTMLInputElement>(null);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [show, setShow] = useState(false);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [badField, setBadField] = useState<"current" | "new" | "again" | null>(null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (pending) return;
    if (current === "" || next === "" || again === "") {
      setProblem({ kind: "empty" });
      const field = current === "" ? "current" : next === "" ? "new" : "again";
      setBadField(field);
      (field === "current" ? currentRef : field === "new" ? newRef : againRef).current?.focus();
      return;
    }
    if (next !== again) {
      setProblem({ kind: "mismatch" });
      setBadField("again");
      againRef.current?.focus();
      return;
    }
    setProblem(null);
    setBadField(null);
    setPending(true);
    void session
      .changePassword({ currentPassword: current, newPassword: next })
      .then(async (result) => {
        if (result.ok) {
          setCurrent("");
          setNext("");
          setAgain("");
          toast.success(result.signedOut === true ? t("pw.done_signin") : t("pw.done"));
          // Everything refetches with the new token: auth-me drops must-change, and pages that
          // failed with 403 password_change_required load. Submit stays disabled until then.
          await queryClient.invalidateQueries();
          onClose();
          return;
        }
        setPending(false);
        switch (result.reason) {
          case "wrong":
            setProblem({ kind: "wrong" });
            setBadField("current");
            setCurrent("");
            currentRef.current?.focus();
            break;
          case "policy":
            setProblem({ kind: "policy", reason: result.detail ?? null });
            setBadField("new");
            setNext("");
            setAgain("");
            newRef.current?.focus();
            break;
          case "rate_limited":
            setProblem({ kind: "rate_limited", seconds: result.retryAfterSeconds ?? null });
            break;
          case "session_only":
            setProblem({ kind: "session_only" });
            break;
          case "signed_out":
            setProblem({ kind: "signed_out" });
            break;
          case "network":
            setProblem({ kind: "network" });
            break;
          default:
            setProblem({ kind: "unknown" });
        }
      });
  };

  let message: string | null = null;
  if (problem !== null) {
    switch (problem.kind) {
      case "empty":
        message = t("pw.empty");
        break;
      case "mismatch":
        message = t("pw.mismatch");
        break;
      case "wrong":
        message = t("pw.wrong");
        break;
      case "policy":
        message =
          problem.reason !== null && POLICY_REASONS.includes(problem.reason)
            ? t(`pw.policy.${problem.reason}`)
            : t("pw.policy.other");
        break;
      case "rate_limited":
        message =
          problem.seconds === null
            ? t("pw.rate_limited")
            : t("pw.rate_limited_seconds", { seconds: problem.seconds });
        break;
      case "session_only":
        message = t("pw.session_only");
        break;
      case "signed_out":
        message = t("pw.signed_out");
        break;
      case "network":
        message = t("pw.network");
        break;
      case "unknown":
        message = t("pw.unknown");
        break;
    }
  }

  const type = show ? "text" : "password";

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <div className="flex flex-col gap-1.5">
        <DialogTitle>{forced ? t("pw.forced_title") : t("pw.title")}</DialogTitle>
        <DialogDescription>{forced ? t("pw.forced_body") : t("pw.hint")}</DialogDescription>
      </div>
      {message !== null && (
        <p id="pw-alert" role="alert" className="m-0 text-sm text-destructive">
          {message}
        </p>
      )}
      <div className="flex flex-col gap-1.5">
        <label htmlFor="pw-current" className="text-sm font-semibold">
          {t("pw.current")}
        </label>
        <div className="flex gap-2">
          <input
            id="pw-current"
            ref={currentRef}
            autoFocus
            aria-invalid={badField === "current" ? true : undefined}
            aria-describedby={badField === "current" && message !== null ? "pw-alert" : undefined}
            name="current-password"
            type={type}
            autoComplete="current-password"
            autoCapitalize="none"
            spellCheck={false}
            dir="ltr"
            className={`${FIELD} min-w-0 flex-1 text-start`}
            value={current}
            onChange={(e) => {
              setCurrent(e.target.value);
            }}
          />
          <Button
            type="button"
            variant="outline"
            className="h-11.5 min-w-18 rounded-[10px]"
            aria-label={show ? t("pw.hide_aria") : t("pw.show_aria")}
            onClick={() => {
              setShow((v) => !v);
            }}
          >
            {show ? t("pw.hide") : t("pw.show")}
          </Button>
        </div>
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="pw-new" className="text-sm font-semibold">
          {t("pw.new")}
        </label>
        <input
          id="pw-new"
          ref={newRef}
          name="new-password"
          type={type}
          autoComplete="new-password"
          autoCapitalize="none"
          spellCheck={false}
          dir="ltr"
          aria-invalid={badField === "new" ? true : undefined}
          aria-describedby={
            [badField === "new" && message !== null ? "pw-alert" : null, forced ? "pw-hint" : null]
              .filter(Boolean)
              .join(" ") || undefined
          }
          className={`${FIELD} text-start`}
          value={next}
          onChange={(e) => {
            setNext(e.target.value);
          }}
        />
        {forced && (
          <p id="pw-hint" className="m-0 text-[13px] text-muted-foreground">
            {t("pw.hint")}
          </p>
        )}
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="pw-again" className="text-sm font-semibold">
          {t("pw.again")}
        </label>
        <input
          id="pw-again"
          ref={againRef}
          aria-invalid={badField === "again" ? true : undefined}
          aria-describedby={badField === "again" && message !== null ? "pw-alert" : undefined}
          name="confirm-password"
          type={type}
          autoComplete="new-password"
          autoCapitalize="none"
          spellCheck={false}
          dir="ltr"
          className={`${FIELD} text-start`}
          value={again}
          onChange={(e) => {
            setAgain(e.target.value);
          }}
        />
      </div>
      <DialogFooter>
        {forced ? (
          <Button type="button" variant="link" onClick={onSignOut}>
            {t("pw.signout")}
          </Button>
        ) : (
          <Button type="button" variant="ghost" onClick={onClose}>
            {t("pw.cancel")}
          </Button>
        )}
        <Button type="submit" variant="pill" className="h-11 px-5" disabled={pending}>
          {pending ? t("pw.submitting") : t("pw.submit")}
        </Button>
      </DialogFooter>
    </form>
  );
}
