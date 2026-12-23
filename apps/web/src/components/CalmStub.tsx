import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { Card } from "@/components/ui/card";
import { PageTitle } from "./PageHeadingLevel.tsx";

/** Placeholder for a Calm page that is not built yet. */
export default function CalmStub({
  titleKey,
  bodyKey,
  labTo,
  labKey = "stub.lab",
}: {
  titleKey: string;
  bodyKey: string;
  labTo?: string | undefined;
  labKey?: string;
}) {
  const { t } = useTranslation();
  return (
    <section className="flex flex-col gap-3.5">
      <PageTitle className="text-[28px] font-extrabold">{t(titleKey)}</PageTitle>
      <Card className="gap-2 px-4">
        <p>{t(bodyKey)}</p>
        {labTo !== undefined && (
          <Link to={labTo} className="font-bold text-primary underline-offset-4 hover:underline">
            {t(labKey)}
          </Link>
        )}
      </Card>
    </section>
  );
}
