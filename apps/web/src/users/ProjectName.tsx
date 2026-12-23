import { useTranslation } from "react-i18next";
import { PROJECT_ID } from "../config.ts";

const SHORT = 8;

/** Projects have no names in the API yet: say which one is open here, and keep the id short. */
export default function ProjectName({ id, among }: { id: string; among: readonly string[] }) {
  const { t } = useTranslation();
  const short = id.slice(0, SHORT);
  // Access depends on this label, so two projects must never look the same.
  const unique = among.filter((x) => x.startsWith(short)).length <= 1;
  return (
    <span title={id}>
      {id === PROJECT_ID ? t("users.project.this") : t("users.project.other")}{" "}
      <span dir="ltr" className="font-mono text-xs text-muted-foreground">
        {unique ? short : id}
      </span>
    </span>
  );
}
