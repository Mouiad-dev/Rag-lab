import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";

export interface TempPasswordDialogProps {
  /** The one-time value, or null when the admin typed the password (nothing to show). */
  password: string | null;
  username: string;
  onDone: () => void;
  /** Lets the opener choose where focus goes when the dialog closes. */
  onCloseAutoFocus?: (event: Event) => void;
}

/**
 * Shown once after a user is added. The password lives only in the parent's state and is dropped
 * when this unmounts. It is never logged, toasted or put in a URL or the query cache.
 */
export default function TempPasswordDialog({
  password,
  username,
  onDone,
  onCloseAutoFocus,
}: TempPasswordDialogProps) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);

  const copy = () => {
    if (password === null) return;
    void navigator.clipboard.writeText(password).then(
      () => {
        setCopied(true);
      },
      () => {
        setCopyFailed(true);
      },
    );
  };

  return (
    <Dialog open onOpenChange={() => undefined}>
      <DialogContent dismissible={false} onCloseAutoFocus={onCloseAutoFocus}>
        <div className="flex flex-col gap-1.5">
          <DialogTitle>{t("users.temp.title")}</DialogTitle>
          <DialogDescription>{t("users.temp.for", { username })}</DialogDescription>
        </div>
        {password !== null && (
          <div className="flex items-center gap-2">
            <code
              dir="ltr"
              className="min-w-0 flex-1 select-all break-all rounded-[10px] bg-secondary px-3.5 py-3 font-mono text-[15px] text-secondary-foreground"
            >
              {password}
            </code>
            <Button type="button" variant="outline" onClick={copy}>
              {copied ? t("users.temp.copied") : t("users.temp.copy")}
            </Button>
          </div>
        )}
        {copyFailed && (
          <p role="alert" className="m-0 text-sm text-destructive">
            {t("users.temp.copy_failed")}
          </p>
        )}
        <p className="m-0 text-sm text-muted-foreground">
          {password === null ? t("users.temp.typed_note") : t("users.temp.note")}
        </p>
        <DialogFooter>
          <Button type="button" variant="pill" className="h-11 px-5" onClick={onDone}>
            {t("users.temp.done")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
