import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { DEFAULT_REVIEW_FILTERS, SAVED_VIEWS_KEY } from "../review/filterState.js";
import { ReviewFilters } from "./ReviewFilters.jsx";

function Harness() {
  const [filters, setFilters] = useState(DEFAULT_REVIEW_FILTERS);
  return <ReviewFilters filters={filters} onChange={setFilters} sources={[{ id: 3, name: "Alerta Brasil" }]} />;
}

describe("ReviewFilters", () => {
  beforeEach(() => localStorage.clear());

  it("guarda y recupera una vista local", async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(screen.getByRole("button", { name: /^Filtros/ }));
    await user.type(screen.getByLabelText("País"), "Brasil");
    await user.selectOptions(screen.getByLabelText("Fuente"), "3");
    await user.type(screen.getByLabelText("Nombre de la vista"), "Prioridad Brasil");
    await user.click(screen.getByRole("button", { name: "Guardar" }));

    const saved = JSON.parse(localStorage.getItem(SAVED_VIEWS_KEY));
    expect(saved[0].filters).toMatchObject({ country: "Brasil", source_id: "3" });
    expect(screen.getByRole("button", { name: "Prioridad Brasil" })).toBeVisible();

    await user.clear(screen.getByLabelText("País"));
    expect(screen.getByLabelText("País")).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "Prioridad Brasil" }));
    expect(screen.getByLabelText("País")).toHaveValue("Brasil");
  });

  it("expone todos los filtros avanzados de forma accesible", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: /^Filtros/ }));
    expect(screen.getByLabelText("Fecha desde")).toBeVisible();
    expect(screen.getByLabelText("Fecha hasta")).toBeVisible();
    expect(screen.getByLabelText("Entidad")).toBeVisible();
    expect(screen.getByText("Solo posibles duplicados")).toBeVisible();
    expect(screen.getByText("Confianza mínima")).toBeVisible();
    expect(screen.getByText("Afinidad máxima")).toBeVisible();
  });
});
