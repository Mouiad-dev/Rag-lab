import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import i18n from "../i18n/index.ts";
import { EmptyState, ErrorState, LoadingState } from "./states.tsx";

afterEach(async () => {
  await i18n.changeLanguage("en");
});

describe("state components", () => {
  it("ErrorState shows the code and a hint for 401", () => {
    render(<ErrorState code="auth_required" kind={401} />);
    expect(screen.getByText(/auth_required/)).toBeInTheDocument();
    expect(screen.getByText("Sign in with an API token")).toBeInTheDocument();
  });

  it("ErrorState shows the start-the-API hint for network errors", () => {
    render(<ErrorState code="network_error" kind="network" />);
    expect(screen.getByText(/network_error/)).toBeInTheDocument();
    expect(screen.getByText("Start the API: `uv run rag-foundry-api`")).toBeInTheDocument();
  });

  it("LoadingState is busy and has an accessible label", () => {
    render(<LoadingState />);
    expect(screen.getByRole("status")).toHaveAttribute("aria-busy", "true");
    expect(screen.getByText("Loading...")).toHaveClass("sr-only");
  });

  it("EmptyState action is reachable by Tab", () => {
    render(
      <EmptyState title="No items" text="Add one." action={<button type="button">Add</button>} />,
    );
    // user-event is not a dependency; a focusable, non-negative-tabindex button is in the Tab order.
    const button = screen.getByRole("button", { name: "Add" });
    expect(button.tabIndex).toBeGreaterThanOrEqual(0);
    button.focus();
    expect(button).toHaveFocus();
  });

  it("renders Arabic text", async () => {
    await i18n.changeLanguage("ar");
    render(<ErrorState code="x" kind={401} />);
    expect(screen.getByText(i18n.t("errorHint.401"))).toBeInTheDocument();
    expect(i18n.t("errorHint.401")).not.toBe("Sign in with an API token");
  });
});
