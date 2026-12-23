import { AlertCircleIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

export function ErrorLine({ text, onRetry }: { text: string; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 px-[18px] py-3 text-destructive">
      <AlertCircleIcon aria-hidden="true" className="size-4 shrink-0" />
      <p>{text}</p>
      <button
        type="button"
        onClick={onRetry}
        className="min-h-11 rounded-full bg-muted px-4 text-sm font-semibold text-foreground outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {t("history.retry")}
      </button>
    </div>
  );
}
