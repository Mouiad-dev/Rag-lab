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
import type { components } from "../api/schema";
import { readProblem, type ApiProblem } from "./apiError.ts";

type UserView = components["schemas"]["UserView"];
type Role = UserView["role"];

export interface EditUserDialogProps {
  client: ApiClient;
  user: UserView;
  /** Projects the caller may grant (from /auth/me). Only these are offered. */
  projectIds: readonly string[];
  /** The admin's own row: the role cannot change. */
  isSelf: boolean;
  /** Turns an API problem into a line for the admin. */
  describe: (problem: ApiProblem) => string;
  onClose: () => void;
  onSaved: () => void;
  onCloseAutoFocus: (event: Event) => void;
}

export default function EditUserDialog(props: EditUserDialogProps) {
  const { t } = useTranslation();
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) props.onClose();
      }}
    >
      <DialogContent closeLabel={t("pw.close")} onCloseAutoFocus={props.onCloseAutoFocus}>
        <EditUserForm {...props} />
      </DialogContent>
    </Dialog>
  );
}

function EditUserForm({
  client,
  user,
  projectIds,
  isSelf,
  describe,
  onClose,
  onSaved,
}: EditUserDialogProps) {
  const { t } = useTranslation();
  const [role, setRole] = useState<Role>(user.role);
  const [picked, setPicked] = useState<string[]>([...user.project_ids]);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const toggleProject = (id: string) => {
    setPicked((cur) => (cur.includes(id) ? cur.filter((p) => p !== id) : [...cur, id]));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (pending) return;
    if (picked.length === 0) return setProblem(t("users.add.err.projects"));
    // Send only what changed.
    const body: { role?: Role; project_ids?: string[] } = {};
    if (!isSelf && role !== user.role) body.role = role;
    const before = [...user.project_ids].sort();
    const after = [...picked].sort();
    if (before.length !== after.length || before.some((id, i) => id !== after[i])) {
      body.project_ids = picked;
    }
    if (Object.keys(body).length === 0) return onClose();
    setProblem(null);
    setPending(true);
    try {
      const { data, error, response } = await client.PATCH("/api/v1/admin/users/{user_id}", {
        params: { path: { user_id: user.id } },
        body,
      });
      if (data !== undefined) return onSaved();
      setPending(false);
      setProblem(describe(readProblem(error, response.status)));
    } catch {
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
        <DialogTitle>{t("users.edit.title")}</DialogTitle>
        <DialogDescription>{t("users.edit.for", { name: user.display_name })}</DialogDescription>
      </div>
      {problem !== null && (
        <p role="alert" className="m-0 text-sm text-destructive">
          {problem}
        </p>
      )}
      <div className="flex flex-col gap-1.5">
        <span id="eu-role" className="text-sm font-semibold">
          {t("users.add.role")}
        </span>
        <div role="radiogroup" aria-labelledby="eu-role" className="flex gap-2">
          {(["member", "admin"] as const).map((r) => (
            <Button
              key={r}
              type="button"
              role="radio"
              aria-checked={role === r}
              variant={role === r ? "pill" : "secondary"}
              className="h-9 rounded-full px-4"
              disabled={isSelf}
              onClick={() => {
                setRole(r);
              }}
            >
              {t(`role.${r}`)}
            </Button>
          ))}
        </div>
        {isSelf && (
          <p className="m-0 text-[13px] text-muted-foreground">{t("users.edit.self_role")}</p>
        )}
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
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onClose}>
          {t("pw.cancel")}
        </Button>
        <Button type="submit" variant="pill" className="h-11 px-5" disabled={pending}>
          {pending ? t("users.edit.saving") : t("users.edit.save")}
        </Button>
      </DialogFooter>
    </form>
  );
}
