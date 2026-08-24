import { Fragment, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpenText,
  Bot,
  ChevronLeft,
  ChevronRight,
  Check,
  CircleAlert,
  ClipboardCheck,
  Clock3,
  Database,
  Download,
  Eye,
  EyeOff,
  FileCheck2,
  FileSpreadsheet,
  Gauge,
  Globe2,
  House,
  Info,
  ListFilter,
  MapPinned,
  Network,
  Play,
  Plus,
  RefreshCw,
  Route,
  Search,
  Settings,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  TableProperties,
  Workflow,
  X,
} from "lucide-react";
import { api } from "./api.js";
import { BulkRejectModal } from "./components/BulkRejectModal.jsx";
import { DuplicateGroupCard } from "./components/DuplicateGroupCard.jsx";
import { BulkReviewBar, ReviewCards } from "./components/ReviewCards.jsx";
import { ReviewFilters } from "./components/ReviewFilters.jsx";
import { SourceMetrics } from "./components/SourceMetrics.jsx";
import { DEFAULT_REVIEW_FILTERS, duplicateGroupIdForSelection, filtersToQuery } from "./review/filterState.js";
import aranaWebLogo from "./assets/arana-web-logo.png";

const HelpPanel = lazy(() => import("./panels/HelpPanel.jsx"));
const UpdateDiagnosticsPanel = lazy(() => import("./panels/UpdateDiagnosticsPanel.jsx"));
const LazyAgGrid = lazy(() => import("./components/LazyAgGrid.jsx"));

const tabs = [
  { id: "home", label: "Inicio", icon: House, group: "Flujo principal" },
  { id: "update", label: "Actualizar", icon: RefreshCw, group: "Flujo principal" },
  { id: "pending", label: "Revisar", icon: ClipboardCheck, group: "Flujo principal" },
  { id: "exports", label: "Exportar", icon: FileSpreadsheet, group: "Flujo principal" },
  { id: "accepted", label: "Aceptadas", icon: Check, group: "Biblioteca" },
  { id: "rejected", label: "Rechazadas", icon: X, group: "Biblioteca" },
  { id: "base", label: "Base historica", icon: TableProperties, group: "Biblioteca" },
  { id: "sources", label: "Alertas y sitios", icon: Globe2, group: "Herramientas" },
  { id: "rules", label: "Modelo y reglas", icon: Settings, group: "Herramientas" },
  { id: "config", label: "Configuracion", icon: SlidersHorizontal, group: "Herramientas" },
  { id: "docs", label: "Ayuda", icon: BookOpenText, group: "Herramientas" },
];

const navigationGroups = ["Flujo principal", "Biblioteca", "Herramientas"];

function StatusBadge({ value }) {
  const labels = {
    pending: "Pendiente",
    accepted: "Aceptada",
    rejected: "Rechazada",
    historic: "Historica",
  };
  return <span className={`badge badge-${value}`}>{labels[value] ?? value}</span>;
}
function Confidence({ value, compactLabel = false }) {
  const pct = Math.round((Number(value) || 0) * 100);
  const tone = pct >= 75 ? "high" : pct >= 45 ? "medium" : "low";
  return (
    <span className={`confidence confidence-${tone}`}>
      <span style={{ width: `${pct}%` }} />
      <strong>{compactLabel ? "IA " : ""}{pct}%</strong>
    </span>
  );
}

function AffinityScore({ value, compact = false }) {
  if (value === null || value === undefined || value === "") {
    return <span className="learning-score learning-score-empty">Sin afinidad</span>;
  }
  const pct = Math.round((Number(value) || 0) * 100);
  const tone = pct >= 62 ? "high" : pct <= 38 ? "low" : "medium";
  const label = pct >= 62 ? "Alta" : pct <= 38 ? "Baja" : "Media";
  return (
    <span
      className={`learning-score learning-score-${tone}`}
      aria-label={`Afinidad temática ${label}, ${pct} de 100. Es una prioridad de revisión, no una probabilidad.`}
      title="Similitud con la base histórica y, cuando hay evidencia suficiente, preferencia humana validada. No es una probabilidad."
    >
      <span>{compact ? `${pct}/100` : `${label} · ${pct}`}</span>
    </span>
  );
}

