import { useQuery } from "@tanstack/react-query";
import { useRef, useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { ErrorState, EmptyState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import { costLabel, formatCost } from "../cost/money.ts";
import ControlRow from "./ControlRow.tsx";
import {
  controlErrorMessage,
  ControlsApiError,
  rebuildIndex,
  useControls,
  useDeleteControl,
  useNextEstimate,
  useSetControl,
  type ControlWriteArgs,
  type ControlValue,
} from "./controlsApi.ts";

const GROUPS = ["money", "privacy", "answers", "search", "speed", "files"];

export default function ControlsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const controls = useControls(client, PROJECT_ID);
  const setControl = useSetControl(client, PROJECT_ID);
  const deleteControl = useDeleteControl(client, PROJECT_ID);
  const versions = useQuery({
    queryKey: ["index-versions", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("index_versions_request_failed");
      return data;
    },
  });
  const readyIndex = versions.data?.find((version) => version.state === "ready");
  const estimate = useNextEstimate(client, PROJECT_ID, readyIndex?.id, !versions.isPending);
  const [target, setTarget] = useState<"me" | "project">("me");
  const targetRefs = useRef<Record<"me" | "project", HTMLButtonElement | null>>({
    me: null,
    project: null,
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [pendingPieceChange, setPendingPieceChange] = useState<ControlWriteArgs | null>(null);
  const [reindexNotice, setReindexNotice] = useState<string | null>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const canAdmin = controls.data?.can_admin === true;

  function onSet(id: string, value: ControlValue) {
    setErrors((e) => Object.fromEntries(Object.entries(e).filter(([key]) => key !== id)));
    setControl.mutate(
      { id, target, value },
      {
        onError: (err) => setErrors((e) => ({ ...e, [id]: controlErrorMessage(err) })),
      },
    );
  }

  function onLock(id: string, locked: boolean) {
    setControl.mutate({ id, target: "project", locked });
  }

  function requestSet(id: string, value: ControlValue) {
    if (
      (id === "piece_size" || id === "piece_overlap") &&
      controls.data?.items.find((i) => i.id === id)?.value !== value
    ) {
      returnFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setPendingPieceChange({ id, target, value });
      return;
    }
    onSet(id, value);
  }

  function confirmPieceChange() {
    if (pendingPieceChange === null) return;
    const args = pendingPieceChange;
    setPendingPieceChange(null);
    setErrors((e) => Object.fromEntries(Object.entries(e).filter(([key]) => key !== args.id)));
    setControl.mutate(args, {
      onError: (error) => setErrors((e) => ({ ...e, [args.id]: controlErrorMessage(error) })),
      onSuccess: async (result) => {
        if (!result.reindex_needed) return;
        if (readyIndex === undefined) {
          setReindexNotice(t("controls.reindex.savedForNext"));
          return;
        }
        try {
          await rebuildIndex(client, PROJECT_ID, readyIndex.id);
          setReindexNotice(t("controls.reindex.started"));
        } catch {
          setReindexNotice(t("controls.reindex.failedAfterSave"));
        }
      },
    });
  }

  function closePieceDialog(open: boolean) {
    if (open) return;
    setPendingPieceChange(null);
    queueMicrotask(() => returnFocusRef.current?.focus());
  }

  const estimateCost = estimate.data ? costLabel(estimate.data.estimate.total_max_usd) : null;
  const blockedReason = estimate.data?.estimate.blocked_reason;
  const blockedKeys = {
    paid_calls_off: "controls.blocked.paid_calls_off",
    file_text_not_allowed: "controls.blocked.file_text_not_allowed",
    cost_unbounded: "controls.blocked.cost_unbounded",
    question_cap_reached: "controls.blocked.question_cap_reached",
    monthly_cap_reached: "controls.blocked.monthly_cap_reached",
  } as const;
  const blockedText = blockedReason ? t(blockedKeys[blockedReason]) : null;

  function onTargetKeyDown(event: KeyboardEvent<HTMLButtonElement>, value: "me" | "project") {
    const next =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? value === "me"
          ? "project"
          : "me"
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? value === "me"
            ? "project"
            : "me"
          : null;
    if (next === null) return;
    event.preventDefault();
    setTarget(next);
    targetRefs.current[next]?.focus();
  }

  let body;
  if (controls.isPending) {
    body = <LoadingState rows={6} />;
  } else if (controls.isError) {
    const err = controls.error;
    body = (
      <ErrorState
        code={err instanceof ControlsApiError ? err.code : null}
        kind={err instanceof ControlsApiError && err.status !== 0 ? err.status : "network"}
      />
    );
  } else if (controls.data.items.length === 0) {
    body = <EmptyState title={t("controls.empty")} />;
  } else {
    const items = controls.data.items;
    const groups = [...GROUPS, ...new Set(items.map((i) => i.group))].filter(
      (g, i, all) => all.indexOf(g) === i && items.some((it) => it.group === g),
    );
    body = (
      <div className="columns-1 gap-3.5 md:columns-2">
        {groups.map((g) => (
          <Card
            key={g}
            role="group"
            aria-labelledby={`controls-group-${g}`}
            className="mb-3.5 break-inside-avoid gap-0 px-4 py-3"
          >
            <h2 id={`controls-group-${g}`} className="mb-1 text-base font-bold">
              {t(`controls.group.${g}`, { defaultValue: g })}
            </h2>
            {items
              .filter((it) => it.group === g)
              .map((it) => (
                <ControlRow
                  key={it.id}
                  item={it}
                  error={errors[it.id] ?? null}
                  onSet={(v) => requestSet(it.id, v)}
                  projectMode={target === "project"}
                  onLock={target === "project" ? (locked) => onLock(it.id, locked) : undefined}
                  onUseProject={
                    it.user_value !== null
                      ? () => deleteControl.mutate({ id: it.id, target: "me" })
                      : undefined
                  }
                />
              ))}
          </Card>
        ))}
      </div>
    );
  }

  return (
    <section className="mx-auto flex w-full max-w-[1180px] flex-col gap-3.5">
      <div>
        <h1 className="text-[28px] font-extrabold">{t("controls.title")}</h1>
        <p className="text-sm text-muted-foreground">{t("controls.subtitle")}</p>
        {estimate.isError ? null : (
          <div className="mt-3 inline-flex flex-wrap items-center gap-1 rounded-full bg-card px-4 py-2 text-sm font-semibold text-card-foreground shadow-sm">
            <span>
              {t("controls.nextQuestion", {
                cost: estimate.isPending
                  ? "\u2026"
                  : estimateCost === null
                    ? ""
                    : formatCost(estimateCost, t, { upTo: true }),
              })}
            </span>
            {!estimate.isPending && estimate.isSuccess ? (
              <>
                <span aria-hidden="true">{"\u00b7"}</span>
                <span>
                  {t(
                    estimate.data?.data_location === "online"
                      ? "controls.usesOnlineModel"
                      : "controls.dataStaysLocal",
                  )}
                </span>
              </>
            ) : null}
          </div>
        )}
        {blockedText !== null ? (
          <p role="alert" className="mt-1 text-sm text-warning-foreground">
            {blockedText}
          </p>
        ) : null}
        {reindexNotice !== null ? (
          <p role="status" className="mt-1 text-sm text-muted-foreground">
            {reindexNotice}
          </p>
        ) : null}
        {canAdmin ? (
          <div role="radiogroup" aria-label={t("controls.change_for")} className="mt-3 flex gap-2">
            {(["me", "project"] as const).map((value) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={target === value}
                tabIndex={target === value ? 0 : -1}
                ref={(element) => {
                  targetRefs.current[value] = element;
                }}
                onClick={() => setTarget(value)}
                onKeyDown={(event) => onTargetKeyDown(event, value)}
                className="rounded-full border border-border px-3 py-1.5 text-sm font-semibold aria-checked:bg-primary aria-checked:text-primary-foreground"
              >
                {t(value === "me" ? "controls.me" : "controls.everyone")}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {body}
      <p className="text-xs text-muted-foreground">
        {t(target === "project" && canAdmin ? "controls.footer_everyone" : "controls.footer")}
      </p>
      <Dialog open={pendingPieceChange !== null} onOpenChange={closePieceDialog}>
        <DialogContent
          aria-labelledby="piece-confirm-title"
          aria-describedby="piece-confirm-description"
        >
          <DialogTitle id="piece-confirm-title">{t("controls.reindex.title")}</DialogTitle>
          <DialogDescription id="piece-confirm-description">
            {t("controls.reindex.body")}
          </DialogDescription>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => closePieceDialog(false)}>
              {t("controls.reindex.cancel")}
            </Button>
            <Button type="button" onClick={confirmPieceChange}>
              {t("controls.reindex.confirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
