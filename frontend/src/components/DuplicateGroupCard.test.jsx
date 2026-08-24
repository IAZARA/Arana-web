import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DuplicateGroupCard } from "./DuplicateGroupCard.jsx";

describe("grupo de posibles duplicados", () => {
  it("muestra medio, fecha, similitud y exige confirmación humana", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    render(<DuplicateGroupCard group={{
      id: 8,
      status: "possible",
      member_count: 2,
      members: [
        { id: 1, title: "Nota principal", media: "Agencia A", publication_date: "2026-07-20", similarity: 1, is_primary: true },
        { id: 2, title: "Versión sindicada", media: "Diario B", publication_date: "2026-07-20", similarity: 0.94, is_primary: false },
      ],
    }} onConfirm={onConfirm} />);

    expect(screen.getByText("Agencia A · 2026-07-20")).toBeVisible();
    expect(screen.getByText("94%")).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Confirmar grupo/ }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("impide confirmar mientras hay cambios sin guardar", async () => {
    const onConfirm = vi.fn();
    render(<DuplicateGroupCard group={{
      id: 9,
      status: "possible",
      member_count: 2,
      members: [],
    }} onConfirm={onConfirm} disabledReason="Guardá los cambios antes de confirmar." />);

    const button = screen.getByRole("button", { name: /Confirmar grupo/ });
    expect(button).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Guardá los cambios");
  });
});