function useMediaQuery(query) {
  const [matches, setMatches] = useState(() => window.matchMedia?.(query).matches ?? true);
  useEffect(() => {
    const media = window.matchMedia?.(query);
    if (!media) return undefined;
    const update = () => setMatches(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, [query]);
  return matches;
}

export default function App() {
  const [active, setActive] = useState("home");
  const [health, setHealth] = useState(null);
  const [stats, setStats] = useState(null);
  const [shellError, setShellError] = useState("");
  const [shellLoading, setShellLoading] = useState(true);
  const [updateJob, setUpdateJob] = useState(null);
  const [updateBusy, setUpdateBusy] = useState(false);
  const [updateError, setUpdateError] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(() => window.localStorage.getItem("arana-web-sidebar") !== "hidden");

  const refreshShell = useCallback(async () => {
    setShellLoading(true);
    const [healthResult, statsResult] = await Promise.allSettled([api.health(), api.stats()]);
    const errors = [];
    if (healthResult.status === "fulfilled") setHealth(healthResult.value);
    else errors.push(healthResult.reason?.message || "No se pudo consultar el motor");
    if (statsResult.status === "fulfilled") setStats(statsResult.value);
    else errors.push(statsResult.reason?.message || "No se pudieron consultar las metricas");
    setShellError(errors.join(" "));
    setShellLoading(false);
  }, []);

  useEffect(() => {
    refreshShell();
  }, [refreshShell]);

  useEffect(() => {
    if (!updateJob || ["completed", "failed"].includes(updateJob.status)) return undefined;

    let cancelled = false;
    const jobId = updateJob.id ?? updateJob.job_id;
    const intervalId = window.setInterval(async () => {
      try {
        const next = await api.job(jobId);
        if (cancelled) return;
        setUpdateJob(next);
        if (["completed", "failed"].includes(next.status)) {
          setUpdateBusy(false);
          refreshShell();
        }
      } catch (err) {
        if (cancelled) return;
        setUpdateError(String(err.message ?? err));
        setUpdateBusy(false);
      }
    }, 1400);

    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
  }, [updateJob?.id, updateJob?.job_id, updateJob?.status, refreshShell]);

  function toggleSidebar(nextOpen) {
    setSidebarOpen(nextOpen);
    window.localStorage.setItem("arana-web-sidebar", nextOpen ? "open" : "hidden");
  }

  return (
    <main className={sidebarOpen ? "app-shell" : "app-shell sidebar-hidden"}>
      {!sidebarOpen && (
        <button className="sidebar-reveal logo-reveal" onClick={() => toggleSidebar(true)} title="Mostrar menu" aria-label="Mostrar menu">
          <img src={aranaWebLogo} alt="" />
        </button>
      )}
      {sidebarOpen && <aside className="sidebar">
        <div className="brand">
          <button className="brand-main brand-button" onClick={() => toggleSidebar(false)} title="Ocultar menu" aria-label="Ocultar menu">
            <img className="brand-logo" src={aranaWebLogo} alt="Logo de Araña Web" />
            <div>
              <strong>Araña Web</strong>
              <span>Monitoreo web con criterio</span>
            </div>
          </button>
        </div>
        <nav aria-label="Navegacion principal">
          {navigationGroups.map((group) => (
            <div className="sidebar-nav-group" key={group}>
              <span>{group}</span>
              {tabs.filter((tab) => tab.group === group).map((tab) => {
                const Icon = tab.icon;
                return (
                  <button
                    key={tab.id}
                    className={active === tab.id ? "active" : ""}
                    onClick={() => setActive(tab.id)}
                    aria-current={active === tab.id ? "page" : undefined}
                  >
                    <Icon size={18} />
                    {tab.label}
                    {tab.id === "pending" && Number(stats?.pending ?? 0) > 0 && <em>{stats.pending}</em>}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>
      </aside>}

      <section className="workspace">
        <header className="topbar">
          <div>
            <h1>{tabs.find((tab) => tab.id === active)?.label}</h1>
            <p>{subtitle(active)}</p>
          </div>
          <div className="metrics">
            <Metric icon={ShieldCheck} label="Pendientes" value={stats?.pending ?? "-"} />
            <Metric icon={Gauge} label="Alertas" value={stats?.sources ?? "-"} />
            <Metric icon={FileSpreadsheet} label="Filas base" value={stats?.imported_rows ?? "-"} />
          </div>
        </header>
        <nav className="mobile-tabs" aria-label="Navegacion principal">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            return (
              <button key={tab.id} className={active === tab.id ? "active" : ""} onClick={() => setActive(tab.id)} aria-current={active === tab.id ? "page" : undefined}>
                <Icon size={17} />
                {tab.label}
              </button>
            );
          })}
        </nav>

        {active === "home" && (
          <HomePanel
            health={health}
            stats={stats}
            job={updateJob}
            loading={shellLoading}
            error={shellError}
            onRefresh={refreshShell}
            onNavigate={setActive}
          />
        )}
        {active === "update" && (
          <UpdatePanel
            job={updateJob}
            setJob={setUpdateJob}
            busy={updateBusy}
            setBusy={setUpdateBusy}
            error={updateError}
            setError={setUpdateError}
            sourceCount={stats?.sources ?? 0}
          />
        )}
        {active === "docs" && (
          <Suspense fallback={<section className="panel"><PanelState icon={BookOpenText} title="Abriendo la ayuda" text="Cargando el manual visual…" busy /></section>}>
            <HelpPanel health={health} stats={stats} />
          </Suspense>
        )}
        {active === "config" && <ConfigPanel health={health} onSaved={refreshShell} />}
        {active === "base" && <BasePanel />}
        {["pending", "accepted", "rejected"].includes(active) && <ArticlesPanel status={active} onChanged={refreshShell} />}
        {active === "rules" && <RulesPanel />}
        {active === "sources" && <SourcesPanel />}
        {active === "exports" && <ExportsPanel stats={stats} health={health} />}
      </section>
    </main>
  );
}

function subtitle(tab) {
  return {
    home: "Estado del sistema y próximos pasos para convertir noticias en una base validada.",
    update: "Busca noticias recientes en la web y las deja listas para revisar.",
    docs: "Manual visual y tecnico del flujo, estructura, IA, validacion y exportacion.",
    config: "Cambio del proveedor, deployment, endpoint y claves del modelo de IA.",
    base: "Vista completa de la hoja Articulos, con formato de grilla tipo Excel.",
    pending: "Noticias nuevas listas para validar con contexto, afinidad y trazabilidad.",
    accepted: "Noticias aprobadas que entraran en el Excel exportado.",
    rejected: "Noticias descartadas para mejorar futuras busquedas.",
    rules: "Entidades, fuentes y criterios que usa la clasificación.",
    sources: "Alertas RSS y sitios guardados como refuerzo de la busqueda amplia.",
    exports: "Salida compatible con la hoja Articulos del Excel de Araña Web.",
  }[tab];
}

function normalizeLearningSummary(model) {
  const source = model ?? {};
  const historicExamples = Number(source.historic_examples ?? source.examples ?? 0);
  const accepted = Number(source.accepted_examples ?? source.review_progress?.accepted ?? 0);
  const rejected = Number(source.rejected_examples ?? source.review_progress?.rejected ?? 0);
  const reviewProgress = source.review_progress ?? {};
  const requiredPerClass = Number(reviewProgress.required_per_class ?? 5);
  const reviewed = Number(
    reviewProgress.reviewed
      ?? reviewProgress.current
      ?? Math.min(accepted, requiredPerClass) + Math.min(rejected, requiredPerClass),
  );
  const target = Number(reviewProgress.target ?? reviewProgress.minimum ?? requiredPerClass * 2);
  const rawReliability = source.reliability;
  const reliabilityValue =
    typeof rawReliability === "string"
      ? rawReliability
      : rawReliability?.label ?? rawReliability?.level ?? (historicExamples >= 80 ? "high" : historicExamples >= 25 ? "medium" : "insufficient");
  const reliability = ({ insufficient: "Inicial", low: "Baja", medium: "Media", high: "Alta" })[String(reliabilityValue).toLowerCase()] ?? reliabilityValue;
  const validation = source.validation ?? {};
  const validationReady = Boolean(validation.ready ?? validation.validated ?? validation.available ?? source.probability_ready ?? false);
  return {
    ready: Boolean(source.ready ?? historicExamples > 1),
    scoreKind: source.score_kind ?? "affinity",
    historicExamples,
    accepted,
    rejected,
    vocabularySize: Number(source.vocabulary_size ?? 0),
    probabilityReady: Boolean(source.probability_ready ?? false),
    reliability,
    validation,
    validationReady,
    reviewed,
    target,
    message: source.message,
  };
}

function HomePanel({ health, stats, job, loading, error, onRefresh, onNavigate }) {
  const statuses = stats?.statuses ?? {};
  const pending = Number(stats?.pending ?? statuses.pending ?? 0);
  const accepted = Number(statuses.accepted ?? 0);
  const importedRows = Number(stats?.imported_rows ?? 0);
  const model = normalizeLearningSummary(health?.learning_model);
  const systemReady = Boolean(health?.ok);
  const progress = model.target ? Math.min(100, Math.round((model.reviewed / model.target) * 100)) : 0;
  const steps = [
    {
      id: "update",
      icon: RefreshCw,
      step: "01",
      title: "Actualizar fuentes",
      text: "Descubri noticias nuevas desde la web, alertas guardadas y enlaces puntuales.",
      meta: job?.status ? `Ultimo proceso: ${jobStatus(job.status)}` : `${formatNumber(stats?.sources ?? 0)} alertas activas`,
      action: "Buscar noticias",
    },
    {
      id: "pending",
      icon: ClipboardCheck,
      step: "02",
      title: "Revisar con criterio",
      text: "Contrasta el contenido, corrige campos y confirma o descarta cada hallazgo.",
      meta: pending ? `${formatNumber(pending)} pendientes` : "Cola al dia",
      action: pending ? "Revisar pendientes" : "Ver revision",
      featured: pending > 0,
    },
    {
      id: "exports",
      icon: FileSpreadsheet,
      step: "03",
      title: "Exportar la base",
      text: "Uní el histórico con los artículos aceptados en un Excel genérico y portable.",
      meta: `${formatNumber(importedRows + accepted)} filas estimadas`,
      action: "Preparar exportacion",
    },
  ];

  return (
    <section className="panel home-panel" aria-busy={loading}>
      <div className="home-hero">
        <div className="home-hero-copy">
          <span className={systemReady ? "system-pill online" : "system-pill offline"}>
            <i /> {loading ? "Comprobando sistema" : systemReady ? "Sistema operativo" : "Conexion pendiente"}
          </span>
          <h2>De noticias dispersas a una base lista para decidir.</h2>
          <p>Un flujo guiado para descubrir, validar y exportar informacion con control humano en cada paso.</p>
          <div className="home-hero-actions">
            <button className="primary" onClick={() => onNavigate(pending ? "pending" : "update")}>
              {pending ? <ClipboardCheck size={18} /> : <RefreshCw size={18} />}
              {pending ? `Revisar ${formatNumber(pending)} pendientes` : "Iniciar actualizacion"}
            </button>
            <button onClick={onRefresh} disabled={loading}>
              <RefreshCw size={17} className={loading ? "spin" : ""} />
              Actualizar estado
            </button>
          </div>
        </div>
        <div className="home-snapshot" aria-label="Resumen operativo">
          <div><span>Base histórica</span><strong>{formatNumber(importedRows)}</strong><small>filas importadas</small></div>
          <div><span>Validadas</span><strong>{formatNumber(accepted)}</strong><small>listas para exportar</small></div>
          <div><span>Por revisar</span><strong>{formatNumber(pending)}</strong><small>requieren decision</small></div>
        </div>
      </div>

      {error && (
        <div className="home-alert" role="alert">
          <CircleAlert size={18} />
          <span>{error}</span>
          <button onClick={onRefresh}>Reintentar</button>
        </div>
      )}

      <div className="home-section-head">
        <div><span>Flujo de trabajo</span><h3>Tu proximo paso, siempre visible</h3></div>
        <small>Actualizar → Revisar → Exportar</small>
      </div>
      <div className="home-flow-grid">
        {steps.map((step) => {
          const Icon = step.icon;
          return (
            <article className={step.featured ? "home-flow-card featured" : "home-flow-card"} key={step.id}>
              <div className="home-flow-icon"><Icon size={22} /></div>
              <span>{step.step}</span>
              <h3>{step.title}</h3>
              <p>{step.text}</p>
              <small>{step.meta}</small>
              <button onClick={() => onNavigate(step.id)}>
                {step.action} <Route size={16} />
              </button>
            </article>
          );
        })}
      </div>

      <div className="home-insight-grid">
        <section className="home-model-card">
          <div className="home-card-head">
            <div><Bot size={19} /><span>Prioridad temática</span></div>
            <strong>{model.reliability}</strong>
          </div>
          <h3>Afinidad con la base histórica</h3>
          <p>Primero ordena por similitud con el historico; con evidencia humana suficiente incorpora preferencia supervisada y validada. No representa una probabilidad de acierto.</p>
          <div className="home-model-progress">
            <div><span>Progreso de revision</span><strong>{model.reviewed}/{model.target}</strong></div>
            <progress max="100" value={progress} />
          </div>
          <dl>
            <div><dt>Ejemplos historicos</dt><dd>{formatNumber(model.historicExamples)}</dd></div>
            <div><dt>Probabilidad calibrada</dt><dd>{model.probabilityReady ? "Disponible" : "Aun no"}</dd></div>
            <div><dt>Validacion</dt><dd>{model.validationReady ? "Lista" : "En progreso"}</dd></div>
          </dl>
          <button onClick={() => onNavigate("rules")}>Ver modelo y reglas</button>
        </section>

        <section className="home-status-card">
          <div className="home-card-head"><div><Gauge size={19} /><span>Estado tecnico</span></div></div>
          <div className="home-status-list">
            <div><span><i className={health?.ok ? "ok" : "warn"} /> Backend y SQLite</span><strong>{health?.ok ? "Conectados" : "Sin confirmar"}</strong></div>
            <div><span><i className={health?.ai_configured ? "ok" : "neutral"} /> Clasificacion</span><strong>{health?.ai_configured ? health?.ai_model || "IA configurada" : "Reglas locales"}</strong></div>
            <div>
              <span><i className={health?.crawl4ai_enabled && health?.crawl4ai_available ? "ok" : "neutral"} /> Extraccion web</span>
              <strong>{!health?.crawl4ai_enabled ? "Crawl4AI desactivado" : health?.crawl4ai_available ? "Crawl4AI listo" : "Extractor local"}</strong>
            </div>
            <div><span><i className={health?.excel_exists ? "ok" : "warn"} /> Excel configurado</span><strong>{health?.excel_exists ? "Encontrado" : "No encontrado"}</strong></div>
          </div>
          <button onClick={() => onNavigate("config")}>Abrir configuracion</button>
        </section>
      </div>
    </section>
  );
}

const initialAiConfigForm = {
  ai_provider: "local",
  ai_base_url: "",
  ai_model: "",
  ai_api_key: "",
  ai_api_key_header: "auto",
  ai_response_format: "json_object",
  ai_temperature: "0.1",
  ai_timeout_seconds: "40",
  ai_max_tokens: "",
  azure_openai_endpoint: "",
  azure_openai_deployment: "",
  azure_openai_api_key: "",
  azure_openai_api_version: "2024-06-01",
};

const configTourSteps = [
  {
    title: "1. Elegi el proveedor",
    text: "Usa Azure OpenAI v1 si tenes un recurso de Azure moderno. Usa OpenAI-compatible para cualquier API con /chat/completions.",
  },
  {
    title: "2. Aplica un preset",
    text: "El preset completa el modo recomendado y deja listos los campos que tenes que revisar.",
  },
  {
    title: "3. Completa endpoint, modelo y clave",
    text: "En Azure, el modelo suele ser el nombre del deployment. La clave no se muestra de vuelta y debe reingresarse si cambias el origen del endpoint.",
  },
  {
    title: "4. Proba la conexion",
    text: "El boton envia una llamada corta al proveedor con los valores actuales del formulario, incluso antes de guardar.",
  },
  {
    title: "5. Guarda y reinicia",
    text: "Guardar escribe el .env. Reinicia FastAPI para que las actualizaciones reales usen el nuevo motor.",
  },
];

function ConfigPanel({ health, onSaved }) {
  const [config, setConfig] = useState(null);
  const [form, setForm] = useState(initialAiConfigForm);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState(null);
  const [tourOpen, setTourOpen] = useState(() => window.localStorage.getItem("arana-web-config-tour") !== "closed");
  const [tourStep, setTourStep] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api.config();
      const nextForm = { ...initialAiConfigForm };
      Object.keys(initialAiConfigForm).forEach((key) => {
        if (data.values?.[key] !== undefined && data.values?.[key] !== null) {
          nextForm[key] = String(data.values[key]);
        }
      });
      setConfig(data);
      setForm({
        ...nextForm,
        ai_api_key: "",
        azure_openai_api_key: "",
      });
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function setField(field, value) {
    setNotice("");
    setTestResult(null);
    setForm((current) => ({ ...current, [field]: value }));
  }

  function applyRecipe(recipe) {
    setForm((current) => ({ ...current, ...recipe.form }));
    setTestResult(null);
    setNotice(`${recipe.title} cargado en el formulario.`);
  }

  function closeTour() {
    setTourOpen(false);
    window.localStorage.setItem("arana-web-config-tour", "closed");
  }

  async function save(event) {
    event.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const data = await api.saveAiConfig(normalizeAiConfigPayload(form));
      setConfig(data);
      setNotice(data.restart_required ? "Guardado. Reinicia el backend para aplicar el nuevo motor." : "Sin cambios para guardar.");
      onSaved?.();
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setSaving(false);
    }
  }

  async function testConnection() {
    setTesting(true);
    setError("");
    setNotice("");
    setTestResult(null);
    try {
      const data = await api.testAiConfig(normalizeAiConfigPayload(form));
      setTestResult(data);
      if (data.ok) setNotice("Conexion probada correctamente.");
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setTesting(false);
    }
  }

  const active = config?.active ?? {};
  const values = config?.values ?? {};
  const providerLabel = active.configured ? active.provider || health?.ai_provider || "configurado" : "Reglas locales";
  const modelLabel = active.model || health?.ai_model || "Sin modelo activo";
  const hasAnyKey = values.has_ai_api_key || values.has_azure_openai_api_key;
  const currentTour = configTourSteps[tourStep];

  if (loading && !config) {
    return <section className="panel config-panel">Cargando configuracion...</section>;
  }

  return (
    <section className="panel config-panel">
      <div className="config-hero">
        <div className="config-icon">
          <SlidersHorizontal size={30} />
        </div>
        <div>
          <span>Motor intercambiable</span>
          <h2>Configuracion de API e IA</h2>
          <p>El cambio se guarda en el `.env` del proyecto. Las claves no se muestran de vuelta y un endpoint de otro origen exige reingresarlas.</p>
        </div>
        <div className="config-hero-actions">
          <button onClick={() => setTourOpen(true)} type="button">
            <Route size={16} />
            Tour
          </button>
          <button onClick={load} type="button">
            <RefreshCw size={16} className={loading ? "spin" : ""} />
            Actualizar
          </button>
        </div>
      </div>

      {error && (
        <div className="config-alert error">
          <CircleAlert size={18} />
          <span>{error}</span>
        </div>
      )}
      {notice && (
        <div className="config-alert success">
          <Check size={18} />
          <span>{notice}</span>
        </div>
      )}

      <div className="config-status-grid">
        <ConfigStatusItem icon={Bot} label="Proveedor activo" value={providerLabel} detail={modelLabel} />
        <ConfigStatusItem icon={Database} label="Backend UI" value={api.baseUrl} detail="URL usada por el frontend" />
        <ConfigStatusItem icon={ShieldCheck} label="Credenciales" value={hasAnyKey ? "Cargadas" : "Pendientes"} detail="Se preservan si el endpoint conserva su origen" />
        <ConfigStatusItem icon={FileCheck2} label="Archivo .env" value={config?.env_path ? "Destino listo" : "Sin ruta"} detail={config?.env_path ?? ""} />
      </div>

      {tourOpen && (
        <section className="config-tour">
          <div className="config-tour-progress">
            {configTourSteps.map((step, index) => (
              <button key={step.title} className={index === tourStep ? "active" : ""} type="button" onClick={() => setTourStep(index)} aria-label={step.title}>
                {index + 1}
              </button>
            ))}
          </div>
          <div>
            <span>Tour de configuracion</span>
            <strong>{currentTour.title}</strong>
            <p>{currentTour.text}</p>
          </div>
          <div className="config-tour-actions">
            <button type="button" onClick={() => setTourStep((step) => Math.max(0, step - 1))} disabled={tourStep === 0}>
              Anterior
            </button>
            <button type="button" onClick={() => setTourStep((step) => Math.min(configTourSteps.length - 1, step + 1))} disabled={tourStep === configTourSteps.length - 1}>
              Siguiente
            </button>
            <button type="button" onClick={closeTour}>
              Cerrar
            </button>
          </div>
        </section>
      )}

      <div className="config-layout">
        <form className="config-form" onSubmit={save}>
          <div className="config-form-head">
            <div>
              <h3>Proveedor y modelo</h3>
              <span>Selecciona el modo que va a usar el clasificador semantico.</span>
            </div>
            <div className="config-form-actions">
              <button type="button" onClick={testConnection} disabled={testing}>
                {testing ? <RefreshCw size={16} className="spin" /> : <Network size={16} />}
                Probar conexion
              </button>
              <button className="primary" type="submit" disabled={saving}>
                {saving ? <RefreshCw size={16} className="spin" /> : <Check size={16} />}
                Guardar configuracion
              </button>
            </div>
          </div>

          {testResult && <ConfigTestResult result={testResult} />}

          <div className="config-fields">
            <ConfigField label="Proveedor">
              <select value={form.ai_provider} onChange={(event) => setField("ai_provider", event.target.value)}>
                <option value="local">local</option>
                <option value="azure-openai-v1">azure-openai-v1</option>
                <option value="azure-openai-legacy">azure-openai-legacy</option>
                <option value="openai-compatible">openai-compatible</option>
              </select>
            </ConfigField>
            <ConfigField label="Formato de respuesta">
              <select value={form.ai_response_format} onChange={(event) => setField("ai_response_format", event.target.value)}>
                <option value="json_object">json_object</option>
                <option value="">sin modo JSON</option>
              </select>
            </ConfigField>
            <ConfigField label="Temperatura">
              <input value={form.ai_temperature} onChange={(event) => setField("ai_temperature", event.target.value)} inputMode="decimal" />
            </ConfigField>
            <ConfigField label="Timeout segundos">
              <input value={form.ai_timeout_seconds} onChange={(event) => setField("ai_timeout_seconds", event.target.value)} inputMode="numeric" />
            </ConfigField>
          </div>

          <div className="config-section-title">
            <Database size={17} />
            Azure OpenAI
          </div>
          <div className="config-fields">
            <ConfigField label="AZURE_OPENAI_ENDPOINT">
              <input value={form.azure_openai_endpoint} onChange={(event) => setField("azure_openai_endpoint", event.target.value)} placeholder="https://tu-recurso.openai.azure.com" />
            </ConfigField>
            <ConfigField label="AZURE_OPENAI_DEPLOYMENT">
              <input value={form.azure_openai_deployment} onChange={(event) => setField("azure_openai_deployment", event.target.value)} placeholder="nombre-del-deployment" />
            </ConfigField>
            <ConfigField label="AZURE_OPENAI_API_KEY">
              <input value={form.azure_openai_api_key} onChange={(event) => setField("azure_openai_api_key", event.target.value)} placeholder={values.has_azure_openai_api_key ? "Clave cargada: dejar vacio para conservar" : "Pegar clave de Azure"} type="password" />
            </ConfigField>
            <ConfigField label="AZURE_OPENAI_API_VERSION">
              <input value={form.azure_openai_api_version} onChange={(event) => setField("azure_openai_api_version", event.target.value)} placeholder="2024-06-01" />
            </ConfigField>
          </div>

          <div className="config-section-title">
            <Network size={17} />
            OpenAI-compatible
          </div>
          <div className="config-fields">
            <ConfigField label="AI_BASE_URL">
              <input value={form.ai_base_url} onChange={(event) => setField("ai_base_url", event.target.value)} placeholder="https://api.openai.com/v1" />
            </ConfigField>
            <ConfigField label="AI_MODEL">
              <input value={form.ai_model} onChange={(event) => setField("ai_model", event.target.value)} placeholder="nombre-del-modelo" />
            </ConfigField>
            <ConfigField label="AI_API_KEY">
              <input value={form.ai_api_key} onChange={(event) => setField("ai_api_key", event.target.value)} placeholder={values.has_ai_api_key ? "Clave cargada: dejar vacio para conservar" : "Pegar clave generica"} type="password" />
            </ConfigField>
            <ConfigField label="AI_API_KEY_HEADER">
              <select value={form.ai_api_key_header} onChange={(event) => setField("ai_api_key_header", event.target.value)}>
                <option value="auto">auto</option>
                <option value="bearer">bearer</option>
                <option value="api-key">api-key</option>
              </select>
            </ConfigField>
            <ConfigField label="AI_MAX_TOKENS">
              <input value={form.ai_max_tokens} onChange={(event) => setField("ai_max_tokens", event.target.value)} inputMode="numeric" placeholder="opcional" />
            </ConfigField>
          </div>
        </form>

        <aside className="config-recipes">
          <div className="config-recipes-head">
            <Sparkles size={18} />
            <strong>Presets rapidos</strong>
          </div>
          {configRecipes.map((recipe) => (
            <article className="config-recipe" key={recipe.key}>
              <strong>{recipe.title}</strong>
              <p>{recipe.text}</p>
              <button type="button" onClick={() => applyRecipe(recipe)}>
                Aplicar preset
              </button>
            </article>
          ))}
          <div className="config-restart-note">
            <CircleAlert size={18} />
            <span>Despues de guardar, reinicia FastAPI para que el proceso lea el `.env` nuevo.</span>
          </div>
        </aside>
      </div>
    </section>
  );
}

function normalizeAiConfigPayload(form) {
  const numericFields = new Set(["ai_temperature", "ai_timeout_seconds", "ai_max_tokens"]);
  const payload = {};
  Object.entries(form).forEach(([key, value]) => {
    if (!(key in initialAiConfigForm)) return;
    if (typeof value === "string" && value.trim() === "") return;
    if (numericFields.has(key)) {
      const numeric = Number(value);
      if (Number.isFinite(numeric)) payload[key] = numeric;
      return;
    }
    payload[key] = typeof value === "string" ? value.trim() : value;
  });
  return payload;
}

function ConfigField({ label, children }) {
  return (
    <label className="config-field">
      <span>{label}</span>
      {children}
    </label>
  );
}

function ConfigStatusItem({ icon: Icon, label, value, detail }) {
  return (
    <div className="config-status-item">
      <Icon size={18} />
      <span>{label}</span>
      <strong>{value || "-"}</strong>
      <small>{detail || "-"}</small>
    </div>
  );
}

function ConfigTestResult({ result }) {
  const ok = Boolean(result.ok);
  const skipped = Boolean(result.skipped);
  return (
    <div className={ok ? "config-test-result success" : skipped ? "config-test-result neutral" : "config-test-result error"}>
      {ok ? <Check size={18} /> : skipped ? <CircleAlert size={18} /> : <X size={18} />}
      <div>
        <strong>{ok ? "Conexion correcta" : skipped ? "Prueba omitida" : "No se pudo conectar"}</strong>
        <span>{result.message}</span>
        {(result.provider || result.model || result.status_code || result.latency_ms) && (
          <small>
            {[result.provider, result.model, result.status_code ? `HTTP ${result.status_code}` : "", result.latency_ms ? `${result.latency_ms} ms` : ""]
              .filter(Boolean)
              .join(" · ")}
          </small>
        )}
        {result.detail && <code>{result.detail}</code>}
      </div>
    </div>
  );
}

function BasePanel() {
  const [rows, setRows] = useState([]);
  const [columns, setColumns] = useState([]);
  const [search, setSearch] = useState("");
  const [rowHeight, setRowHeight] = useState(30);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api.base();
      setColumns(data.columns ?? []);
      setRows(data.rows ?? []);
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const columnDefs = useMemo(
    () => [
      {
        headerName: "#",
        field: "__row_number",
        width: 72,
        pinned: "left",
        lockPinned: true,
        suppressMovable: true,
        filter: false,
        resizable: false,
      },
      ...columns.map((column) => ({
        headerName: column,
        field: column,
        width: widthForBaseColumn(column),
        minWidth: 96,
        pinned: column === "Articulo_ID" ? "left" : undefined,
        valueFormatter: (params) => (params.value == null ? "" : params.value),
      })),
    ],
    [columns],
  );

  const defaultColDef = useMemo(
    () => ({
      sortable: true,
      filter: true,
      floatingFilter: true,
      resizable: true,
      editable: false,
    }),
    [],
  );

  return (
    <section className="base-panel" aria-busy={loading}>
      <div className="base-toolbar">
        <div className="search">
          <Search size={16} />
          <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Buscar en toda la Base" />
        </div>
        <div className="density-control">
          <span>Altura de filas</span>
          <input
            type="range"
            min="24"
            max="58"
            value={rowHeight}
            onChange={(event) => setRowHeight(Number(event.target.value))}
          />
          <strong>{rowHeight}px</strong>
        </div>
        <button onClick={load} disabled={loading}>
          <RefreshCw size={16} />
          Refrescar
        </button>
      </div>
      <div className="base-status">
        {error ? (
          <span className="base-error" role="alert"><CircleAlert size={15} /> {error} <button onClick={load}>Reintentar</button></span>
        ) : (
          <><span>{loading ? "Cargando base…" : `${rows.length.toLocaleString("es-AR")} filas`}</span><span>{columns.length} columnas disponibles</span></>
        )}
      </div>
      <div className="ag-theme-quartz arana-grid base-grid">
        <Suspense fallback={<div className="grid-lazy-state" role="status">Cargando grilla…</div>}>
          <LazyAgGrid
            rowData={rows}
            columnDefs={columnDefs}
            defaultColDef={defaultColDef}
            rowHeight={rowHeight}
            headerHeight={34}
            floatingFiltersHeight={30}
            quickFilterText={search}
            theme="legacy"
            animateRows={false}
            enableCellTextSelection
            ensureDomOrder
            getRowId={(params) => String(params.data.__row_id)}
          />
        </Suspense>
      </div>
    </section>
  );
}

const legacyProviderPattern = new RegExp(["deep\\s*seek", ["deep", "seek"].join(""), ["deep", "sek"].join("")].join("|"), "gi");

function modelAgnosticText(value) {
  return String(value ?? "").replace(legacyProviderPattern, "modelo de IA");
}

function affinityReason(value) {
  return modelAgnosticText(value)
    .replace(/(\d+)%\s+probable\s+aceptacion\s*;?/gi, "Afinidad historica $1/100;")
    .replace(/probabilidad\s+de\s+aceptacion/gi, "afinidad con aceptaciones historicas");
}

function formatNumber(value) {
  return Number(value || 0).toLocaleString("es-AR");
}

function widthForBaseColumn(column) {
  if (column.includes("Titulo")) return 360;
  if (column.includes("Descripcion")) return 420;
  if (column.includes("URL")) return 320;
  if (column.includes("Palabras")) return 280;
  if (column.includes("Geo")) return 190;
  if (column.includes("Fecha")) return 180;
  if (["Articulo_ID", "Idioma", "Unidad", "Dia", "Semana", "Quincena", "Trimestre", "Año"].includes(column)) return 120;
  return Math.min(Math.max(column.length * 9 + 36, 140), 240);
}

function Metric({ icon: Icon, label, value }) {
  return (
    <div className="metric">
      <Icon size={17} />
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function UpdatePanel({ job, setJob, busy, setBusy, error, setError, sourceCount }) {
  const [queries, setQueries] = useState("");
  const [urls, setUrls] = useState("");
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const sourceModalRef = useRef(null);
  const sourceTriggerRef = useRef(null);

  const manualSourceCount = useMemo(
    () =>
      urls
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean).length,
    [urls],
  );
  const queryList = useMemo(
    () =>
      queries
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean),
    [queries],
  );
  const canRun = queryList.length > 0 || manualSourceCount > 0;

  useEffect(() => {
    if (!sourcesOpen) return undefined;
    function handleKeyDown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        setSourcesOpen(false);
        return;
      }
      if (event.key !== "Tab" || !sourceModalRef.current) return;
      const focusable = [...sourceModalRef.current.querySelectorAll('button:not(:disabled), textarea:not(:disabled)')];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      sourceTriggerRef.current?.focus();
    };
  }, [sourcesOpen]);

  async function run() {
    setError("");
    setBusy(true);
    try {
      const payload = {
        queries: queryList,
        urls: urls
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean),
        limit_per_source: 6,
        max_articles: 45,
        use_news_search: queryList.length > 0,
        timespan: "7d",
      };
      const created = await api.update(payload);
      setJob(created);
    } catch (err) {
      setError(String(err.message ?? err));
      setBusy(false);
    }
  }

  return (
    <section className="panel update-panel">
      <div className={busy ? "action-band is-running" : "action-band"}>
        <button className="primary" onClick={run} disabled={busy || !canRun} title={canRun ? "Iniciar rastreo" : "Agregá al menos una consulta o un enlace"}>
          {busy ? <RefreshCw className="spin" size={18} /> : <Play size={18} />}
          Actualizar
        </button>
        <div>
          <strong>Rastrear contenido nuevo</strong>
          <span>Buscá cualquier tema en la web y combiná las consultas con tus fuentes guardadas.</span>
        </div>
        <button className="source-button" onClick={() => setSourcesOpen(true)} ref={sourceTriggerRef} aria-expanded={sourcesOpen} aria-controls="update-source-modal">
          <Plus size={18} />
          Enlaces para esta busqueda
          {!!manualSourceCount && <em>{manualSourceCount}</em>}
        </button>
      </div>
      <div className="query-builder">
        <label className="field" htmlFor="update-queries">
          <span>Temas o consultas</span>
          <textarea
            id="update-queries"
            value={queries}
            onChange={(event) => setQueries(event.target.value)}
            placeholder={'inteligencia artificial\nenergías renovables\n"regulación fintech"'}
            aria-describedby="update-queries-help"
          />
        </label>
        <div id="update-queries-help">
          <strong>{queryList.length ? `${queryList.length} ${queryList.length === 1 ? "consulta lista" : "consultas listas"}` : "Definí qué querés encontrar"}</strong>
          <span>Una consulta por línea. Usá comillas para una frase exacta; sin comillas se buscan todas las palabras. También podés procesar enlaces puntuales sin una consulta.</span>
        </div>
      </div>
      {job && (
        <div className={busy ? "update-runner is-active" : "update-runner"} role="status" aria-live="polite">
          <div className="runner-orbit" aria-hidden="true">
            <span />
            <i />
            <b />
            <em />
          </div>
          <div className="runner-copy">
            <div>
              <strong>{jobStatus(job.status)}</strong>
              <span>{job.message}</span>
            </div>
            <progress max="100" value={job.progress ?? 0} />
            <small>
              {busy
                ? "Rastreando medios, alertas y enlaces agregados"
                : job.status === "completed"
                  ? "Actualizacion terminada"
                  : "Revisar detalle del proceso"}
            </small>
          </div>
          {!!job.errors?.length && <pre>{job.errors.join("\n")}</pre>}
        </div>
      )}
      {sourcesOpen && (
        <div className="source-modal-backdrop" role="presentation" onMouseDown={() => setSourcesOpen(false)}>
          <section id="update-source-modal" className="source-modal" role="dialog" aria-modal="true" aria-label="Enlaces para esta busqueda" onMouseDown={(event) => event.stopPropagation()} ref={sourceModalRef}>
            <header>
              <div>
                <Globe2 size={20} />
                <strong>Enlaces para esta busqueda</strong>
                <span>{sourceCount} alertas guardadas + {manualSourceCount} fuentes para esta actualizacion</span>
              </div>
              <button onClick={() => setSourcesOpen(false)} title="Cerrar" aria-label="Cerrar">
                <X size={18} />
              </button>
            </header>
            <label className="field">
              <span>Enlaces de noticias, medios o RSS</span>
              <textarea
                value={urls}
                onChange={(event) => setUrls(event.target.value)}
                placeholder="https://medio.com/noticia-uno&#10;https://otro-medio.com/rss"
                autoFocus
              />
            </label>
            <footer>
              <span>{manualSourceCount ? `${manualSourceCount} fuentes listas` : "Sin fuentes adicionales"}</span>
              <button className="primary" onClick={() => setSourcesOpen(false)}>
                Usar en esta actualizacion
              </button>
            </footer>
          </section>
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <Suspense fallback={<PanelState icon={Clock3} title="Cargando diagnóstico" text="Preparando el historial de actualizaciones…" busy />}>
        <UpdateDiagnosticsPanel activeJob={job} />
      </Suspense>
    </section>
  );
}

function jobStatus(status) {
  return (
    {
      queued: "En espera",
      running: "Buscando",
      completed: "Listo",
      failed: "Revisar",
    }[status] ?? status
  );
}

function ArticlesPanel({ status, onChanged }) {
  const showDesktopGrid = useMediaQuery("(min-width: 901px)");
  const [rows, setRows] = useState([]);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState(DEFAULT_REVIEW_FILTERS);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [sources, setSources] = useState([]);
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const [selected, setSelected] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [saveState, setSaveState] = useState("idle");
  const [detailSaveState, setDetailSaveState] = useState("idle");
  const [decisionIntent, setDecisionIntent] = useState(null);
  const [decisionBusy, setDecisionBusy] = useState(false);
  const [decisionError, setDecisionError] = useState("");
  const [bulkRejectOpen, setBulkRejectOpen] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkError, setBulkError] = useState("");
  const [duplicateBusy, setDuplicateBusy] = useState(false);
  const requestIdRef = useRef(0);
  const abortRef = useRef(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(searchInput.trim()), 320);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    setOffset(0);
  }, [status, search, filters]);

  useEffect(() => {
    let cancelled = false;
    api.sources().then((items) => { if (!cancelled) setSources(Array.isArray(items) ? items : items?.items ?? []); }).catch(() => {});
    return () => { cancelled = true; };
  }, []);

  const load = useCallback(async ({ preserveSelection = true } = {}) => {
    const requestId = ++requestIdRef.current;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setError("");
    try {
      const data = await api.articles(filtersToQuery({ ...filters, search }, status, offset), { signal: controller.signal });
      if (requestId !== requestIdRef.current) return;
      const items = Array.isArray(data) ? data : data?.items ?? [];
      setRows(items);
      setTotal(Number(data?.total ?? items.length));
      setSelectedIds((current) => new Set([...current].filter((id) => items.some((item) => item.id === id))));
      setSelected((current) => (preserveSelection && items.some((item) => item.id === current?.id) ? current : null));
    } catch (err) {
      if (err?.name === "AbortError" || requestId !== requestIdRef.current) return;
      setError(String(err.message ?? err));
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, [status, search, filters, offset]);

  useEffect(() => {
    load({ preserveSelection: false });
    return () => abortRef.current?.abort();
  }, [load]);

  const columns = useMemo(
    () => [
      ...(status === "pending" ? [{
        headerName: "Elegir",
        colId: "bulk-select",
        width: 82,
        pinned: "left",
        sortable: false,
        resizable: false,
        cellRenderer: ({ data }) => (
          <label className="grid-select-control" onClick={(event) => event.stopPropagation()}>
            <input type="checkbox" checked={selectedIds.has(data.id)} onChange={() => toggleSelected(data.id)} aria-label={`Seleccionar ${data.title}`} />
            <span aria-hidden="true" />
          </label>
        ),
      }] : []),
      { headerName: "Estado", field: "status", width: 122, pinned: "left", cellRenderer: (params) => <StatusBadge value={params.value} /> },
      { headerName: "Certeza IA", field: "confidence", width: 122, cellRenderer: (params) => <Confidence value={params.value} /> },
      { headerName: "Afinidad temática", field: "learning_score", width: 164, cellRenderer: (params) => <AffinityScore value={params.value} /> },
      { headerName: "ID", field: "article_code", width: 116 },
      { headerName: "Fecha", field: "publication_date", width: 132, editable: true },
      { headerName: "Titulo", field: "title", minWidth: 330, flex: 1, editable: true },
      { headerName: "Medio", field: "media", width: 185, editable: true },
      { headerName: "Pais", field: "country_origin", width: 140, editable: true },
      { headerName: "Idioma", field: "language", width: 92, editable: true },
      { headerName: "Relevancia", field: "relevance", width: 125, editable: true },
      { headerName: "Impacto", field: "impact", width: 110 },
      { headerName: "Entidades", field: "detail_count", width: 112 },
      { headerName: "Palabras", field: "keywords", width: 260, editable: true },
    ],
    [status, selectedIds],
  );
  const defaultColDef = useMemo(() => ({ sortable: false, resizable: true }), []);

  function toggleSelected(id) {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function openArticle(summary) {
    setSelected(summary);
    setDetailLoading(true);
    setActionError("");
    try {
      const full = await api.article(summary.id);
      setSelected((current) => current?.id === summary.id ? full : current);
    } catch (err) {
      setActionError(String(err.message ?? err));
    } finally {
      setDetailLoading(false);
    }
  }

  function openDecision(decision) {
    if (!selected || decisionBusy) return;
    setDecisionError("");
    setDecisionIntent(decision);
  }

  async function confirmDecision(reason) {
    if (!selected || !decisionIntent || decisionBusy) return;
    setDecisionBusy(true);
    setDecisionError("");
    setActionError("");
    const decidedTitle = selected.title;
    try {
      await api.decide(selected.id, { decision: decisionIntent, reviewer: "Validador", reason });
      const label = decisionIntent === "accepted" ? "aceptada" : "rechazada";
      setDecisionIntent(null);
      setSelected(null);
      setNotice(`Noticia ${label}: ${decidedTitle}`);
      await load({ preserveSelection: false });
      await Promise.resolve(onChanged?.());
    } catch (err) {
      setDecisionError(String(err.message ?? err));
    } finally {
      setDecisionBusy(false);
    }
  }

  async function savePatch(patch) {
    if (!selected || saveState === "saving") return;
    setSaveState("saving");
    setActionError("");
    setNotice("");
    try {
      const updated = await api.patchArticle(selected.id, patch);
      setSelected(updated);
      setRows((items) => items.map((item) => (item.id === updated.id ? { ...item, ...updated } : item)));
      setSaveState("saved");
      setNotice("Cambios de la noticia guardados.");
      return updated;
    } catch (err) {
      setSaveState("error");
      setActionError(String(err.message ?? err));
      throw err;
    }
  }

  async function saveDetails(details) {
    if (!selected || detailSaveState === "saving") return;
    setDetailSaveState("saving");
    setActionError("");
    setNotice("");
    try {
      const patches = details.map((detail) => {
        const quantity = detail.quantity === "" || detail.quantity === null ? null : Number(detail.quantity);
        if (quantity !== null && (!Number.isFinite(quantity) || quantity < 0)) {
          throw new Error("La cantidad debe ser un numero valido mayor o igual a cero.");
        }
        return {
          id: detail.id,
          payload: {
            entity_type: detail.entity_type,
            entity_name: detail.entity_name,
            quantity,
            unit: detail.unit,
            actor: detail.actor,
            location: detail.location,
          },
        };
      });
      await Promise.all(patches.map(({ id, payload }) => api.patchEntityDetail(id, payload)));
      const refreshed = await api.article(selected.id);
      setSelected(refreshed);
      setRows((items) => items.map((item) => (item.id === refreshed.id ? { ...item, ...refreshed } : item)));
      setDetailSaveState("saved");
      setNotice("Entidades guardadas.");
    } catch (err) {
      setDetailSaveState("error");
      setActionError(String(err.message ?? err));
      throw err;
    }
  }

  async function handleCellValueChanged(event) {
    if (!event.colDef.field || event.newValue === event.oldValue) return;
    setActionError("");
    setNotice("");
    try {
      const updated = await api.patchArticle(event.data.id, { [event.colDef.field]: event.newValue });
      setRows((items) => items.map((item) => (item.id === updated.id ? { ...item, ...updated } : item)));
      setSelected((current) => (current?.id === updated.id ? updated : current));
      setNotice("Celda guardada.");
    } catch (err) {
      event.data[event.colDef.field] = event.oldValue;
      event.api.refreshCells({ rowNodes: [event.node], columns: [event.colDef.field], force: true });
      setActionError(String(err.message ?? err));
    }
  }

  const selectedRows = rows.filter((row) => selectedIds.has(row.id));
  const selectedGroupId = duplicateGroupIdForSelection(selectedRows);
  const duplicateSelectionReady = selectedGroupId !== null;

  async function rejectSelected(reason) {
    if (!selectedRows.length || bulkBusy) return;
    setBulkBusy(true);
    setBulkError("");
    try {
      const ids = selectedRows.map((row) => row.id);
      await api.bulkDecision({
        article_ids: ids,
        decision: "rejected",
        reviewer: "Validador",
        reason,
        reason_code: "other",
      });
      setNotice(`${ids.length} noticias fueron rechazadas con el motivo indicado.`);
      setSelectedIds(new Set());
      setBulkRejectOpen(false);
      await load({ preserveSelection: false });
      await Promise.resolve(onChanged?.());
    } catch (err) {
      setBulkError(String(err.message ?? err));
    } finally {
      setBulkBusy(false);
    }
  }

  async function confirmSelectedDuplicates() {
    if (!duplicateSelectionReady || duplicateBusy) return;
    setDuplicateBusy(true);
    setActionError("");
    try {
      await api.confirmStoryGroup(selectedGroupId, { reviewer: "Validador" });
      setNotice("Grupo confirmado. Las copias quedaron descartadas como duplicadas.");
      setSelectedIds(new Set());
      await load({ preserveSelection: false });
      await Promise.resolve(onChanged?.());
    } catch (err) {
      setActionError(String(err.message ?? err));
    } finally {
      setDuplicateBusy(false);
    }
  }

  async function confirmDrawerDuplicates() {
    const groupId = selected?.story_group?.id ?? selected?.story_group_id;
    if (!groupId || duplicateBusy) return;
    setDuplicateBusy(true);
    setActionError("");
    try {
      await api.confirmStoryGroup(groupId, { reviewer: "Validador" });
      const refreshed = await api.article(selected.id);
      setSelected(refreshed);
      setNotice("Grupo duplicado confirmado correctamente.");
      await load();
      await Promise.resolve(onChanged?.());
    } catch (err) {
      setActionError(String(err.message ?? err));
    } finally {
      setDuplicateBusy(false);
    }
  }

  const statusLabel = status === "pending" ? "pendientes" : status === "accepted" ? "aceptadas" : "rechazadas";
  const pageStart = total ? offset + 1 : 0;
  const pageEnd = Math.min(total, offset + rows.length);
  const canGoBack = offset > 0;
  const canGoForward = offset + filters.limit < total;

  return (
    <section className={selected ? "split-view has-selection" : "split-view"} aria-busy={loading}>
      <div className="grid-zone">
        <div className="grid-toolbar">
          <label className="search">
            <Search size={16} />
            <span className="sr-only">Buscar noticias</span>
            <input value={searchInput} onChange={(event) => setSearchInput(event.target.value)} placeholder="Buscar título, palabra o medio" />
          </label>
          <label className="review-sort">
            <span className="sr-only">Ordenar por</span>
            <select value={filters.sort} onChange={(event) => setFilters((current) => ({ ...current, sort: event.target.value }))} aria-label="Ordenar por">
              <option value="priority">Prioridad temática</option>
              <option value="publication_date">Fecha de publicación</option>
              <option value="confidence">Confianza IA</option>
              <option value="affinity">Afinidad temática</option>
              <option value="created_at">Fecha de ingreso</option>
              <option value="title">Título</option>
            </select>
            <select value={filters.order} onChange={(event) => setFilters((current) => ({ ...current, order: event.target.value }))} aria-label="Dirección del orden">
              <option value="desc">Mayor primero</option>
              <option value="asc">Menor primero</option>
            </select>
          </label>
          <div className="grid-toolbar-actions">
            <span>{loading ? "Actualizando…" : `${formatNumber(total)} ${statusLabel}`}</span>
            <button onClick={() => load()} disabled={loading}>
              <RefreshCw size={16} className={loading ? "spin" : ""} />
              Refrescar
            </button>
          </div>
        </div>

        <ReviewFilters
          filters={{ ...filters, search }}
          onChange={(next) => { setFilters(next); if ((next.search ?? "") !== search) setSearchInput(next.search ?? ""); }}
          sources={sources}
        />

        {status === "pending" && <BulkReviewBar
          selectedCount={selectedIds.size}
          duplicateReady={duplicateSelectionReady}
          busy={bulkBusy || duplicateBusy}
          onClear={() => setSelectedIds(new Set())}
          onReject={() => { setBulkError(""); setBulkRejectOpen(true); }}
          onConfirmDuplicates={confirmSelectedDuplicates}
        />}

        {(actionError || notice) && (
          <div className={actionError ? "article-action-message error" : "article-action-message success"} role={actionError ? "alert" : "status"} aria-live="polite">
            {actionError ? <CircleAlert size={17} /> : <Check size={17} />}
            <span>{actionError || notice}</span>
            <button onClick={() => { setActionError(""); setNotice(""); }} aria-label="Cerrar mensaje"><X size={15} /></button>
          </div>
        )}

        <div className="article-list-zone">
          {loading && !rows.length ? (
            <PanelState icon={Clock3} title="Cargando noticias" text="Consultando la bandeja y ordenando la prioridad de revision." busy />
          ) : error && !rows.length ? (
            <PanelState icon={CircleAlert} title="No se pudo cargar la bandeja" text={error} action="Reintentar" onAction={() => load()} tone="error" />
          ) : !rows.length ? (
            <PanelState
              icon={ClipboardCheck}
              title={search ? "No hay coincidencias" : `No hay noticias ${statusLabel}`}
              text={search ? "Proba otra busqueda o limpia el filtro." : status === "pending" ? "La cola esta al dia. Podes iniciar una nueva actualizacion." : "Todavia no hay noticias en esta vista."}
              action={search ? "Limpiar busqueda" : undefined}
              onAction={search ? () => setSearchInput("") : undefined}
            />
          ) : (
            <>
              {showDesktopGrid && <div className="ag-theme-quartz arana-grid review-grid-desktop">
                <Suspense fallback={<div className="grid-lazy-state" role="status">Cargando grilla…</div>}>
                  <LazyAgGrid
                    rowData={rows}
                    columnDefs={columns}
                    defaultColDef={defaultColDef}
                    rowSelection={{ mode: "singleRow" }}
                    theme="legacy"
                    animateRows
                    onRowClicked={(event) => openArticle(event.data)}
                    onCellValueChanged={handleCellValueChanged}
                    getRowId={(params) => String(params.data.id)}
                  />
                </Suspense>
              </div>}
              <ReviewCards rows={rows} selectedIds={selectedIds} onToggle={toggleSelected} onOpen={openArticle} selectable={status === "pending"} />
            </>
          )}
          {error && rows.length > 0 && (
            <div className="article-inline-warning" role="alert"><CircleAlert size={16} /> {error} <button onClick={() => load()}>Reintentar</button></div>
          )}
        </div>
        {!!total && (
          <nav className="review-pagination" aria-label="Paginación de noticias">
            <span>Mostrando {pageStart}–{pageEnd} de {formatNumber(total)}</span>
            <label>Por página
              <select value={filters.limit} onChange={(event) => setFilters((current) => ({ ...current, limit: Number(event.target.value) }))}>
                {[10, 25, 50, 100].map((limit) => <option key={limit} value={limit}>{limit}</option>)}
              </select>
            </label>
            <div>
              <button type="button" onClick={() => setOffset((value) => Math.max(0, value - filters.limit))} disabled={!canGoBack || loading} aria-label="Página anterior"><ChevronLeft size={17} /></button>
              <strong>Página {Math.floor(offset / filters.limit) + 1} de {Math.max(1, Math.ceil(total / filters.limit))}</strong>
              <button type="button" onClick={() => setOffset((value) => value + filters.limit)} disabled={!canGoForward || loading} aria-label="Página siguiente"><ChevronRight size={17} /></button>
            </div>
          </nav>
        )}
      </div>
      <ArticleDrawer
        article={selected}
        status={status}
        error={actionError}
        detailLoading={detailLoading}
        onDecision={openDecision}
        onConfirmDuplicates={confirmDrawerDuplicates}
        onSave={savePatch}
        onSaveDetails={saveDetails}
        onClose={() => setSelected(null)}
        saveState={saveState}
        setSaveState={setSaveState}
        detailSaveState={detailSaveState}
        setDetailSaveState={setDetailSaveState}
        decisionBusy={decisionBusy}
        duplicateBusy={duplicateBusy}
      />
      {decisionIntent && selected && (
        <DecisionModal
          article={selected}
          decision={decisionIntent}
          busy={decisionBusy}
          error={decisionError}
          onClose={() => { if (!decisionBusy) { setDecisionIntent(null); setDecisionError(""); } }}
          onConfirm={confirmDecision}
        />
      )}
      {bulkRejectOpen && <BulkRejectModal count={selectedIds.size} busy={bulkBusy} error={bulkError} onClose={() => { if (!bulkBusy) setBulkRejectOpen(false); }} onConfirm={rejectSelected} />}
    </section>
  );
}

function PanelState({ icon: Icon, title, text, action, onAction, tone = "neutral", busy = false }) {
  return (
    <div className={`panel-state ${tone}`} role={tone === "error" ? "alert" : "status"}>
      <span><Icon size={24} className={busy ? "spin" : ""} /></span>
      <strong>{title}</strong>
      <p>{text}</p>
      {action && <button onClick={onAction}>{action}</button>}
    </div>
  );
}

function ArticleDrawer({ article, status, error, detailLoading, onDecision, onConfirmDuplicates, onSave, onSaveDetails, onClose, saveState, setSaveState, detailSaveState, setDetailSaveState, decisionBusy, duplicateBusy }) {
  const [draft, setDraft] = useState({});
  const [detailDrafts, setDetailDrafts] = useState([]);
  const [showArticleText, setShowArticleText] = useState(true);

  useEffect(() => {
    setDraft(article ?? {});
    setDetailDrafts(article?.entity_details ?? []);
    setShowArticleText(true);
    setSaveState?.("idle");
    setDetailSaveState?.("idle");
  }, [article]);

  if (!article) {
    return (
      <aside className="drawer empty" aria-label="Detalle de noticia">
        <CircleAlert size={22} />
        <span>Selecciona una noticia para revisar su contenido y sus datos.</span>
      </aside>
    );
  }

  const editable = ["title", "description", "publication_date", "country_origin", "language", "relevance", "frequency", "impact", "keywords"];
  const longEditable = new Set(["title", "description", "keywords"]);
  const bodyText = String(article.body_text ?? "").trim();
  const descriptionText = String(article.description ?? "").trim();
  const readText =
    [descriptionText, bodyText && bodyText !== descriptionText ? bodyText : ""].filter(Boolean).join("\n\n") ||
    "Sin texto fuente disponible.";
  const sourceUrl = article.canonical_url || article.url;
  const articleTextId = `article-text-${article.id}`;
  const detailFields = ["entity_type", "entity_name", "quantity", "unit", "actor", "location"];
  const articleDirty = editable.some((field) => String(draft[field] ?? "") !== String(article[field] ?? ""));
  const detailsDirty = detailDrafts.some((detail, index) => {
    const original = article.entity_details?.[index] ?? {};
    return detailFields.some((field) => String(detail[field] ?? "") !== String(original[field] ?? ""));
  });
  const hasUnsavedChanges = articleDirty || detailsDirty;

  function changeDraft(field, value) {
    setDraft((current) => ({ ...current, [field]: value }));
    setSaveState?.("idle");
  }

  return (
    <aside className="drawer is-open" aria-label={`Detalle de ${article.title}`}>
      <div className="drawer-top">
        <div className="drawer-head">
          <div className="drawer-signals">
            <StatusBadge value={article.status} />
            <span className="signal-with-label"><small>Certeza IA</small><Confidence value={article.confidence} compactLabel /></span>
            <span className="signal-with-label"><small>Afinidad</small><AffinityScore value={article.learning_score} compact /></span>
          </div>
          <button className="drawer-close" onClick={onClose} aria-label="Volver a la lista"><ChevronLeft size={19} /> <span>Volver</span></button>
        </div>
        <h2>{article.title}</h2>
        <div className="drawer-meta">
          {article.media && sourceUrl && (
            <a className="drawer-source" href={sourceUrl} target="_blank" rel="noreferrer">
              {article.media}
            </a>
          )}
          {article.publication_date && <span>{article.publication_date}</span>}
          {article.country_origin && <span>{article.country_origin}</span>}
          {article.language && <span>{article.language}</span>}
        </div>
      </div>

      <div className="drawer-body">
        {detailLoading && <div className="drawer-detail-loading" role="status"><RefreshCw size={16} className="spin" /> Cargando texto completo y detalles…</div>}
        {error && (
          <div className="article-action-message error drawer-action-error" role="alert">
            <CircleAlert size={17} />
            <span>{error}</span>
          </div>
        )}
        {(article.learning_score !== null && article.learning_score !== undefined) && (
          <section className="learning-card">
            <div>
              <strong>Afinidad temática</strong>
              <AffinityScore value={article.learning_score} compact />
            </div>
            <p>Prioridad por similitud con la base histórica; con evidencia suficiente incorpora preferencia humana validada. No es una probabilidad. {affinityReason(article.learning_reason)}</p>
          </section>
        )}

        <DuplicateGroupCard
          group={article.story_group}
          onConfirm={onConfirmDuplicates}
          busy={duplicateBusy}
          disabledReason={hasUnsavedChanges ? "Guardá los cambios antes de confirmar el grupo duplicado." : ""}
        />

        <section className="article-read-card">
          <div className="article-read-head">
            <div>
              <strong>Texto de la noticia</strong>
              {article.article_code && <span>{article.article_code}</span>}
            </div>
            <button
              className="article-read-toggle"
              type="button"
              aria-controls={articleTextId}
              aria-expanded={showArticleText}
              onClick={() => setShowArticleText((value) => !value)}
            >
              {showArticleText ? <EyeOff size={16} /> : <Eye size={16} />}
              {showArticleText ? "Ocultar" : "Ver"}
            </button>
          </div>
          {showArticleText ? (
            <p id={articleTextId}>{readText}</p>
          ) : (
            <div className="article-read-placeholder" id={articleTextId}>
              Texto oculto temporalmente.
            </div>
          )}
        </section>

        <ImpactMap article={article} />

        <section className="drawer-section">
          <div className="drawer-section-title">Datos editables</div>
          <div className="drawer-section-body detail-stack">
            {editable.map((field) => {
              const isLong = longEditable.has(field);
              return (
                <label className={`field compact ${isLong ? "wide" : ""}`} key={field}>
                  <span>{labelFor(field)}</span>
                  {isLong ? (
                    <textarea value={draft[field] ?? ""} onChange={(event) => changeDraft(field, event.target.value)} />
                  ) : (
                    <input type={field === "publication_date" ? "date" : "text"} value={draft[field] ?? ""} onChange={(event) => changeDraft(field, event.target.value)} />
                  )}
                </label>
              );
            })}
            <button
              className="drawer-save"
              onClick={() => onSave(Object.fromEntries(editable.map((field) => [field, draft[field] ?? null])))?.catch?.(() => undefined)}
              disabled={!articleDirty || saveState === "saving"}
            >
              {saveState === "saving" ? <RefreshCw size={16} className="spin" /> : <Check size={16} />}
              {saveState === "saving" ? "Guardando" : saveState === "saved" && !articleDirty ? "Guardado" : "Guardar datos"}
            </button>
          </div>
        </section>

        <section className="drawer-section">
          <div className="drawer-section-title">Entidades detectadas</div>
          <div className="drawer-section-body">
            {detailDrafts.map((detail, index) => (
              <div key={detail.id} className="entity-editor">
                {detailFields.map((field) => (
                  <label className="field compact" key={field}>
                    <span>{detailLabel(field)}</span>
                    <input
                      type={field === "quantity" ? "number" : "text"}
                      min={field === "quantity" ? "0" : undefined}
                      step={field === "quantity" ? "any" : undefined}
                      value={detail[field] ?? ""}
                      onChange={(event) => {
                        setDetailDrafts((items) => items.map((item, itemIndex) => (itemIndex === index ? { ...item, [field]: event.target.value } : item)));
                        setDetailSaveState?.("idle");
                      }}
                    />
                  </label>
                ))}
              </div>
            ))}
            {!!detailDrafts.length && (
              <button
                className="drawer-save"
                onClick={() => onSaveDetails(detailDrafts)?.catch?.(() => undefined)}
                disabled={!detailsDirty || detailSaveState === "saving"}
              >
                {detailSaveState === "saving" ? <RefreshCw size={16} className="spin" /> : <Check size={16} />}
                {detailSaveState === "saving" ? "Guardando" : detailSaveState === "saved" && !detailsDirty ? "Guardadas" : "Guardar entidades"}
              </button>
            )}
          </div>
        </section>

        <section className="details">
          <strong>Motivo de seleccion</strong>
          <p>{modelAgnosticText(article.extraction_reason) || "Sin razon registrada."}</p>
        </section>
      </div>

      {status === "pending" && (
        <div className="decision-bar">
          {hasUnsavedChanges && <span>Guarda los cambios antes de decidir.</span>}
          <button className="approve" onClick={() => onDecision("accepted")} disabled={decisionBusy || hasUnsavedChanges}>
            <Check size={20} /> Aceptar
          </button>
          <button className="reject" onClick={() => onDecision("rejected")} disabled={decisionBusy || hasUnsavedChanges}>
            <X size={20} /> Rechazar
          </button>
        </div>
      )}
    </aside>
  );
}

function DecisionModal({ article, decision, busy, error, onClose, onConfirm }) {
  const [reason, setReason] = useState("");
  const modalRef = useRef(null);
  const reasonRef = useRef(null);
  const confirmRef = useRef(null);
  const busyRef = useRef(busy);
  const rejected = decision === "rejected";

  useEffect(() => {
    busyRef.current = busy;
  }, [busy]);

  useEffect(() => {
    setReason("");
    const previousFocus = document.activeElement;
    window.requestAnimationFrame(() => (rejected ? reasonRef.current : confirmRef.current)?.focus());
    function handleKeyDown(event) {
      if (event.key === "Escape" && !busyRef.current) {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !modalRef.current) return;
      const focusable = [...modalRef.current.querySelectorAll('button:not(:disabled), textarea:not(:disabled), input:not(:disabled)')];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      previousFocus?.focus?.();
    };
  }, [article.id, decision]);

  function submit(event) {
    event.preventDefault();
    const cleanReason = reason.trim();
    if (rejected && !cleanReason) return;
    onConfirm(cleanReason);
  }

  return (
    <div className="decision-modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
      <section
        className={rejected ? "decision-modal reject" : "decision-modal approve"}
        role="dialog"
        aria-modal="true"
        aria-labelledby="decision-title"
        aria-describedby="decision-description"
        aria-busy={busy}
        ref={modalRef}
      >
        <header>
          <div className="decision-modal-icon">{rejected ? <X size={24} /> : <Check size={24} />}</div>
          <div>
            <span>{rejected ? "Confirmar descarte" : "Confirmar aceptacion"}</span>
            <h2 id="decision-title">{rejected ? "Rechazar esta noticia" : "Aceptar esta noticia"}</h2>
          </div>
          <button type="button" onClick={onClose} disabled={busy} aria-label="Cancelar y cerrar"><X size={18} /></button>
        </header>
        <form onSubmit={submit}>
          <div className="decision-article-summary">
            <strong>{article.title}</strong>
            <span>{[article.media, article.publication_date, article.country_origin].filter(Boolean).join(" · ")}</span>
          </div>
          <p id="decision-description">
            {rejected
              ? "El motivo es obligatorio: ayuda a mejorar las búsquedas y la prioridad temática."
              : "La noticia pasara a Aceptadas y se incluira en la proxima exportacion."}
          </p>
          <label>
            <span>{rejected ? "Motivo del rechazo" : "Nota de validacion (opcional)"}</span>
            <textarea
              ref={reasonRef}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder={rejected ? "Ej.: el contenido no corresponde al tema configurado" : "Ej.: datos y entidades verificados con la fuente"}
              required={rejected}
              disabled={busy}
            />
          </label>
          <div className="decision-safety-note"><Info size={16} /> Cancelar o cerrar no toma ninguna decision.</div>
          {error && <div className="decision-modal-error" role="alert"><CircleAlert size={17} /> {error}</div>}
          <footer>
            <button type="button" onClick={onClose} disabled={busy}>Cancelar</button>
            <button ref={confirmRef} className={rejected ? "confirm-reject" : "confirm-approve"} type="submit" disabled={busy || (rejected && !reason.trim())}>
              {busy ? <RefreshCw size={17} className="spin" /> : rejected ? <X size={17} /> : <Check size={17} />}
              {busy ? "Guardando decision" : rejected ? "Confirmar rechazo" : "Confirmar aceptacion"}
            </button>
          </footer>
        </form>
      </section>
    </div>
  );
}

function detailLabel(field) {
  return {
    entity_type: "Tipo",
    entity_name: "Entidad",
    quantity: "Cantidad",
    unit: "Unidad",
    actor: "Actor u organización",
    location: "Ubicacion",
  }[field];
}

function labelFor(field) {
  return {
    title: "Titulo",
    description: "Descripcion",
    publication_date: "Fecha",
    country_origin: "Pais origen",
    language: "Idioma",
    relevance: "Relevancia",
    frequency: "Frecuencia",
        impact: "Impacto",
    keywords: "Palabras clave",
  }[field];
}

function ImpactMap({ article }) {
  const geo = article?.impact_geo;
  if (!geo?.lat || !geo?.lon) return null;
  const lat = Number(geo.lat);
  const lon = Number(geo.lon);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  const zoom = Number(geo.zoom) || 4;
  const delta = zoom >= 8 ? 0.35 : zoom >= 6 ? 1.5 : 7;
  const bbox = [lon - delta, lat - delta, lon + delta, lat + delta].join(",");
  const src = `https://www.openstreetmap.org/export/embed.html?bbox=${encodeURIComponent(bbox)}&layer=mapnik&marker=${encodeURIComponent(`${lat},${lon}`)}`;
  return (
    <section className="impact-map">
      <div>
        <MapPinned size={16} />
        <strong>Impacto territorial</strong>
        <span>{geo.label || article.country_origin || "Ubicacion detectada"}</span>
      </div>
      <iframe title={`Mapa de ${geo.label || article.title}`} src={src} loading="lazy" />
    </section>
  );
}

function RulesPanel() {
  const [rules, setRules] = useState(null);
  const [learning, setLearning] = useState(null);
  const [loading, setLoading] = useState(true);
  const [training, setTraining] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [rulesData, learningData] = await Promise.all([api.rules(), api.learning()]);
      setRules(rulesData);
      setLearning(learningData);
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function trainModel() {
    setTraining(true);
    setError("");
    try {
      const result = await api.trainLearning();
      setLearning((current) => ({ ...(current ?? {}), model: result.model }));
      await load();
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setTraining(false);
    }
  }

  if (loading && !rules) return <section className="panel">Cargando reglas...</section>;
  if (error && !rules) {
    return (
      <section className="panel rules-error">
        <CircleAlert size={22} />
        <div>
          <strong>No se pudieron cargar las reglas</strong>
          <p>{error}</p>
        </div>
        <button onClick={load}>
          <RefreshCw size={16} />
          Reintentar
        </button>
      </section>
    );
  }
  if (!rules) return null;
  return (
    <section className="panel rules-layout">
      {error && <div className="rules-error inline" role="alert"><CircleAlert size={18} /><div><strong>No se pudo actualizar el modelo</strong><p>{error}</p></div><button onClick={load}>Reintentar</button></div>}
      <div>
        <h2>Entidades reconocidas</h2>
        <div className="rule-columns">
          {Object.entries(rules.entity_aliases ?? {}).map(([category, items]) => (
            <section key={category} className="rule-section">
              <strong>{category}</strong>
              <p>{items.slice(0, 18).map((item) => item.alias).join(", ")}</p>
            </section>
          ))}
        </div>
      </div>
      <div>
        <h2>Modelo y afinidad temática</h2>
        <LearningModelStatus model={learning?.model} training={training} onTrain={trainModel} />
        <FeedbackTable rows={[...(rules.feedback?.media ?? []), ...(rules.feedback?.keyword ?? [])]} />
      </div>
    </section>
  );
}

function LearningModelStatus({ model, training, onTrain }) {
  const summary = normalizeLearningSummary(model);
  const ready = summary.ready;
  const validationMetric = summary.validation?.balanced_accuracy ?? summary.validation?.accuracy ?? summary.validation?.score;
  return (
    <section className={`learning-model-status ${ready ? "ready" : "warmup"}`}>
      <div>
        <strong>{ready ? "Modelo local entrenado" : "Modelo local en calentamiento"}</strong>
        <p>{summary.message || "Aprende de noticias aceptadas y rechazadas para ordenar la revision."}</p>
        <small>La afinidad parte de la base histórica y puede incorporar preferencia humana validada; no es una probabilidad de acierto.</small>
      </div>
      <dl>
        <div>
          <dt>Historicos</dt>
          <dd>{summary.historicExamples}</dd>
        </div>
        <div>
          <dt>Aceptadas</dt>
          <dd>{summary.accepted}</dd>
        </div>
        <div>
          <dt>Rechazadas</dt>
          <dd>{summary.rejected}</dd>
        </div>
        <div>
          <dt>Confiabilidad</dt>
          <dd>{summary.reliability}</dd>
        </div>
        <div>
          <dt>Probabilidad</dt>
          <dd>{summary.probabilityReady ? "Calibrada" : "No disponible"}</dd>
        </div>
        <div>
          <dt>Validacion</dt>
          <dd>{validationMetric !== undefined && validationMetric !== null ? `${Math.round(Number(validationMetric) * (Number(validationMetric) <= 1 ? 100 : 1))}%` : summary.validationReady ? "Lista" : "Pendiente"}</dd>
        </div>
      </dl>
      <div className="learning-model-actions">
        <button onClick={onTrain} disabled={training}>
          <RefreshCw size={16} />
          {training ? "Entrenando" : "Entrenar ahora"}
        </button>
        <a href={api.learningModelUrl} download>
          <Download size={16} />
          Descargar JSON
        </a>
      </div>
    </section>
  );
}

function FeedbackTable({ rows }) {
  if (!rows.length) return <p className="muted">Todavia no hay checks/cruces suficientes.</p>;
  return (
    <div className="simple-table-wrap" tabIndex="0" aria-label="Tabla de senales historicas">
      <table className="simple-table">
      <thead>
        <tr>
          <th>Tipo</th>
          <th>Clave</th>
          <th>Check</th>
          <th>Cruz</th>
          <th>Peso</th>
        </tr>
      </thead>
      <tbody>
        {rows.slice(0, 40).map((row) => (
          <tr key={`${row.kind}-${row.key}`}>
            <td>{row.kind}</td>
            <td>{row.key}</td>
            <td>{row.accepted_count}</td>
            <td>{row.rejected_count}</td>
            <td>{row.weight}</td>
          </tr>
        ))}
      </tbody>
      </table>
    </div>
  );
}

function SourcesPanel() {
  const [sources, setSources] = useState([]);
  const [form, setForm] = useState({ name: "", url: "", enabled: true, trust_score: 0.5 });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [busySource, setBusySource] = useState(null);
  const [metricsSource, setMetricsSource] = useState(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setSources(await api.sources());
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  async function saveSource(event) {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await api.createSource(form);
      setForm({ name: "", url: "", enabled: true, trust_score: 0.5 });
      await load();
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setSaving(false);
    }
  }

  async function toggle(source) {
    if (busySource !== null) return;
    setBusySource(source.id);
    setError("");
    try {
      await api.updateSource(source.id, { ...source, enabled: !source.enabled });
      await load();
    } catch (err) {
      setError(String(err.message ?? err));
    } finally {
      setBusySource(null);
    }
  }

  return (
    <section className="panel sources-panel">
      <div className="source-note">
        <Globe2 size={18} />
        <div>
          <strong>Actualizar no depende solo de esta lista</strong>
          <span>La busqueda amplia revisa noticias de la web; aca podes sumar alertas RSS o sitios que quieras vigilar siempre.</span>
        </div>
      </div>
      {error && <div className="article-action-message error" role="alert"><CircleAlert size={17} /><span>{error}</span><button onClick={load}>Reintentar</button></div>}
      <form className="source-form" onSubmit={saveSource}>
        <label><span className="sr-only">Nombre de alerta o sitio</span><input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="Nombre de alerta o sitio" required /></label>
        <label><span className="sr-only">URL de alerta o sitio</span><input type="url" value={form.url} onChange={(event) => setForm({ ...form, url: event.target.value })} placeholder="RSS de alerta o sitio de noticias" required /></label>
        <button className="primary" type="submit" disabled={saving}>
          {saving && <RefreshCw size={16} className="spin" />}{saving ? "Agregando" : "Agregar"}
        </button>
      </form>
      <div className="simple-table-wrap" tabIndex="0" aria-label="Alertas y sitios guardados" aria-busy={loading}>
        <table className="simple-table">
        <thead>
          <tr>
            <th>Activa</th>
            <th>Alerta o sitio</th>
            <th>URL</th>
            <th>Confianza</th>
            <th>Check</th>
            <th>Cruz</th>
            <th>Diagnóstico</th>
          </tr>
        </thead>
        <tbody>
          {sources.map((source) => (<Fragment key={source.id}>
            <tr>
              <td>
                <button className={source.enabled ? "toggle on" : "toggle"} onClick={() => toggle(source)} disabled={busySource === source.id} aria-pressed={source.enabled}>
                  {busySource === source.id ? "Guardando" : source.enabled ? "Activa" : "Inactiva"}
                </button>
              </td>
              <td>{source.name}</td>
              <td>
                <a href={source.url} target="_blank" rel="noreferrer">
                  {source.url}
                </a>
              </td>
              <td>{Number(source.trust_score).toFixed(2)}</td>
              <td>{source.accepted_count}</td>
              <td>{source.rejected_count}</td>
              <td><button type="button" className="source-metrics-button" onClick={() => setMetricsSource((current) => current === source.id ? null : source.id)} aria-expanded={metricsSource === source.id}>Métricas</button></td>
            </tr>
            {metricsSource === source.id && <tr className="source-metrics-row" key={`${source.id}-metrics`}><td colSpan="7"><SourceMetrics sourceId={source.id} /></td></tr>}
          </Fragment>))}
          {!loading && !sources.length && <tr><td colSpan="7">Todavia no hay alertas o sitios guardados.</td></tr>}
        </tbody>
        </table>
      </div>
    </section>
  );
}

function ExportsPanel({ stats, health }) {
  const statuses = stats?.statuses ?? {};
  const accepted = Number(statuses.accepted ?? 0);
  const rejected = Number(statuses.rejected ?? 0);
  const pending = Number(stats?.pending ?? statuses.pending ?? 0);
  const importedRows = Number(stats?.imported_rows ?? 0);
  const totalDecisions = accepted + rejected;
  const approvalRate = totalDecisions ? Math.round((accepted / totalDecisions) * 100) : 0;
  const exportRows = importedRows + accepted;
  const ready = pending === 0;
  const aiState = health?.ai_configured ? health?.ai_model || "IA configurada" : "Reglas locales";
  const readiness = [
    { label: "Base histórica importada", value: `${formatNumber(importedRows)} filas`, ok: importedRows > 0 },
    { label: "Artículos aprobados", value: `${formatNumber(accepted)} listos`, ok: accepted > 0 },
    { label: "Pendientes por revisar", value: `${formatNumber(pending)} en cola`, ok: ready },
    { label: "Motor de clasificacion", value: aiState, ok: Boolean(health) },
  ];
  const pipeline = [
    { icon: Database, label: "Base histórica", value: formatNumber(importedRows), detail: "filas importadas" },
    { icon: Check, label: "Aceptados", value: formatNumber(accepted), detail: "artículos validados" },
    { icon: FileSpreadsheet, label: "Excel final", value: formatNumber(exportRows), detail: "filas estimadas" },
  ];

  return (
    <section className="panel export-panel">
      <div className="export-hero">
        <div className="export-icon">
          <FileSpreadsheet size={34} />
        </div>
        <div>
          <span>Salida oficial</span>
          <h2>Excel genérico y portable</h2>
          <p>Combina el histórico importado con los artículos aceptados y deja fuera todo lo pendiente o rechazado.</p>
        </div>
        <a className="primary download export-cta" href={api.exportUrl}>
          <Download size={18} />
          {ready ? "Descargar Excel" : `Descargar sin ${formatNumber(pending)} pendientes`}
        </a>
      </div>

      <div className="export-summary-grid">
        <ExportMetric icon={Database} label="Filas históricas" value={formatNumber(importedRows)} detail="Base original importada" />
        <ExportMetric icon={Check} label="Aprobadas" value={formatNumber(accepted)} detail={`${approvalRate}% de decisiones positivas`} />
        <ExportMetric icon={ListFilter} label="Pendientes" value={formatNumber(pending)} detail={ready ? "Cola limpia" : "No entran al Excel"} />
        <ExportMetric icon={Bot} label="Clasificacion" value={aiState} detail={health?.ai_configured ? "IA activa" : "Fallback operativo"} />
      </div>

      <div className="export-workbench">
        <section className="export-process">
          <div className="export-section-head">
            <Workflow size={18} />
            <div>
              <strong>Armado del archivo</strong>
              <span>El export se genera en el momento de descargar.</span>
            </div>
          </div>
          <div className="export-pipeline">
            {pipeline.map((step, index) => {
              const Icon = step.icon;
              return (
                <div className="export-pipeline-step" key={step.label}>
                  <Icon size={20} />
                  <span>{step.label}</span>
                  <strong>{step.value}</strong>
                  <small>{step.detail}</small>
                  {index < pipeline.length - 1 && <b />}
                </div>
              );
            })}
          </div>
        </section>

        <section className="export-readiness">
          <div className="export-section-head">
            <ClipboardCheck size={18} />
            <div>
              <strong>Checklist de salida</strong>
              <span>{ready ? "La cola esta lista para exportar." : "Conviene revisar pendientes antes del cierre."}</span>
            </div>
          </div>
          <div className="export-check-list">
            {readiness.map((item) => (
              <div className={item.ok ? "export-check ok" : "export-check warn"} key={item.label}>
                {item.ok ? <Check size={17} /> : <CircleAlert size={17} />}
                <span>{item.label}</span>
                <strong>{item.value}</strong>
              </div>
            ))}
          </div>
        </section>
      </div>

      <div className="export-detail-grid">
        <div>
          <FileSpreadsheet size={20} />
          <strong>Formato abierto</strong>
          <span>Conserva IDs, fechas, categorías, palabras clave y entidades detectadas.</span>
        </div>
        <div>
          <ShieldCheck size={20} />
          <strong>Trazabilidad</strong>
          <span>Mantiene relacion entre articulo, decision humana y detalle clasificado.</span>
        </div>
        <div>
          <X size={20} />
          <strong>Exclusiones</strong>
          <span>Rechazadas y pendientes quedan fuera del archivo final.</span>
        </div>
      </div>
    </section>
  );
}

function ExportMetric({ icon: Icon, label, value, detail }) {
  return (
    <div className="export-metric">
      <Icon size={18} />
      <span>{label}</span>
      <strong>{value}</strong>
      <small>{detail}</small>
    </div>
  );
}
