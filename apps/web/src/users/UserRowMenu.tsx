import { useRef, useState } from "react";
import { MoreHorizontal } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { readProblem, type ApiProblem } from "./apiError.ts";
import ConfirmDialog from "./ConfirmDialog.tsx";
import EditUserDialog from "./EditUserDialog.tsx";
import TempPasswordDialog from "./TempPasswordDialog.tsx";

type UserView = components["schemas"]["UserView"];
type Action = "reset" | "edit" | "disable" | "notice";

export interface UserRowMenuProps {
  client: ApiClient;
  user: UserView;
  /** Projects the caller may grant (from /auth/me). */
  projectIds: readonly string[];
  /** The admin's own row: no Reset password, no Disable, role fixed. */
  isSelf: boolean;
  /** Called after any change so the list is fetched again. */
  onChanged: () => void;
  /** Called after the admin closes a dialog that reported a 404 (the row is about to vanish). */
  onGone: () => void;
}

export default function UserRowMenu({
  client,
  user,
  projectIds,
  isSelf,
  onChanged,
  onGone,
}: UserRowMenuProps) {
  const { t } = useTranslation();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // The one-time password lives only here (component state), never in a query or mutation cache.
  // Set on a 404: the list is refreshed only when the notice is closed, so it is not lost.
  const gone = useRef(false);
  const [temp, setTemp] = useState<string | null>(null);

  const returnFocus = (event: Event) => {
    event.preventDefault();
    buttonRef.current?.focus();
  };

  const describe = (p: ApiProblem): string => {
    if (p.status === 404) {
      gone.current = true;
      return t("users.err.gone");
    }
    if (p.status === 409 && p.code === "admin_self_change") return t("users.err.self");
    if (p.status === 409 && p.code === "admin_users_dev_mode") return t("users.err.dev_mode");
    if (p.status === 403 && p.code === "admin_scope") return t("users.err.scope");
    if (p.status === 403 && p.code === "admin_required") return t("users.not_admin");
    return t("users.err.unknown");
  };

  const close = () => {
    setAction(null);
    setProblem(null);
    setPending(false);
    if (gone.current) {
      gone.current = false;
      onGone();
    }
  };

  const post = async (
    path:
      | "/api/v1/admin/users/{user_id}/reset-password"
      | "/api/v1/admin/users/{user_id}/disable"
      | "/api/v1/admin/users/{user_id}/enable",
  ) => {
    if (pending) return;
    setProblem(null);
    setPending(true);
    try {
      const { data, error, response } = await client.POST(path, {
        params: { path: { user_id: user.id } },
      });
      if (data === undefined) {
        setPending(false);
        setProblem(describe(readProblem(error, response.status)));
        // A dialog-less action (enable) reports its error in a notice dialog.
        setAction((cur) => cur ?? "notice");
        return;
      }
      setPending(false);
      if ("temporary_password" in data) {
        setAction(null);
        setTemp(data.temporary_password);
      } else {
        close();
      }
      onChanged();
    } catch {
      setPending(false);
      setProblem(t("pw.network"));
      setAction((cur) => cur ?? "notice");
    }
  };

  const name = user.display_name;
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            ref={buttonRef}
            type="button"
            variant="ghost"
            size="icon"
            className="rounded-full"
            aria-label={t("users.menu.label", { username: user.username })}
          >
            <MoreHorizontal aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-auto min-w-52">
          {!isSelf && (
            <DropdownMenuItem
              onSelect={() => {
                setAction("reset");
              }}
            >
              {t("users.menu.reset")}
            </DropdownMenuItem>
          )}
          <DropdownMenuItem
            onSelect={() => {
              setAction("edit");
            }}
          >
            {t("users.menu.edit")}
          </DropdownMenuItem>
          {user.disabled ? (
            <DropdownMenuItem
              onSelect={() => {
                void post("/api/v1/admin/users/{user_id}/enable");
              }}
            >
              {t("users.menu.enable")}
            </DropdownMenuItem>
          ) : (
            !isSelf && (
              <DropdownMenuItem
                onSelect={() => {
                  setAction("disable");
                }}
              >
                {t("users.menu.disable")}
              </DropdownMenuItem>
            )
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {action === "reset" && (
        <ConfirmDialog
          title={t("users.reset.title", { name })}
          body={t("users.reset.body")}
          confirmLabel={t("users.reset.confirm")}
          pending={pending}
          problem={problem}
          onConfirm={() => {
            void post("/api/v1/admin/users/{user_id}/reset-password");
          }}
          onClose={close}
          onCloseAutoFocus={returnFocus}
        />
      )}
      {action === "disable" && (
        <ConfirmDialog
          title={t("users.disable.title", { name })}
          body={t("users.disable.body")}
          confirmLabel={t("users.disable.confirm")}
          danger
          pending={pending}
          problem={problem}
          onConfirm={() => {
            void post("/api/v1/admin/users/{user_id}/disable");
          }}
          onClose={close}
          onCloseAutoFocus={returnFocus}
        />
      )}
      {action === "notice" && (
        <ConfirmDialog
          title={t("users.err.title")}
          body={problem ?? t("users.err.unknown")}
          onClose={close}
          onCloseAutoFocus={returnFocus}
        />
      )}
      {action === "edit" && (
        <EditUserDialog
          client={client}
          user={user}
          projectIds={projectIds}
          isSelf={isSelf}
          describe={describe}
          onClose={close}
          onSaved={() => {
            close();
            onChanged();
          }}
          onCloseAutoFocus={returnFocus}
        />
      )}
      {temp !== null && (
        <TempPasswordDialog
          password={temp}
          username={user.username}
          onDone={() => {
            setTemp(null);
          }}
          onCloseAutoFocus={returnFocus}
        />
      )}
    </>
  );
}
