import type { LucideIcon } from "lucide-react";
import { AlertCircleIcon, InboxIcon } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import { errorHintKey, type ErrorKind } from "./errorHints.ts";

export interface EmptyStateProps {
  icon?: LucideIcon;
  title: string;
  text?: string;
  action?: ReactNode;
  className?: string;
}

export function EmptyState({
  icon: Icon = InboxIcon,
  title,
  text,
  action,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center gap-2 rounded-lg border border-dashed p-8 text-center",
        className,
      )}
    >
      <Icon aria-hidden="true" className="size-8 text-muted-foreground" />
      <p className="font-medium">{title}</p>
      {text ? <p className="text-sm text-muted-foreground">{text}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  );
}

export interface LoadingStateProps {
  rows?: number;
  label?: string;
  className?: string;
}

export function LoadingState({ rows = 3, label, className }: LoadingStateProps) {
  const { t } = useTranslation();
  return (
    <div aria-busy="true" role="status" className={cn("flex flex-col gap-2", className)}>
      <span className="sr-only">{label ?? t("state.loading")}</span>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-5 w-full" />
      ))}
    </div>
  );
}

export interface ErrorStateProps {
  /** Machine code from the API error body, or a status label; shown as text. */
  code?: string | null;
  /** HTTP status or "network"; selects the next-step hint. */
  kind?: ErrorKind | null;
  title?: string;
  className?: string;
}

export function ErrorState({ code, kind, title, className }: ErrorStateProps) {
  const { t } = useTranslation();
  const hintKey = errorHintKey(kind);
  return (
    <Alert variant="destructive" className={className}>
      <AlertCircleIcon aria-hidden="true" />
      <AlertTitle>{title ?? t("state.error")}</AlertTitle>
      <AlertDescription>
        {code ? <p>{t("state.errorCode", { code })}</p> : null}
        {hintKey ? <p>{t(hintKey)}</p> : null}
      </AlertDescription>
    </Alert>
  );
}
