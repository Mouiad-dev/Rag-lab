import { useTranslation } from "react-i18next";
import LanguageSwitch from "./components/LanguageSwitch.tsx";

export default function App() {
  const { t } = useTranslation();
  return (
    <main>
      <h1>{t("app.title")}</h1>
      <LanguageSwitch />
    </main>
  );
}
