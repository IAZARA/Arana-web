import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { BulkRejectModal } from "./BulkRejectModal.jsx";

function Harness() {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" onClick={() => setOpen(true)}>Abrir rechazo</button>
    {open && <BulkRejectModal count={2} busy={false} error="" onClose={() => setOpen(false)} onConfirm={vi.fn()} />}
  </>;
}

describe("rechazo por lote", () => {
  it("atrapa el foco en el diálogo y lo devuelve al disparador", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: "Abrir rechazo" });
    await user.click(trigger);

    const reason = screen.getByRole("textbox", { name: "Motivo común del rechazo" });
    await waitFor(() => expect(reason).toHaveFocus());
    await user.type(reason, "Contenido irrelevante");

    const close = screen.getByRole("button", { name: "Cerrar" });
    const confirm = screen.getByRole("button", { name: "Confirmar rechazo" });
    close.focus();
    await user.tab({ shift: true });
    expect(confirm).toHaveFocus();
    await user.tab();
    expect(close).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });
});
