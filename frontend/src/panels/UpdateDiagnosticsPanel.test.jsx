import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import UpdateDiagnosticsPanel from "./UpdateDiagnosticsPanel.jsx";

describe("diagnósticos de actualización", () => {
  it("muestra un estado recuperable cuando falla el historial", async () => {
    const apiClient = { jobs: vi.fn().mockRejectedValue(new Error("Servidor no disponible")), job: vi.fn() };
    render(<UpdateDiagnosticsPanel apiClient={apiClient} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Servidor no disponible");
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeEnabled();
  });

  it("resume contadores e incidencias de una ejecución", async () => {
    const job = {
      id: 12,
      status: "completed",
      counters: { discovered: 8, extracted: 7, classified: 5, saved: 3, duplicate: 2, irrelevant: 1, failed: 1 },
      items: [{ id: 1, status: "failed", error_category: "timeout", error_message: "Tiempo agotado", url: "https://medio.test/nota" }],
    };
    const apiClient = { jobs: vi.fn().mockResolvedValue({ items: [job], total: 1 }), job: vi.fn().mockResolvedValue(job) };
    render(<UpdateDiagnosticsPanel apiClient={apiClient} />);
    expect(await screen.findByRole("heading", { name: "Actualización #12", level: 3 })).toBeVisible();
    expect(screen.getByText("Tiempo agotado")).toBeVisible();
    expect(screen.getByText("timeout")).toBeVisible();
  });
});
