import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";

/** The label stays "Expert mode"; only aria-pressed carries the state. */
export default function ModeToggle() {
  const { t } = useTranslation();
  const { mode, setMode } = useUiPrefs();
  const expert = mode === "expert";
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant={expert ? "default" : "outline"}
          size="sm"
          aria-pressed={expert}
          onClick={() => {
            setMode(expert ? "beginner" : "expert");
          }}
        >
          {t("prefs.mode.label")}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{t("prefs.mode.help")}</TooltipContent>
    </Tooltip>
  );
}
