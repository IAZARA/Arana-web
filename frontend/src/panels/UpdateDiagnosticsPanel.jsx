import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, Clock3, RefreshCw, SearchX } from "lucide-react";
import { api } from "../api.js";

const COUNTERS = [
  ["discovered", "Descubiertas"],
  ["extracted", "Extraídas"],
  ["classified", "Clasificadas"],
  ["saved", "Nuevas"],
  ["duplicate", "Duplicadas"],
  ["irrelevant", "Irrelevantes"],
  ["failed", "Fallidas"],
];

function jobId(job) {
  return job?.id ?? job?.job_id;
}

function normalizedItems(job) {
  return job?.items ?? job?.job_items ?? job?.incidents ?? [];
}

function counterValue(job, key) {
  const counters = job?.counters ?? job?.counts ?? job?.summary ?? {};
  const aliases = {
    discovered: ["discovered", "found", "found_count"],
    extracted: ["extracted", "extracted_count"],
    classified: ["classified", "relevant", "classified_count"],
    saved: ["saved", "new", "new_count", "inserted"],
    duplicate: ["duplicate", "duplicates", "duplicate_count"],
    irrelevant: ["irrelevant", "irrelevant_count"],
    failed: ["failed", "errors", "failed_count"],
  }[key];
  const found = aliases.find((alias) => counters[alias] !== undefined || job?.[alias] !== undefined);
  return Number(counters[found] ?? job?.[found] ?? 0);
}

function stateLabel(status) {
  return ({ queued: "En espera", running: "En curso", completed: "Completada", failed: "Con fallas" })[status] ?? status ?? "Sin estado";
}

export default function UpdateDiagnosticsPanel({ activeJob, apiClient = api }) {
  const [jobs, setJobs] = useState([]);
  const [selected, setSelected] = useState(activeJob ?? null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");

  const loadHistory = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const payload = await apiClient.jobs({ limit: 12, offset: 0 });
      const items = Array.isArray(payload) ? payload : payload?.items ?? payload?.jobs ?? [];
      setJobs(items);
      if (items.length) setSelected((current) => current ?? items[0]);
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setLoading(false);
    }
  }, [apiClient]);

  useEffect(() => { loadHistory(); }, [loadHistory]);

  useEffect(() => {
    if (!activeJob) return;
    setSelected((current) => jobId(current) === jobId(activeJob) ? { ...current, ...activeJob } : activeJob);
    setJobs((current) => current.some((item) => jobId(item) === jobId(activeJob))
      ? current.map((item) => jobId(item) === jobId(activeJob) ? { ...item, ...activeJob } : item)
      : [activeJob, ...current]);
  }, [activeJob]);

  async function openJob(job) {
    const id = jobId(job);
    setSelected(job);
    setDetailLoading(true);
    setError("");
    try {
      setSelected(await apiClient.job(id));
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setDetailLoading(false);
    }
  }

  const issues = useMemo(() => normalizedItems(selected).filter((item) =>
    item.status === "failed" || item.stage === "failed" || item.error_category || item.error_type || item.error_message || item.error,
  ), [selected]);

  return (
    <section className="job-diagnostics" aria-label="Historial y diagnóstico de actualizaciones">
      <header>
        <div><span>Diagnóstico</span><h2>Qué ocurrió en cada actualización</h2><p>Contadores por etapa e incidencias seguras por URL, sin credenciales ni secretos.</p></div>
        <button type="button" onClick={loadHistory} disabled={loading}><RefreshCw size={16} className={loading ? "spin" : ""} /> Actualizar historial</button>
      </header>

      {error && <div className="diagnostic-error" role="alert"><AlertTriangle size={18} /><span>{error}</span><button onClick={loadHistory}>Reintentar</button></div>}

      <div className="job-diagnostic-layout">
        <div className="job-history" aria-busy={loading}>
          <h3>Últimas ejecuciones</h3>
          {jobs.map((job) => (
            <button type="button" className={jobId(selected) === jobId(job) ? "is-active" : ""} key={jobId(job)} onClick={() => openJob(job)}>
              <span className={`job-state job-state-${job.status}`}>{job.status === "completed" ? <CheckCircle2 size={15} /> : job.status === "failed" ? <AlertTriangle size={15} /> : <Clock3 size={15} />}{stateLabel(job.status)}</span>
              <strong>Actualización #{jobId(job)}</strong>
              <small>{job.started_at ?? job.created_at ?? "Fecha no disponible"}</small>
              <ChevronDown size={15} />
            </button>
          ))}
          {!loading && !jobs.length && <p className="diagnostic-empty">Todavía no hay actualizaciones registradas.</p>}
        </div>

        <div className="job-detail" aria-busy={detailLoading}>
          {selected ? <>
            <div className="job-detail-head"><div><span>{stateLabel(selected.status)}</span><h3>Actualización #{jobId(selected)}</h3></div>{detailLoading && <RefreshCw size={17} className="spin" />}</div>
            <div className="job-counter-grid">
              {COUNTERS.map(([key, label]) => <div key={key} className={key === "failed" && counterValue(selected, key) ? "is-alert" : ""}><span>{label}</span><strong>{counterValue(selected, key)}</strong></div>)}
            </div>
            <section className="job-incidents">
              <h4>Incidencias ({issues.length})</h4>
              {issues.map((item, index) => (
                <article key={item.id ?? `${item.url}-${index}`}>
                  <AlertTriangle size={16} />
                  <div><strong>{item.error_category ?? item.error_type ?? item.category ?? item.stage ?? "Error"}</strong><span>{item.error_message ?? item.error ?? item.message ?? "La URL no pudo procesarse."}</span><small>{item.source_name ?? item.url ?? "URL protegida"}</small></div>
                </article>
              ))}
              {!issues.length && <div className="job-no-incidents"><CheckCircle2 size={17} /> Sin incidencias registradas.</div>}
            </section>
          </> : <div className="diagnostic-empty detail"><SearchX size={24} /><strong>Elegí una ejecución</strong><span>Acá aparecerán su resumen e incidencias.</span></div>}
        </div>
      </div>
    </section>
  );
}
