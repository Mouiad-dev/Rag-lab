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
import { inputClass } from "../../components/fields.ts";
import type { ApiProblem } from "../../users/apiError.ts";
import type { ApiClient } from "../../api/client.ts";
import { keysApi, type ConnectionTest, type CredentialView, type EndpointView } from "./keysApi.ts";

const FIELD = `${inputClass} h-11 text-start`;
const LABEL = "text-sm font-semibold";

/** Turns an API problem into a plain line. Never includes server text, so no key can leak. */
export function problemText(t: (k: string) => string, p: ApiProblem): string {
  if (p.status === "network") return t("keys.err.network");
  if (p.status === 503) return t("keys.err.store_off");
  if (p.status === 403) return t("keys.err.admin");
  if (p.status === 404) return t("keys.err.gone");
  if (p.status === 409) return t("keys.err.exists");
  if (p.status === 422) return t("keys.err.invalid");
  return t("keys.err.unknown");
}

type Check =
  | { kind: "idle" }
  | { kind: "testing" }
  | { kind: "done"; status: ConnectionTest["status"] }
  | { kind: "error"; text: string };

export function AddCredentialDialog({
  client,
  endpoints,
  onClose,
  onSaved,
}: {
  client: ApiClient;
  /** Endpoints that need a key and have no saved credential. */
  endpoints: readonly EndpointView[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const [picked, setPicked] = useState<EndpointView | null>(null);
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent closeLabel={t("pw.close")}>
        {picked === null ? (
          <PickStep endpoints={endpoints} onPick={setPicked} />
        ) : (
          <KeyForm
            client={client}
            endpoint={picked}
            onBack={() => {
              setPicked(null);
            }}
            onSaved={onSaved}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function PickStep({
  endpoints,
  onPick,
}: {
  endpoints: readonly EndpointView[];
  onPick: (e: EndpointView) => void;
}) {
  const { t } = useTranslation();
  const [find, setFind] = useState("");
  const needle = find.trim().toLowerCase();
  const shown = endpoints.filter(
    (e) =>
      needle === "" ||
      e.endpoint_id.toLowerCase().includes(needle) ||
      e.adapter.toLowerCase().includes(needle),
  );
  return (
    <div className="flex flex-col gap-3.5">
      <div className="flex flex-col gap-1.5">
        <DialogTitle>{t("keys.add.title")}</DialogTitle>
        <DialogDescription>{t("keys.add.more")}</DialogDescription>
      </div>
      <label htmlFor="keys-find" className={LABEL}>
        {t("keys.add.which")}
      </label>
      <input
        id="keys-find"
        type="search"
        autoComplete="off"
        placeholder={t("keys.add.search")}
        value={find}
        onChange={(e) => {
          setFind(e.target.value);
        }}
        className={FIELD}
      />
      {shown.length === 0 ? (
        <p className="m-0 text-sm text-muted-foreground">{t("keys.add.none")}</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
          {shown.map((e) => (
            <li key={e.endpoint_id}>
              <button
                type="button"
                onClick={() => {
                  onPick(e);
                }}
                className="flex min-h-11 w-full items-center gap-3 rounded-lg border border-border bg-transparent p-2.5 text-start text-sm outline-none hover:bg-secondary focus-visible:ring-3 focus-visible:ring-ring"
              >
                <span
                  aria-hidden="true"
                  className="flex size-7 items-center justify-center rounded-md bg-primary text-[13px] font-bold text-primary-foreground"
                >
                  {e.endpoint_id.charAt(0).toUpperCase()}
                </span>
                <span dir="ltr">{e.endpoint_id}</span>
                <span className="ms-auto text-[13px] text-muted-foreground">{e.adapter}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function KeyForm({
  client,
  endpoint,
  onBack,
  onSaved,
}: {
  client: ApiClient;
  endpoint: EndpointView;
  onBack: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(endpoint.endpoint_id);
  // The key lives only in this component state. It is cleared right after a save.
  const [key, setKey] = useState("");
  const [check, setCheck] = useState<Check>({ kind: "idle" });
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const runTest = async () => {
    if (key === "" || check.kind === "testing") return;
    setCheck({ kind: "testing" });
    const res = await keysApi(client).test(endpoint.endpoint_id, key);
    setCheck(
      res.ok
        ? { kind: "done", status: res.value.status }
        : { kind: "error", text: problemText(t, res.problem) },
    );
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (pending) return;
    if (name.trim() === "") return setProblem(t("keys.err.name"));
    if (key === "") return setProblem(t("keys.err.key"));
    setProblem(null);
    setPending(true);
    const res = await keysApi(client).create(endpoint.endpoint_id, name.trim(), key);
    setPending(false);
    if (!res.ok) return setProblem(problemText(t, res.problem));
    setKey("");
    onSaved();
  };

  return (
    <form
      onSubmit={(e) => {
        void save(e);
      }}
      noValidate
      className="flex flex-col gap-3.5"
    >
      <div className="flex flex-col gap-1.5">
        <DialogTitle>{endpoint.endpoint_id}</DialogTitle>
        <DialogDescription>{t("keys.form.lede", { adapter: endpoint.adapter })}</DialogDescription>
      </div>
      {check.kind === "done" && (
        <p
          role="status"
          className={`m-0 rounded-lg px-3 py-2.5 text-sm ${
            check.status === "ok"
              ? "bg-success-soft text-success-soft-foreground"
              : "bg-warning text-warning-foreground"
          }`}
        >
          {t(check.status === "ok" ? "keys.test.success" : `keys.test.${check.status}`)}
        </p>
      )}
      {check.kind === "error" && (
        <p role="alert" className="m-0 text-sm text-destructive">
          {check.text}
        </p>
      )}
      <label htmlFor="keys-name" className={LABEL}>
        {t("keys.form.name")}
      </label>
      <input
        id="keys-name"
        autoComplete="off"
        value={name}
        onChange={(e) => {
          setName(e.target.value);
        }}
        className={FIELD}
      />
      <label htmlFor="keys-key" className={LABEL}>
        {t("keys.form.key")}
      </label>
      <input
        id="keys-key"
        type="password"
        autoComplete="off"
        spellCheck={false}
        dir="ltr"
        value={key}
        onChange={(e) => {
          setKey(e.target.value);
          setCheck({ kind: "idle" });
        }}
        className={FIELD}
      />
      {problem !== null && (
        <p role="alert" className="m-0 text-sm text-destructive">
          {problem}
        </p>
      )}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onBack}>
          {t("keys.form.back")}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={key === "" || check.kind === "testing"}
          onClick={() => {
            void runTest();
          }}
        >
          {check.kind === "testing" ? t("users.working") : t("keys.form.test")}
        </Button>
        <Button type="submit" variant="pill" className="h-11 px-5" disabled={pending}>
          {pending ? t("users.working") : t("keys.form.save")}
        </Button>
      </DialogFooter>
    </form>
  );
}

/** Rename (visible text field) or replace key (password field) for a saved credential. */
export function EditCredentialDialog({
  client,
  mode,
  credentialId,
  currentName,
  onClose,
  onSaved,
  onCloseAutoFocus,
}: {
  client: ApiClient;
  mode: "rename" | "replace";
  credentialId: string;
  currentName: string;
  onClose: () => void;
  onSaved: (saved: CredentialView) => void;
  onCloseAutoFocus: (event: Event) => void;
}) {
  const { t } = useTranslation();
  const [value, setValue] = useState(mode === "rename" ? currentName : "");
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (pending) return;
    if (value.trim() === "") {
      return setProblem(t(mode === "rename" ? "keys.err.name" : "keys.err.key"));
    }
    setProblem(null);
    setPending(true);
    const res = await keysApi(client).patch(
      credentialId,
      mode === "rename" ? { name: value.trim() } : { api_key: value },
    );
    setPending(false);
    if (!res.ok) return setProblem(problemText(t, res.problem));
    setValue("");
    onSaved(res.value);
  };

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent closeLabel={t("pw.close")} onCloseAutoFocus={onCloseAutoFocus}>
        <form
          onSubmit={(e) => {
            void submit(e);
          }}
          noValidate
          className="flex flex-col gap-3.5"
        >
          <div className="flex flex-col gap-1.5">
            <DialogTitle>
              {t(mode === "rename" ? "keys.rename.title" : "keys.replace.title", {
                name: currentName,
              })}
            </DialogTitle>
            <DialogDescription>
              {t(mode === "rename" ? "keys.rename.body" : "keys.replace.body")}
            </DialogDescription>
          </div>
          <label htmlFor="keys-edit" className={LABEL}>
            {t(mode === "rename" ? "keys.form.name" : "keys.form.key")}
          </label>
          {mode === "rename" ? (
            <input
              id="keys-edit"
              autoComplete="off"
              value={value}
              onChange={(e) => {
                setValue(e.target.value);
              }}
              className={FIELD}
            />
          ) : (
            <input
              id="keys-edit"
              type="password"
              autoComplete="off"
              spellCheck={false}
              dir="ltr"
              value={value}
              onChange={(e) => {
                setValue(e.target.value);
              }}
              className={FIELD}
            />
          )}
          {problem !== null && (
            <p role="alert" className="m-0 text-sm text-destructive">
              {problem}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>
              {t("pw.cancel")}
            </Button>
            <Button type="submit" variant="pill" className="h-11 px-5" disabled={pending}>
              {pending ? t("users.working") : t("keys.form.save")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
