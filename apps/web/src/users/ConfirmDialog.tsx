import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";

export interface ConfirmDialogProps {
  title: string;
  body: string;
  /** Without a confirm label the dialog only reports (used for errors). */
  confirmLabel?: string;
  danger?: boolean;
  pending?: boolean;
  /** An error line shown inside the dialog. */
  problem?: string | null;
  onConfirm?: () => void;
  onClose: () => void;
  onCloseAutoFocus: (event: Event) => void;
  /** Extra content shown under the body (for example preformatted text). */
  children?: ReactNode;
}

export default function ConfirmDialog({
  title,
  body,
  confirmLabel,
  danger = false,
  pending = false,
  problem = null,
  onConfirm,
  onClose,
  onCloseAutoFocus,
  children,
}: ConfirmDialogProps) {
  const { t } = useTranslation();
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent closeLabel={t("pw.close")} onCloseAutoFocus={onCloseAutoFocus}>
        <div className="flex flex-col gap-1.5">
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{body}</DialogDescription>
        </div>
        {children}
        {problem !== null && (
          <p role="alert" className="m-0 text-sm text-destructive">
            {problem}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onClose}>
            {confirmLabel === undefined ? t("pw.close") : t("pw.cancel")}
          </Button>
          {confirmLabel !== undefined && (
            <Button
              type="button"
              variant={danger ? "default" : "pill"}
              className={
                danger
                  ? "h-11 rounded-full px-5 bg-danger font-bold text-danger-foreground hover:bg-danger/80"
                  : "h-11 px-5"
              }
              disabled={pending}
              onClick={onConfirm}
            >
              {pending ? t("users.working") : confirmLabel}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
