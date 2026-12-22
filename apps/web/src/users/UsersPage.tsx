import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState } from "@/components/states";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { useMe } from "../components/useMe.ts";
import { readProblem, type ApiProblem } from "./apiError.ts";
import AddUserDialog, { type CreatedUser } from "./AddUserDialog.tsx";
import TempPasswordDialog from "./TempPasswordDialog.tsx";
import UserRowMenu from "./UserRowMenu.tsx";

type UserView = components["schemas"]["UserView"];

const QUERY_KEY = ["admin-users"] as const;

class UsersFailure extends Error {
  readonly problem: ApiProblem;
  constructor(problem: ApiProblem) {
    super(problem.code ?? `http_${String(problem.status)}`);
    this.problem = problem;
  }
}

const PILL = "inline-block rounded-full px-2.5 py-0.5 text-xs font-bold whitespace-nowrap";
const TH = "px-4 py-2.5 text-start text-xs font-bold text-muted-foreground";
const TD = "px-4 py-3 align-middle";

export default function UsersPage({ client }: { client: ApiClient }) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const me = useMe(client);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const [adding, setAdding] = useState(false);
  // The one-time password lives only here (component state), never in a query or mutation cache.
  const [created, setCreated] = useState<CreatedUser | null>(null);

  const users = useQuery({
    queryKey: QUERY_KEY,
    retry: false,
    queryFn: async (): Promise<UserView[]> => {
      try {
        const { data, error, response } = await client.GET("/api/v1/admin/users");
        if (data === undefined) throw new UsersFailure(readProblem(error, response.status));
        return data;
      } catch (e) {
        if (e instanceof UsersFailure) throw e;
        throw new UsersFailure({ status: "network", code: null, reason: null });
      }
    },
  });

  const fmt = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  const addButton = (
    <Button
      type="button"
      variant="pill"
      className="h-10 px-5"
      disabled={me.data === undefined}
      onClick={() => {
        setAdding(true);
      }}
    >
      {t("users.add")}
    </Button>
  );

  const failure = users.error instanceof UsersFailure ? users.error.problem : null;
  const notAdmin = failure?.status === 403 && failure.code === "admin_required";

  let body;
  if (notAdmin) {
    body = (
      <Card className="px-4">
        <p className="m-0">{t("users.not_admin")}</p>
      </Card>
    );
  } else if (users.isError) {
    body = (
      <ErrorState
        code={failure?.code ?? (failure === null ? null : String(failure.status))}
        kind={failure?.status ?? null}
      />
    );
  } else if (users.isPending) {
    body = (
      <Card className="gap-0 py-0">
        <div role="status" aria-busy="true" className="flex flex-col gap-3 p-4">
          <span className="sr-only">{t("state.loading")}</span>
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-6 w-full" />
          ))}
        </div>
      </Card>
    );
  } else if (users.data.length === 0) {
    body = (
      <Card className="px-4">
        <EmptyState title={t("users.empty")} action={addButton} />
      </Card>
    );
  } else {
    body = (
      <Card className="relative gap-0 overflow-x-auto py-0">
        <table className="w-full min-w-[640px] border-collapse text-sm">
          <thead>
            <tr className="border-b border-secondary">
              <th scope="col" className={TH}>
                {t("users.col.name")}
              </th>
              <th scope="col" className={TH}>
                {t("users.col.role")}
              </th>
              <th scope="col" className={TH}>
                {t("users.col.projects")}
              </th>
              <th scope="col" className={TH}>
                {t("users.col.status")}
              </th>
              <th scope="col" className={TH}>
                {t("users.col.last")}
              </th>
              <th scope="col" className={TH}>
                <span className="sr-only">{t("users.col.actions")}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {users.data.map((u) => (
              <tr key={u.id} className="border-b border-secondary last:border-b-0">
                <td className={TD}>
                  <div className="font-bold">{u.display_name}</div>
                  <div className="text-xs text-muted-foreground">
                    <span dir="ltr">{u.username}</span>
                  </div>
                </td>
                <td className={TD}>
                  <span
                    className={`${PILL} ${
                      u.role === "admin"
                        ? "bg-success-soft text-success-soft-foreground"
                        : "bg-secondary text-secondary-foreground"
                    }`}
                  >
                    {t(`role.${u.role}`)}
                  </span>
                </td>
                <td className={TD}>{t("users.projects", { count: u.project_ids.length })}</td>
                <td className={TD}>
                  {u.disabled ? (
                    <span className={`${PILL} bg-secondary text-secondary-foreground`}>
                      {t("users.status.disabled")}
                    </span>
                  ) : u.must_change_password ? (
                    <span className={`${PILL} bg-warning text-warning-foreground`}>
                      {t("users.status.must_change")}
                    </span>
                  ) : (
                    <span className={`${PILL} bg-success-soft text-success-soft-foreground`}>
                      {t("users.status.active")}
                    </span>
                  )}
                </td>
                <td className={`${TD} whitespace-nowrap text-muted-foreground`}>
                  {u.last_login_at === null
                    ? t("users.never")
                    : fmt.format(new Date(u.last_login_at))}
                </td>
                <td className={`${TD} text-end`}>
                  {me.data !== undefined && (
                    <UserRowMenu
                      client={client}
                      user={u}
                      projectIds={me.data.project_ids}
                      isSelf={me.data.actor_id === u.username}
                      onChanged={() => {
                        void queryClient.invalidateQueries({ queryKey: QUERY_KEY });
                      }}
                      onGone={() => {
                        // The row disappears: refresh, then move focus to the page heading.
                        void queryClient.invalidateQueries({ queryKey: QUERY_KEY }).then(() => {
                          // After the closing dialog has finished handing focus back.
                          setTimeout(() => headingRef.current?.focus(), 0);
                        });
                      }}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    );
  }

  return (
    <section className="flex flex-col gap-3.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1
            ref={headingRef}
            tabIndex={-1}
            className="m-0 text-[28px] font-extrabold outline-none"
          >
            {t("users.title")}
          </h1>
          <p className="m-0 text-sm text-muted-foreground">{t("users.lede")}</p>
        </div>
        {!notAdmin && addButton}
        {!notAdmin && me.isError && (
          <p role="alert" className="m-0 basis-full text-sm text-destructive">
            {t("users.me_failed")}
          </p>
        )}
      </div>
      {body}
      {adding && me.data !== undefined && (
        <AddUserDialog
          client={client}
          projectIds={me.data.project_ids}
          onClose={() => {
            setAdding(false);
          }}
          onCreated={(c) => {
            setAdding(false);
            setCreated(c);
            void queryClient.invalidateQueries({ queryKey: QUERY_KEY });
          }}
        />
      )}
      {created !== null && (
        <TempPasswordDialog
          password={created.temporaryPassword}
          username={created.username}
          onDone={() => {
            setCreated(null);
          }}
        />
      )}
    </section>
  );
}
