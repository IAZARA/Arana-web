export const SAVED_VIEWS_KEY = "arana-web-review-views-v1";

export const DEFAULT_REVIEW_FILTERS = Object.freeze({
  search: "",
  date_from: "",
  date_to: "",
  country: "",
  entity: "",
  source_id: "",
  confidence_min: "",
  confidence_max: "",
  affinity_min: "",
  affinity_max: "",
  has_duplicates: false,
  sort: "priority",
  order: "desc",
  limit: 25,
});

const FILTER_KEYS = Object.keys(DEFAULT_REVIEW_FILTERS);

function clampScore(value) {
  if (value === "" || value === null || value === undefined) return "";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return "";
  return Math.min(1, Math.max(0, numeric));
}

export function normalizeReviewFilters(value = {}) {
  const next = { ...DEFAULT_REVIEW_FILTERS };
  FILTER_KEYS.forEach((key) => {
    if (Object.prototype.hasOwnProperty.call(value, key)) next[key] = value[key];
  });
  next.search = String(next.search ?? "").trimStart();
  next.date_from = String(next.date_from ?? "");
  next.date_to = String(next.date_to ?? "");
  next.country = String(next.country ?? "");
  next.entity = String(next.entity ?? "");
  next.source_id = String(next.source_id ?? "");
  next.confidence_min = clampScore(next.confidence_min);
  next.confidence_max = clampScore(next.confidence_max);
  next.affinity_min = clampScore(next.affinity_min);
  next.affinity_max = clampScore(next.affinity_max);
  next.has_duplicates = next.has_duplicates === true || next.has_duplicates === "true";
  next.sort = ["priority", "publication_date", "confidence", "affinity", "created_at", "title"].includes(next.sort)
    ? next.sort
    : DEFAULT_REVIEW_FILTERS.sort;
  next.order = next.order === "asc" ? "asc" : "desc";
  const limit = Number(next.limit);
  next.limit = [10, 25, 50, 100].includes(limit) ? limit : DEFAULT_REVIEW_FILTERS.limit;
  return next;
}

export function filtersToQuery(filters, status, offset = 0) {
  const normalized = normalizeReviewFilters(filters);
  const query = { status, limit: normalized.limit, offset, sort: normalized.sort, order: normalized.order };
  FILTER_KEYS.forEach((key) => {
    if (["limit", "sort", "order"].includes(key)) return;
    const value = normalized[key];
    if (value === "" || value === false) return;
    query[key] = value;
  });
  return query;
}

export function duplicateGroupIdForSelection(rows = []) {
  if (rows.length < 2) return null;
  const groupIds = rows.map((row) => row?.story_group?.id ?? row?.story_group_id ?? null);
  if (groupIds.some((groupId) => !groupId)) return null;
  const uniqueGroupIds = new Set(groupIds.map(String));
  return uniqueGroupIds.size === 1 ? groupIds[0] : null;
}

export function activeFilterCount(filters) {
  const value = normalizeReviewFilters(filters);
  return [
    value.date_from,
    value.date_to,
    value.country,
    value.entity,
    value.source_id,
    value.confidence_min,
    value.confidence_max,
    value.affinity_min,
    value.affinity_max,
    value.has_duplicates,
  ].filter((item) => item !== "" && item !== false).length;
}

export function readSavedViews(storage = globalThis.localStorage) {
  try {
    const parsed = JSON.parse(storage?.getItem(SAVED_VIEWS_KEY) ?? "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((view) => view && typeof view.name === "string" && view.name.trim())
      .map((view) => ({ id: String(view.id ?? view.name), name: view.name.trim(), filters: normalizeReviewFilters(view.filters) }));
  } catch {
    return [];
  }
}

export function writeSavedViews(views, storage = globalThis.localStorage) {
  storage?.setItem(SAVED_VIEWS_KEY, JSON.stringify(views));
  return views;
}

export function upsertSavedView(views, name, filters) {
  const cleanName = String(name ?? "").trim();
  if (!cleanName) return views;
  const matching = views.find((view) => view.name.toLocaleLowerCase() === cleanName.toLocaleLowerCase());
  const nextView = {
    id: matching?.id ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`,
    name: cleanName,
    filters: normalizeReviewFilters(filters),
  };
  return matching
    ? views.map((view) => (view.id === matching.id ? nextView : view))
    : [...views, nextView];
}
