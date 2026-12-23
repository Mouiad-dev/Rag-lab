import { render } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ProjectName from "./ProjectName.tsx";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
const label = (id: string, among: string[]) =>
  render(<ProjectName id={id} among={among} />).container.textContent;

test("the open project is named and ids are short, unless two would look the same", () => {
  expect(label(PROJECT_ID, [PROJECT_ID, "p-1"])).toBe(`This project ${PROJECT_ID.slice(0, 8)}`);
  expect(label("projects-a", ["projects-a", "other"])).toBe("Project projects");
  expect(label("projects-a", ["projects-a", "projects-b"])).toBe("Project projects-a");
});
