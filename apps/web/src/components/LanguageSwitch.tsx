import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { setLanguage } from "../i18n/index.ts";

export default function LanguageSwitch() {
  const { t, i18n } = useTranslation();
  const next = i18n.resolvedLanguage === "ar" ? "en" : "ar";
  const target = t(`lang.${next}`);
  // WCAG 2.5.3: the visible text is part of the accessible name.
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      aria-label={`${t("lang.switch")}: ${target}`}
      onClick={() => void setLanguage(next)}
    >
      {target}
    </Button>
  );
}
