import { describe, expect, it } from "vitest";
import { duplicateGroupIdForSelection, filtersToQuery, normalizeReviewFilters, upsertSavedView } from "./filterState.js";

describe("estado de filtros", () => {
  it("serializa filtros combinados y paginación para el backend", () => {
    expect(filtersToQuery({
      date_from: "2026-07-01",
      date_to: "2026-07-20",
      country: "Brasil",
      entity: "OpenAI",
      source_id: "4",
      confidence_min: 0.72,
      confidence_max: 0.98,
      affinity_min: 0.4,
      affinity_max: 0.9,
      has_duplicates: true,
      sort: "publication_date",
      order: "asc",
      limit: 50,
    }, "pending", 100)).toEqual({
      status: "pending",
      limit: 50,
      offset: 100,
      sort: "publication_date",
      order: "asc",
      date_from: "2026-07-01",
      date_to: "2026-07-20",
      country: "Brasil",
      entity: "OpenAI",
      source_id: "4",
      confidence_min: 0.72,
      confidence_max: 0.98,
      affinity_min: 0.4,
      affinity_max: 0.9,
      has_duplicates: true,
    });
  });

  it("normaliza valores inválidos y reemplaza una vista con el mismo nombre", () => {
    const first = upsertSavedView([], "Brasil", { country: "Brasil", confidence_min: 2 });
    const second = upsertSavedView(first, "brasil", { country: "Argentina", limit: 17 });
    expect(second).toHaveLength(1);
    expect(second[0].filters).toMatchObject({ country: "Argentina", confidence_min: "", limit: 25 });
    expect(normalizeReviewFilters({ order: "sideways" }).order).toBe("desc");
  });

  it("solo habilita la confirmación si todas las filas pertenecen al mismo grupo", () => {
    expect(duplicateGroupIdForSelection([
      { id: 1, story_group_id: 7 },
      { id: 2, story_group: { id: 7 } },
    ])).toBe(7);
    expect(duplicateGroupIdForSelection([
      { id: 1, story_group_id: 7 },
      { id: 2 },
    ])).toBeNull();
    expect(duplicateGroupIdForSelection([
      { id: 1, story_group_id: 7 },
      { id: 2, story_group_id: 8 },
    ])).toBeNull();
  });
});
