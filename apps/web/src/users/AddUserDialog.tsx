import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import { readProblem } from "./apiError.ts";

const USERNAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$/;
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

export interface CreatedUser {
  username: string;
  /** The made-up password, or null when the admin typed one. */
  temporaryPassword: string | null;
}

export interface AddUserDialogProps {
  client: ApiClient;
  /** Projects the caller may grant (from /auth/me). */
  projectIds: readonly string[];
  onClose: () => void;
  onCreated: (created: CreatedUser) => void;
}

export default function AddUserDialog({
  client,
  projectIds,
  onClose,
  onCreated,
}: AddUserDialogProps) {
  const { t } = useTranslation();
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent closeLabel={t("pw.close")}>
        <AddUserForm
          client={client}
          projectIds={projectIds}
          onClose={onClose}
          onCreated={onCreated}
        />
      </DialogContent>
    </Dialog>
  );
}

function AddUserForm({ client, projectIds, onClose, onCreated }: AddUserDialogProps) {
  const { t } = useTranslation();
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<"member" | "admin">("member");
  const [picked, setPicked] = useState<string[]>(() =>
    projectIds.includes(PROJECT_ID) ? [PROJECT_ID] : [],
  );
  const [typedMode, setTypedMode] = useState(false);
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const toggleProject = (id: string) => {
    setPicked((cur) => (cur.includes(id) ? cur.filter((p) => p !== id) : [...cur, id]));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (pending) return;
    const name = username.trim();
    const display = displayName.trim();
    if (!USERNAME_RE.test(name)) return setProblem(t("users.add.err.username"));
    if (display === "" || display.length > 80) return setProblem(t("users.add.err.display"));
    if (picked.length === 0) return setProblem(t("users.add.err.projects"));
    if (typedMode && password === "") return setProblem(t("users.add.err.password"));
    setProblem(null);
    setPending(true);
    const typed = typedMode ? password : null;
    try {
      const { data, error, response } = await client.POST("/api/v1/admin/users", {
        body: {
          username: name,
          display_name: display,
          role,
          project_ids: picked,
          ...(typed === null ? {} : { password: typed }),
        },
      });
      // The typed password is dropped whatever the answer was.
      setPassword("");
      if (data !== undefined) {
        onCreated({ username: data.user.username, temporaryPassword: data.temporary_password });
        return;
      }
      const p = readProblem(error, response.status);
      setPending(false);
      if (p.status === 403 && p.code === "admin_required") setProblem(t("users.not_admin"));
      else if (p.code === "username_taken") setProblem(t("users.add.err.taken"));
      else if (p.code === "admin_users_dev_mode") setProblem(t("users.add.err.dev_mode"));
      else if (p.code === "admin_scope") setProblem(t("users.add.err.scope"));
      else if (p.code === "password_policy") {
        setTypedMode(true);
        setProblem(
          p.reason !== null && POLICY_REASONS.includes(p.reason)
            ? p.reason === "contains_username"
              ? t("users.add.policy.contains_username")
              : t(`pw.policy.${p.reason}`)
            : t("pw.policy.other"),
        );
      } else if (p.code === "validation_error") setProblem(t("users.add.err.validation"));
      else setProblem(t("users.add.err.unknown"));
    } catch {
      setPassword("");
      setPending(false);
      setProblem(t("pw.network"));
    }
  };

  return (
    <form
      onSubmit={(e) => {
        void submit(e);
      }}
      noValidate
      className="flex flex-col gap-4"
    >
      <div className="flex flex-col gap-1.5">
        <DialogTitle>{t("users.add.title")}</DialogTitle>
        <DialogDescription>{t("users.add.body")}</DialogDescription>
      </div>
      {problem !== null && (
        <p role="alert" className="m-0 text-sm text-destructive">
          {problem}
        </p>
      )}
      <div className="flex flex-col gap-1.5">
        <label htmlFor="au-username" className="text-sm font-semibold">
          {t("users.add.username")}
        </label>
        <input
          id="au-username"
          maxLength={64}
          autoFocus
          dir="ltr"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          aria-describedby="au-username-hint"
          className={`${FIELD} text-start`}
          value={username}
          onChange={(e) => {
            setUsername(e.target.value);
          }}
        />
        <p id="au-username-hint" className="m-0 text-[13px] text-muted-foreground">
          {t("users.add.username_hint")}
        </p>
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="au-display" className="text-sm font-semibold">
          {t("users.add.display")}
        </label>
        <input
          id="au-display"
          maxLength={80}
          autoComplete="off"
          className={`${FIELD} text-start`}
          value={displayName}
          onChange={(e) => {
            setDisplayName(e.target.value);
          }}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <span id="au-role" className="text-sm font-semibold">
          {t("users.add.role")}
        </span>
        <div role="radiogroup" aria-labelledby="au-role" className="flex gap-2">
          {(["member", "admin"] as const).map((r) => (
            <Button
              key={r}
              type="button"
              role="radio"
              aria-checked={role === r}
              variant={role === r ? "pill" : "secondary"}
              className="h-9 rounded-full px-4"
              onClick={() => {
                setRole(r);
              }}
            >
              {t(`role.${r}`)}
            </Button>
          ))}
        </div>
      </div>
      <fieldset className="m-0 flex flex-col gap-1.5 border-0 p-0">
        <legend className="mb-1.5 p-0 text-sm font-semibold">{t("users.add.projects")}</legend>
        {projectIds.map((id) => (
          <label key={id} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={picked.includes(id)}
              onChange={() => {
                toggleProject(id);
              }}
            />
            <span dir="ltr" className="font-mono text-[13px]">
              {id}
            </span>
          </label>
        ))}
      </fieldset>
      <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
        <legend className="mb-1.5 p-0 text-sm font-semibold">{t("users.add.password")}</legend>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="radio"
            name="au-pw-mode"
            checked={!typedMode}
            onChange={() => {
              setTypedMode(false);
              setPassword("");
            }}
          />
          {t("users.add.pw_make")}
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="radio"
            name="au-pw-mode"
            checked={typedMode}
            onChange={() => {
              setTypedMode(true);
            }}
          />
          {t("users.add.pw_type")}
        </label>
        {typedMode && (
          <input
            type="password"
            aria-label={t("users.add.pw_field")}
            name="new-user-password"
            autoComplete="new-password"
            autoCapitalize="none"
            spellCheck={false}
            dir="ltr"
            className={`${FIELD} text-start`}
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
            }}
          />
        )}
      </fieldset>
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onClose}>
          {t("pw.cancel")}
        </Button>
        <Button type="submit" variant="pill" className="h-11 px-5" disabled={pending}>
          {pending ? t("users.add.submitting") : t("users.add.submit")}
        </Button>
      </DialogFooter>
    </form>
  );
}
