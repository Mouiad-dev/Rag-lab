import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { MoreHorizontal } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/states";
import type { ApiClient } from "../../api/client.ts";
import { PageTitle } from "../../components/PageHeadingLevel.tsx";
import { useMe } from "../../components/useMe.ts";
import ConfirmDialog from "../../users/ConfirmDialog.tsx";
import { AddCredentialDialog, EditCredentialDialog, problemText } from "./KeyDialogs.tsx";
import { KEYS_QUERY_KEY, failureProblem, keysApi, useKeys, type EndpointView } from "./keysApi.ts";

const PILL = "inline-block rounded-full px-2.5 py-0.5 text-xs font-bold whitespace-nowrap";
const STATUS_CLASS: Record<string, string> = {
  ok: "bg-success-soft text-success-soft-foreground",
  auth_failed: "bg-danger text-danger-foreground",
  failed: "bg-danger text-danger-foreground",
  unreachable: "bg-warning text-warning-foreground",
  not_tested: "bg-secondary text-secondary-foreground",
};

export default function KeysTab({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const me = useMe(client);
  const isAdmin = me.data?.roles?.includes("admin") === true;
  const keys = useKeys(client, isAdmin);
  const [adding, setAdding] = useState(false);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: KEYS_QUERY_KEY });
  };

  const heading = (
    <div>
      <PageTitle className="m-0 text-xl font-extrabold">{t("keys.title")}</PageTitle>
      <p className="m-0 text-sm text-muted-foreground">{t("keys.lede")}</p>
    </div>
  );

  const notAdmin = me.isError || (me.data !== undefined && !isAdmin);

  const storeOn = keys.data?.store_enabled === true;
  const eligible = (keys.data?.endpoints ?? []).filter((e) => e.needs_key && e.credential === null);
  const problem = failureProblem(keys.error);

  let body;
  if (notAdmin) {
    body = (
      <Card className="px-4">
        <p className="m-0">{t("keys.not_admin")}</p>
      </Card>
    );
  } else if (keys.isError) {
    body = (
      <ErrorState
        code={problem?.code ?? (problem === null ? null : String(problem.status))}
        kind={typeof problem?.status === "number" ? problem.status : null}
      />
    );
  } else if (keys.data === undefined) {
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
  } else {
    body = (
      <Card className="gap-0 py-0">
        <ul className="m-0 list-none p-0">
          {keys.data.endpoints.map((e) => (
            <KeyRow key={e.endpoint_id} client={client} endpoint={e} onChanged={refresh} />
          ))}
        </ul>
      </Card>
    );
  }

  return (
    <section className="flex flex-col gap-3.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {heading}
        {!notAdmin && (
          <Button
            type="button"
            variant="pill"
            className="h-10 px-5"
            disabled={!storeOn}
            aria-describedby={keys.data !== undefined && !storeOn ? "keys-store-off" : undefined}
            onClick={() => {
              setAdding(true);
            }}
          >
            {t("keys.add")}
          </Button>
        )}
        {!notAdmin && keys.data !== undefined && !storeOn && (
          <p id="keys-store-off" className="m-0 basis-full text-sm text-muted-foreground">
            {t("keys.store_off")}
          </p>
        )}
      </div>
      {body}
      {adding && (
        <AddCredentialDialog
          client={client}
          endpoints={eligible}
          onClose={() => {
            setAdding(false);
          }}
          onSaved={() => {
            setAdding(false);
            refresh();
          }}
        />
      )}
    </section>
  );
}

type Action = "rename" | "replace" | "delete" | null;

