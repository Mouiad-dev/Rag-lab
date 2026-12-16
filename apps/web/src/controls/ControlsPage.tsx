import { useRef, useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { ErrorState, EmptyState, LoadingState } from "@/components/states";
import { Card } from "@/components/ui/card";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import ControlRow from "./ControlRow.tsx";
import {
  controlErrorMessage,
  ControlsApiError,
  useControls,
  useDeleteControl,
  useSetControl,
  type ControlValue,
} from "./controlsApi.ts";

const GROUPS = ["money", "privacy", "answers", "search", "speed", "files"];

export default function ControlsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const controls = useControls(client, PROJECT_ID);
  const setControl = useSetControl(client, PROJECT_ID);
  const deleteControl = useDeleteControl(client, PROJECT_ID);
  const [target, setTarget] = useState<"me" | "project">("me");
  const targetRefs = useRef<Record<"me" | "project", HTMLButtonElement | null>>({
    me: null,
    project: null,
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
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
                  onSet={(v) => onSet(it.id, v)}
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
    </section>
  );
}
