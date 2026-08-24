import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock3, Copy, Newspaper, RefreshCw, Search } from "lucide-react";
import { api } from "../api.js";

const METRICS = [
  ["found", "Encontradas", Search],
  ["new", "Nuevas", Newspaper],
  ["duplicates", "Duplicadas", Copy],
  ["relevant", "Relevantes", CheckCircle2],
  ["failed", "Fallidas", AlertTriangle],
];

function metric(metrics, key) {
  const aliases = { found: ["found", "discovered"], new: ["new", "saved"], duplicates: ["duplicates", "duplicate"], relevant: ["relevant", "classified"], failed: ["failed", "errors"] }[key];
  return Number(metrics?.[aliases.find((alias) => metrics?.[alias] !== undefined)] ?? 0);
}
export function SourceMetrics({ sourceId, apiClient = api }) {
  const [metrics, setMetrics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    apiClient.sourceMetrics(sourceId, { signal: controller.signal })
      .then(setMetrics)
      .catch((err) => { if (err?.name !== "AbortError") setError(String(err.message ?? err)); })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, [sourceId, apiClient]);

  if (loading) return <div className="source-metrics-state"><RefreshCw size={16} className="spin" /> Cargando métricas…</div>;
  if (error) return <div className="source-metrics-state error" role="alert"><AlertTriangle size={16} /> {error}</div>;
  return (
    <div className="source-metrics-grid">
      {METRICS.map(([key, label, Icon]) => <div key={key}><Icon size={16} /><span>{label}</span><strong>{metric(metrics, key)}</strong></div>)}
      <div className="source-last-check"><Clock3 size={16} /><span>Última comprobación</span><strong>{metrics?.last_checked_at ?? metrics?.last_check ?? "Sin datos"}</strong></div>
    </div>
  );
}
