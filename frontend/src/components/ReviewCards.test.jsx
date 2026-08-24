import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { BulkReviewBar, ReviewCards } from "./ReviewCards.jsx";

const rows = [
  { id: 1, status: "pending", title: "Hallazgo uno", media: "Medio A", confidence: 0.8, learning_score: 0.7, story_group_id: 9 },
  { id: 2, status: "pending", title: "Hallazgo dos", media: "Medio B", confidence: 0.75, learning_score: 0.6, story_group_id: 9 },
];

function Harness({ onReject, onConfirm }) {
  const [selected, setSelected] = useState(new Set());
  function toggle(id) {
    setSelected((current) => {
      const next = new Set(current);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  }
  return <>
    <ReviewCards rows={rows} selectedIds={selected} onToggle={toggle} onOpen={() => {}} selectable />
    <BulkReviewBar selectedCount={selected.size} duplicateReady={selected.size === 2} onReject={onReject} onConfirmDuplicates={onConfirm} onClear={() => setSelected(new Set())} />
  </>;
}

describe("selección múltiple", () => {
  it("solo ofrece rechazo o confirmación de duplicados", async () => {
    const user = userEvent.setup();
    const onReject = vi.fn();
    const onConfirm = vi.fn();
    render(<Harness onReject={onReject} onConfirm={onConfirm} />);

    await user.click(screen.getByLabelText("Seleccionar Hallazgo uno"));
    await user.click(screen.getByLabelText("Seleccionar Hallazgo dos"));
    expect(screen.getByText("2")).toBeVisible();
    expect(screen.queryByRole("button", { name: /Aceptar selección/i })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Rechazar selección" }));
    await user.click(screen.getByRole("button", { name: /Confirmar duplicados/ }));
    expect(onReject).toHaveBeenCalledOnce();
    expect(onConfirm).toHaveBeenCalledOnce();
  });
});
