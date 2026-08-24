import { useEffect, useMemo, useState } from "react";
import { Bookmark, ChevronDown, Filter, RotateCcw, Save, Trash2 } from "lucide-react";
import {
  DEFAULT_REVIEW_FILTERS,
  activeFilterCount,
  normalizeReviewFilters,
  readSavedViews,
  upsertSavedView,
  writeSavedViews,
} from "../review/filterState.js";

function ScoreField({ label, value, onChange }) {
  return (
    <label>
      <span>{label}</span>
      <div className="score-filter-input">
        <input
          type="number"
          min="0"
          max="100"
          step="5"
          value={value === "" ? "" : Math.round(Number(value) * 100)}
          onChange={(event) => onChange(event.target.value === "" ? "" : Number(event.target.value) / 100)}
          placeholder="0–100"
        />
        <small>%</small>
      </div>
    </label>
  );
}
export function ReviewFilters({ filters, onChange, sources = [], storage = globalThis.localStorage }) {
  const [expanded, setExpanded] = useState(false);
  const [views, setViews] = useState(() => readSavedViews(storage));
  const [viewName, setViewName] = useState("");
  const count = activeFilterCount(filters);
  const normalized = useMemo(() => normalizeReviewFilters(filters), [filters]);

  useEffect(() => {
    if (count) setExpanded(true);
  }, []); // Keep the user's disclosure choice after the first render.

  function update(field, value) {
    onChange({ ...normalized, [field]: value });
  }

  function saveView(event) {
    event.preventDefault();
    const next = upsertSavedView(views, viewName, normalized);
    if (next === views) return;
    setViews(writeSavedViews(next, storage));
    setViewName("");
  }

  function removeView(id) {
    const next = views.filter((view) => view.id !== id);
    setViews(writeSavedViews(next, storage));
  }

  return (
    <section className="review-filters" aria-label="Filtros de revisión">
      <div className="review-filter-summary">
        <button
          type="button"
          className={count ? "filter-disclosure active" : "filter-disclosure"}
          onClick={() => setExpanded((open) => !open)}
          aria-expanded={expanded}
          aria-controls="review-filter-fields"
        >
          <Filter size={16} />
          Filtros {count ? `(${count})` : ""}
          <ChevronDown size={15} className={expanded ? "is-open" : ""} />
        </button>
        <div className="saved-view-list" aria-label="Vistas guardadas">
          <Bookmark size={15} />
          {views.length ? views.map((view) => (
            <span className="saved-view-chip" key={view.id}>
              <button type="button" onClick={() => onChange(view.filters)}>{view.name}</button>
              <button type="button" onClick={() => removeView(view.id)} aria-label={`Eliminar vista ${view.name}`}><Trash2 size={13} /></button>
            </span>
          )) : <small>Sin vistas guardadas</small>}
        </div>
      </div>

      {expanded && (
        <div id="review-filter-fields" className="review-filter-fields">
          <label><span>Desde</span><input aria-label="Fecha desde" type="date" value={normalized.date_from} onChange={(event) => update("date_from", event.target.value)} /></label>
          <label><span>Hasta</span><input aria-label="Fecha hasta" type="date" value={normalized.date_to} onChange={(event) => update("date_to", event.target.value)} /></label>
          <label><span>País</span><input aria-label="País" value={normalized.country} onChange={(event) => update("country", event.target.value)} placeholder="Ej. Brasil" /></label>
          <label><span>Entidad</span><input aria-label="Entidad" value={normalized.entity} onChange={(event) => update("entity", event.target.value)} placeholder="Ej. empresa, persona o producto" /></label>
          <label>
            <span>Fuente</span>
            <select aria-label="Fuente" value={normalized.source_id} onChange={(event) => update("source_id", event.target.value)}>
              <option value="">Todas</option>
              {sources.map((source) => <option value={source.id} key={source.id}>{source.name}</option>)}
            </select>
          </label>
          <ScoreField label="Confianza mínima" value={normalized.confidence_min} onChange={(value) => update("confidence_min", value)} />
          <ScoreField label="Confianza máxima" value={normalized.confidence_max} onChange={(value) => update("confidence_max", value)} />
          <ScoreField label="Afinidad mínima" value={normalized.affinity_min} onChange={(value) => update("affinity_min", value)} />
          <ScoreField label="Afinidad máxima" value={normalized.affinity_max} onChange={(value) => update("affinity_max", value)} />
          <label className="duplicate-filter-toggle">
            <input type="checkbox" checked={normalized.has_duplicates} onChange={(event) => update("has_duplicates", event.target.checked)} />
            <span>Solo posibles duplicados</span>
          </label>
          <button type="button" className="filter-reset" onClick={() => onChange({ ...DEFAULT_REVIEW_FILTERS, search: normalized.search })}>
            <RotateCcw size={15} /> Limpiar filtros
          </button>
          <form className="save-view-form" onSubmit={saveView}>
            <label><span>Guardar esta vista</span><input aria-label="Nombre de la vista" value={viewName} onChange={(event) => setViewName(event.target.value)} placeholder="Ej. Duplicados Brasil" /></label>
            <button type="submit" disabled={!viewName.trim()}><Save size={15} /> Guardar</button>
          </form>
        </div>
      )}
    </section>
  );
}
