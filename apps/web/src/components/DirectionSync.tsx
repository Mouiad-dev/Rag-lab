import type { ReactNode } from "react";
import { Direction } from "radix-ui";
import { useTranslation } from "react-i18next";

/** Feeds Radix primitives the current direction. i18n/index.ts remains the only writer of <html dir>. */
export default function DirectionSync({ children }: { children: ReactNode }) {
  // useTranslation re-renders this component on `languageChanged`.
  const { i18n } = useTranslation();
  const dir = i18n.dir(i18n.resolvedLanguage);
  return <Direction.DirectionProvider dir={dir}>{children}</Direction.DirectionProvider>;
}
