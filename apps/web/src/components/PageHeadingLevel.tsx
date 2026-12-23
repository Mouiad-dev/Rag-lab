import { createContext, useContext, type ReactNode } from "react";

/** Heading level for a page title: 1 by default, 2 when the page is hosted inside DevLayout. */
export const PageHeadingLevelContext = createContext<1 | 2>(1);

export function PageTitle({ className, children }: { className?: string; children: ReactNode }) {
  const level = useContext(PageHeadingLevelContext);
  return level === 2 ? (
    <h2 className={className}>{children}</h2>
  ) : (
    <h1 className={className}>{children}</h1>
  );
}