function KeyRow({
  client,
  endpoint,
  onChanged,
}: {
  client: ApiClient;
  endpoint: EndpointView;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [action, setAction] = useState<Action>(null);
  const [tested, setTested] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const cred = endpoint.credential;
  const name = cred?.name ?? endpoint.endpoint_id;
  const raw = tested ?? cred?.last_test_status ?? null;
  const status = raw !== null && raw in STATUS_CLASS ? raw : "not_tested";

  const returnFocus = (event: Event) => {
    event.preventDefault();
    buttonRef.current?.focus();
  };
  const close = () => {
    setAction(null);
    setProblem(null);
    setPending(false);
  };

  const runTest = async () => {
    if (testing) return;
    setTesting(true);
    setNote(null);
    setInfo(null);
    // No key is sent: the server tests the saved key, then the server setting.
    const res = await keysApi(client).test(endpoint.endpoint_id, null);
    setTesting(false);
    if (res.ok) {
      const src = res.value.key_source;
      setTested(src === "none" ? "not_tested" : res.value.status);
      setInfo(t(`keys.test.via_${src}`));
      onChanged();
    } else {
      setNote(problemText(t, res.problem));
    }
  };

  const remove = async () => {
    if (cred === null || pending) return;
    setPending(true);
    setProblem(null);
    const res = await keysApi(client).remove(cred.id);
    setPending(false);
    if (!res.ok) return setProblem(problemText(t, res.problem));
    setAction(null);
    setTested(null);
    setInfo(null);
    onChanged();
  };

  return (
    <li className="flex flex-wrap items-center gap-3.5 border-b border-secondary px-4 py-3.5 last:border-b-0">
      <span
        aria-hidden="true"
        className="flex size-10 items-center justify-center rounded-[10px] bg-primary font-bold text-primary-foreground"
      >
        {name.charAt(0).toUpperCase()}
      </span>
      <div className="min-w-44 flex-1">
        <div className="font-bold">{name}</div>
        <div className="text-[13px] text-muted-foreground">
          {endpoint.adapter} - {t(`keys.source.${endpoint.key_source}`)}
          {cred?.last4 != null && ` - ${t("keys.last4", { last4: cred.last4 })}`}
        </div>
        {info !== null && (
          <div role="status" className="text-[13px] text-muted-foreground">
            {info}
          </div>
        )}
        {note !== null && (
          <div role="alert" className="text-[13px] text-destructive">
            {note}
          </div>
        )}
      </div>
      <span className={`${PILL} ${STATUS_CLASS[status] ?? ""}`}>
        {testing ? t("users.working") : t(`keys.status.${status}`)}
      </span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            ref={buttonRef}
            type="button"
            variant="ghost"
            size="icon"
            className="rounded-full"
            aria-label={t("keys.menu.label", { name })}
          >
            <MoreHorizontal aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-auto min-w-48">
          <DropdownMenuItem
            onSelect={() => {
              void runTest();
            }}
          >
            {t("keys.menu.test")}
          </DropdownMenuItem>
          {cred !== null && (
            <>
              <DropdownMenuItem
                onSelect={() => {
                  setAction("rename");
                }}
              >
                {t("keys.menu.rename")}
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => {
                  setAction("replace");
                }}
              >
                {t("keys.menu.replace")}
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => {
                  setAction("delete");
                }}
              >
                {t("keys.menu.delete")}
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {cred !== null && (action === "rename" || action === "replace") && (
        <EditCredentialDialog
          client={client}
          mode={action}
          credentialId={cred.id}
          currentName={cred.name}
          onClose={close}
          onCloseAutoFocus={returnFocus}
          onSaved={(saved) => {
            if (action === "replace") {
              setTested(saved.last_test_status ?? "not_tested");
              setInfo(null);
            }
            close();
            onChanged();
          }}
        />
      )}
      {action === "delete" && (
        <ConfirmDialog
          title={t("keys.delete.title", { name })}
          body={t("keys.delete.body")}
          confirmLabel={t("keys.delete.confirm")}
          danger
          pending={pending}
          problem={problem}
          onConfirm={() => {
            void remove();
          }}
          onClose={close}
          onCloseAutoFocus={returnFocus}
        />
      )}
    </li>
  );
}
