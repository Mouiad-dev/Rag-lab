import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { setToken } from "../api/token.ts";

export default function SignInDialog({
  invalid,
  onClose,
  onSignedIn,
}: {
  invalid: boolean;
  onClose: () => void;
  onSignedIn: () => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState("");
  const [badFormat, setBadFormat] = useState(false);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();
    return () => {
      previous?.focus();
    };
  }, []);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key !== "Tab") return;
    const items = Array.from(
      ref.current?.querySelectorAll<HTMLElement>("input, button:not([disabled])") ?? [],
    );
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) return;
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (setToken(value.trim())) {
      setValue("");
      setBadFormat(false);
      onSignedIn();
    } else {
      setBadFormat(true);
    }
  };

  return (
    <div
      className="fixed inset-0 z-100 flex items-center justify-center bg-black/50"
      data-testid="auth-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-dialog-h"
        className="w-[min(28rem,90vw)] rounded-lg border bg-popover p-6 text-popover-foreground shadow-lg"
        onKeyDown={onKeyDown}
      >
        <h2 id="auth-dialog-h" className="mb-4 text-lg font-semibold">
          {t("auth.signin.title")}
        </h2>
        <form onSubmit={submit} className="flex flex-col gap-3">
          {invalid && (
            <p role="alert" className="text-sm text-destructive">
              {t("auth.signin.invalid")}
            </p>
          )}
          <p className="flex flex-col gap-1">
            <label htmlFor="auth-token-input" className="text-sm font-medium">
              {t("auth.signin.label")}
            </label>
            <input
              id="auth-token-input"
              ref={inputRef}
              type="password"
              autoComplete="off"
              spellCheck={false}
              dir="ltr"
              className="h-8 w-full rounded-lg border border-field-border bg-background px-2.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
              value={value}
              onChange={(e) => {
                setValue(e.target.value);
              }}
            />
          </p>
          {badFormat && (
            <p role="alert" className="text-sm text-destructive">
              {t("auth.signin.format")}
            </p>
          )}
          <div className="flex gap-2">
            <Button type="button" variant="outline" onClick={onClose}>
              {t("auth.signin.cancel")}
            </Button>
            <Button type="submit">{t("auth.signin.submit")}</Button>
          </div>
        </form>
      </div>
    </div>
  );
}
