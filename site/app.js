/**
 * Frontend interativo — Cicatrizes de Incêndio em São Carlos (SP)
 * Mapa Leaflet map-first + calendário + chips de ano + bottom sheet móvel.
 */

const SAO_CARLOS_CENTER = [-22.0174, -47.8908];
const DEFAULT_ZOOM = 12;

const nowDate = new Date();

const state = {
  catalogo: null,
  cicatrizes: [],
  pendentes: [],
  geoJsonCache: new Map(),
  scarLayers: new Map(),
  pendingMarkers: new Map(),
  boundaryLayer: null,
  selectedId: null,
  statusFilter: "todos",
  searchQuery: "",
  selectedYear: "todos",
  selectedMonth: null,
  selectedDate: null,
  calendarYear: nowDate.getFullYear(),
  calendarMonth: nowDate.getMonth(),
  calendarView: "monthly",
  activePanelTab: "calendar",
  mobileSheetOpen: false,
  scarOpacity: 0.78,
  demoMode: false,
};

const isMobileViewport = () => window.innerWidth <= 960;

// Elementos do DOM
const els = {
  sidebar: document.getElementById("sidebar"),
  sheetTitle: document.getElementById("sheet-title"),
  btnCloseSheet: document.getElementById("btn-close-sheet"),
  lastUpdated: document.getElementById("last-updated"),
  demoBadge: document.getElementById("demo-badge"),
  demoBanner: document.getElementById("demo-banner"),
  kpiTotalCicatrizes: document.getElementById("kpi-total-cicatrizes"),
  kpiAreaTotal: document.getElementById("kpi-area-total"),
  kpiAltaArea: document.getElementById("kpi-alta-area"),
  kpiPendentes: document.getElementById("kpi-pendentes"),
  kpiPendingPill: document.getElementById("kpi-pending-pill"),
  mobileKpiSummary: document.getElementById("mobile-kpi-summary"),
  mobilePendingDot: document.getElementById("mobile-pending-dot"),
  yearPills: document.getElementById("year-pills"),
  mobileYearPills: document.getElementById("mobile-year-pills"),
  panelModeButtons: Array.from(document.querySelectorAll(".panel-mode-btn")),
  panelCalendar: document.getElementById("panel-calendar"),
  panelList: document.getElementById("panel-list"),
  tabListCount: document.getElementById("tab-list-count"),
  mobileListCount: document.getElementById("mobile-list-count"),
  dockButtons: Array.from(document.querySelectorAll(".dock-btn")),
  searchInput: document.getElementById("search-input"),
  calPrev: document.getElementById("cal-prev"),
  calNext: document.getElementById("cal-next"),
  calMonthLabel: document.getElementById("cal-month-label"),
  calJumpSelect: document.getElementById("cal-jump-select"),
  calWeekdays: document.getElementById("cal-weekdays"),
  calViewButtons: Array.from(document.querySelectorAll(".cal-view-btn")),
  btnClearDate: document.getElementById("btn-clear-date"),
  calGrid: document.getElementById("cal-grid"),
  calAnnualGrid: document.getElementById("cal-annual-grid"),
  calSummary: document.getElementById("cal-summary"),
  calendarDayEvents: document.getElementById("calendar-day-events"),
  btnDownloadCsv: document.getElementById("btn-download-csv"),
  mapFilterBanner: document.getElementById("map-filter-banner"),
  mapFilterText: document.getElementById("map-filter-text"),
  btnMapShowAll: document.getElementById("btn-map-show-all"),
  btnLoadDemo: document.getElementById("btn-load-demo"),
  btnExitDemo: document.getElementById("btn-exit-demo"),
  tabButtons: Array.from(document.querySelectorAll(".tab-btn")),
  eventList: document.getElementById("event-list"),
  emptyState: document.getElementById("empty-state"),
  detailPanel: document.getElementById("detail-panel"),
  detailStatusBadge: document.getElementById("detail-status-badge"),
  detailTitle: document.getElementById("detail-title"),
  detailGrid: document.getElementById("detail-grid"),
  detailActions: document.getElementById("detail-actions"),
  btnCloseDetail: document.getElementById("btn-close-detail"),
  periodBadge: document.getElementById("period-badge"),
  periodText: document.getElementById("period-text"),
  helpPeriod: document.getElementById("help-period"),
  btnHelp: document.getElementById("btn-help"),
  helpOverlay: document.getElementById("help-overlay"),
  btnHelpClose: document.getElementById("btn-help-close"),
  btnHelpOk: document.getElementById("btn-help-ok"),
};

// Inicialização do mapa Leaflet
const map = L.map("map", {
  center: SAO_CARLOS_CENTER,
  zoom: DEFAULT_ZOOM,
  zoomControl: true,
});

const esriSatellite = L.tileLayer(
  "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
  {
    attribution: "Tiles &copy; Esri &mdash; Esri, Maxar, Earthstar Geographics",
    maxZoom: 19,
  }
);

const osmStandard = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: "&copy; OpenStreetMap contributors",
  maxZoom: 19,
});

const cartoDark = L.tileLayer(
  "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png",
  {
    attribution: "&copy; OpenStreetMap &copy; CARTO",
    maxZoom: 19,
  }
);

esriSatellite.addTo(map);

const boundaryLayerGroup = L.layerGroup().addTo(map);
const scarsLayerGroup = L.layerGroup().addTo(map);
const pendingLayerGroup = L.layerGroup().addTo(map);

L.control
  .layers(
    {
      "Satélite (Esri World Imagery)": esriSatellite,
      OpenStreetMap: osmStandard,
      "Escuro (CartoDB)": cartoDark,
    },
    {
      "Perímetro Municipal (IBGE)": boundaryLayerGroup,
      "Cicatrizes de Queimada (dNBR)": scarsLayerGroup,
      "Focos Aguardando Satélite": pendingLayerGroup,
    },
    { position: "topright", collapsed: true }
  )
  .addTo(map);

// Controle de centralização rápida abaixo do zoom
const recenterControl = L.control({ position: "topleft" });
recenterControl.onAdd = () => {
  const container = L.DomUtil.create("div", "leaflet-bar leaflet-control");
  const link = L.DomUtil.create("a", "leaflet-recenter-btn", container);
  link.href = "#";
  link.title = "Centralizar mapa em São Carlos / cicatrizes visíveis";
  link.setAttribute("aria-label", "Centralizar mapa");
  link.innerHTML = `
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2v3M12 19v3M2 12h3M19 12h3" />
      <circle cx="12" cy="12" r="7.5" stroke-opacity="0.45" />
    </svg>
  `;
  L.DomEvent.disableClickPropagation(container);
  L.DomEvent.on(link, "click", (e) => {
    L.DomEvent.preventDefault(e);
    fitMapToVisibleLayers();
  });
  return container;
};
recenterControl.addTo(map);

// Legenda recolhível no canto inferior esquerdo
const legendControl = L.control({ position: "bottomleft" });
legendControl.onAdd = () => {
  const div = L.DomUtil.create("div", "map-legend");
  if (isMobileViewport()) {
    div.classList.add("collapsed");
  }
  L.DomEvent.disableClickPropagation(div);
  L.DomEvent.disableScrollPropagation(div);
  div.innerHTML = `
    <button type="button" class="legend-toggle-btn" aria-expanded="${!isMobileViewport()}">
      <span class="legend-toggle-left">
        <span class="legend-mini-dots" aria-hidden="true">
          <i style="background:#991b1b"></i>
          <i style="background:#ef4444"></i>
          <i style="background:#f97316"></i>
          <i style="background:#facc15"></i>
        </span>
        <span>Legenda (dNBR)</span>
      </span>
      <span class="legend-chevron">${isMobileViewport() ? "▲" : "▼"}</span>
    </button>
    <div class="legend-body">
      <div class="legend-row">
        <span class="legend-swatch-sev-4"></span>
        <span>Alta (&ge; 0,66)</span>
      </div>
      <div class="legend-row">
        <span class="legend-swatch-sev-3"></span>
        <span>Moderada-Alta (0,44–0,66)</span>
      </div>
      <div class="legend-row">
        <span class="legend-swatch-sev-2"></span>
        <span>Moderada-Baixa (0,27–0,44)</span>
      </div>
      <div class="legend-row">
        <span class="legend-swatch-sev-1"></span>
        <span>Baixa (0,20–0,27)</span>
      </div>
      <div class="legend-row" style="margin-top: 3px;">
        <span class="legend-swatch-pending"></span>
        <span>Foco pendente de satélite</span>
      </div>
      <div class="legend-row">
        <span class="legend-swatch-boundary"></span>
        <span>Perímetro de São Carlos (IBGE)</span>
      </div>
      <div class="legend-opacity">
        <label for="scar-opacity">Opacidade</label>
        <input type="range" id="scar-opacity" min="0.2" max="1" step="0.05" value="${state.scarOpacity}" />
      </div>
    </div>
  `;

  const toggleBtn = div.querySelector(".legend-toggle-btn");
  const chevron = div.querySelector(".legend-chevron");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      const collapsed = div.classList.toggle("collapsed");
      toggleBtn.setAttribute("aria-expanded", String(!collapsed));
      if (chevron) {
        chevron.textContent = collapsed ? "▲" : "▼";
      }
    });
  }

  const opacityInput = div.querySelector("#scar-opacity");
  if (opacityInput) {
    opacityInput.addEventListener("input", (e) => {
      state.scarOpacity = Number(e.target.value);
      for (const [id, layer] of state.scarLayers.entries()) {
        const scarObj = state.cicatrizes.find((c) => c.id_evento === id);
        if (!scarObj) continue;
        const isSel = state.selectedId === id;
        layer.eachLayer((sub) => {
          sub.setStyle(getFeatureStyle(sub.feature, scarObj, isSel));
        });
      }
    });
  }
  return div;
};
legendControl.addTo(map);

function getMapFitOptions(maxZoom = 15) {
  if (isMobileViewport()) {
    return {
      paddingTopLeft: [18, 130],
      paddingBottomRight: [18, 355],
      maxZoom,
    };
  }
  return {
    paddingTopLeft: [24, 56],
    paddingBottomRight: [370, 32],
    maxZoom,
  };
}

async function loadMunicipalityBoundary() {
  try {
    const resp = await fetch("data/perimetro_sao_carlos.geojson?v=20261205-1", {
      cache: "no-store",
    });
    if (!resp.ok) return;
    const geojson = await resp.json();

    const haloLayer = L.geoJSON(geojson, {
      interactive: false,
      style: {
        color: "#090d16",
        weight: 4,
        opacity: 0.55,
        fill: false,
      },
    });
    const contourLayer = L.geoJSON(geojson, {
      interactive: false,
      style: {
        color: "#38bdf8",
        weight: 2.2,
        opacity: 0.9,
        dashArray: "6 5",
        fill: false,
      },
    });

    boundaryLayerGroup.clearLayers();
    haloLayer.addTo(boundaryLayerGroup);
    contourLayer.addTo(boundaryLayerGroup);
    state.boundaryLayer = contourLayer;
    if (!state.selectedId && !state.selectedDate && state.selectedYear === "todos") {
      const b = contourLayer.getBounds();
      if (b && b.isValid()) {
        map.fitBounds(b.pad(0.06), { maxZoom: 12 });
      }
    }
  } catch (err) {
    console.warn("Não foi possível carregar o perímetro municipal:", err);
  }
}

function fitMapToVisibleLayers() {
  if (state.selectedYear === "todos" && !state.selectedDate && state.boundaryLayer) {
    const b = state.boundaryLayer.getBounds();
    if (b && b.isValid()) {
      map.fitBounds(b.pad(0.08), getMapFitOptions(13));
      return;
    }
  }

  const bounds = L.latLngBounds([]);
  scarsLayerGroup.eachLayer((layer) => {
    if (typeof layer.getBounds === "function") {
      const b = layer.getBounds();
      if (b && b.isValid()) bounds.extend(b);
    }
  });
  pendingLayerGroup.eachLayer((marker) => {
    if (typeof marker.getLatLng === "function") {
      bounds.extend(marker.getLatLng());
    }
  });
  if (bounds.isValid()) {
    map.fitBounds(bounds.pad(0.15), getMapFitOptions(14));
  } else {
    map.setView(SAO_CARLOS_CENTER, DEFAULT_ZOOM);
  }
}

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatDateBr(isoDate) {
  if (!isoDate) return "—";
  const parts = String(isoDate).split("-");
  if (parts.length !== 3) return isoDate;
  return `${parts[2]}/${parts[1]}/${parts[0]}`;
}

function formatDateTimeBr(isoTimestamp) {
  if (!isoTimestamp) return "—";
  const dt = new Date(isoTimestamp);
  if (Number.isNaN(dt.getTime())) return isoTimestamp;
  return dt.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatNumberBr(value, decimals = 2) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  return Number(value).toLocaleString("pt-BR", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

const SEVERITY_STYLES = {
  1: { label: "Baixa", color: "#ca8a04", fillColor: "#facc15" },
  2: { label: "Moderada-Baixa", color: "#ea580c", fillColor: "#f97316" },
  3: { label: "Moderada-Alta", color: "#dc2626", fillColor: "#ef4444" },
  4: { label: "Alta", color: "#7f1d1d", fillColor: "#991b1b" },
};

function getSeverityTier(dnbrMedio) {
  const val = Number(dnbrMedio || 0);
  if (val >= 0.66) return 4;
  if (val >= 0.44) return 3;
  if (val >= 0.27) return 2;
  return 1;
}

function scarColorBySeverity(dnbrMedio, classeSeveridade = null) {
  if (classeSeveridade && SEVERITY_STYLES[classeSeveridade]) {
    return SEVERITY_STYLES[classeSeveridade];
  }
  return SEVERITY_STYLES[getSeverityTier(dnbrMedio)];
}

function getFeatureStyle(feature, scar, isSelected = false) {
  const props = (feature && feature.properties) || {};
  const palette = scarColorBySeverity(scar.dnbr_medio, props.classe_severidade);
  return {
    color: palette.color,
    fillColor: palette.fillColor,
    weight: isSelected ? 0.9 : 0.35,
    opacity: isSelected ? 0.85 : 0.4,
    fillOpacity: isSelected
      ? Math.min(0.95, state.scarOpacity + 0.14)
      : state.scarOpacity,
  };
}

function setPanelTab(tab) {
  state.activePanelTab = tab === "list" ? "list" : "calendar";
  const isCalendar = state.activePanelTab === "calendar";

  els.panelCalendar.classList.toggle("hidden", !isCalendar);
  els.panelList.classList.toggle("hidden", isCalendar);

  els.panelModeButtons.forEach((btn) => {
    const active = btn.dataset.panel === state.activePanelTab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  if (els.sheetTitle) {
    els.sheetTitle.textContent = isCalendar
      ? "Calendário de Incêndios"
      : "Lista de Eventos";
  }

  if (state.mobileSheetOpen) {
    syncDockActiveTab(state.activePanelTab);
  }
}

function syncDockActiveTab(tab) {
  els.dockButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mobileTab === tab);
  });
}

function openMobileSheet(tab = "calendar") {
  state.mobileSheetOpen = true;
  setPanelTab(tab);
  els.sidebar.classList.add("sheet-open");
  syncDockActiveTab(tab);
  setTimeout(() => map.invalidateSize(), 280);
}

function closeMobileSheet() {
  state.mobileSheetOpen = false;
  els.sidebar.classList.remove("sheet-open");
  syncDockActiveTab("map");
  setTimeout(() => map.invalidateSize(), 280);
}

function createDemoCatalog() {
  const demoId = "DEMO-20240824-001";
  const demoGeoJson = {
    type: "FeatureCollection",
    name: demoId,
    features: [
      {
        type: "Feature",
        properties: {
          id_evento: demoId,
          data_foco: "2024-08-24",
          data_imagem_pos: "2024-08-29",
          area_ha: 42.85,
          dnbr_medio: 0.468,
          dnbr_max: 0.712,
          severidade: "Moderada-Alta",
          satelite_foco: "VIIRS (NOAA-20)",
          municipio: "São Carlos",
          uf: "SP",
          cod_ibge: 3548906,
        },
        geometry: {
          type: "Polygon",
          coordinates: [
            [
              [-47.902, -22.011],
              [-47.895, -22.008],
              [-47.889, -22.012],
              [-47.891, -22.018],
              [-47.898, -22.019],
              [-47.904, -22.015],
              [-47.902, -22.011],
            ],
          ],
        },
      },
    ],
  };

  state.geoJsonCache.set(demoId, demoGeoJson);

  return {
    atualizado_em: new Date().toISOString(),
    municipio: "São Carlos",
    uf: "SP",
    cod_ibge: 3548906,
    resumo: {
      total_cicatrizes: 1,
      area_total_ha: 42.85,
      focos_pendentes: 1,
    },
    cicatrizes: [
      {
        id_evento: demoId,
        data_foco: "2024-08-24",
        data_imagem_pos: "2024-08-29",
        lat: -22.0135,
        lon: -47.8965,
        area_ha: 42.85,
        dnbr_medio: 0.468,
        dnbr_max: 0.712,
        severidade: "Moderada-Alta",
        satelite_foco: "VIIRS (NOAA-20)",
        nuvens_pos_pct: 2.4,
        geojson_path: `data/cicatrizes/${demoId}.geojson`,
      },
    ],
    pendentes: [
      {
        id_evento: "DEMO-PENDENTE-002",
        data_foco: "2024-08-29",
        hora_foco_utc: "17:35",
        lat: -21.978,
        lon: -47.861,
        num_focos: 3,
        satelite_foco: "VIIRS (SNPP), MODIS (Aqua)",
        frp_max_mw: 38.4,
        confianca: "alta",
        status: "pendente",
        observacao: "Exemplo ilustrativo aguardando imagem Sentinel-2 com < 20% de nuvens.",
      },
    ],
  };
}

async function fetchCatalog() {
  try {
    const response = await fetch(`data/catalogo.json?t=${Date.now()}`, { cache: "no-store" });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const data = await response.json();
    state.demoMode = false;
    await applyCatalogData(data);
  } catch (err) {
    console.warn("Não foi possível carregar data/catalogo.json:", err);
    await applyCatalogData({
      atualizado_em: null,
      resumo: { total_cicatrizes: 0, area_total_ha: 0, focos_pendentes: 0 },
      cicatrizes: [],
      pendentes: [],
    });
  }
}

async function applyCatalogData(data) {
  state.catalogo = data;
  state.cicatrizes = Array.isArray(data.cicatrizes) ? data.cicatrizes : [];
  state.pendentes = Array.isArray(data.pendentes) ? data.pendentes : [];
  state.selectedId = null;
  state.selectedYear = "todos";
  state.selectedMonth = null;
  state.selectedDate = null;

  const mostRecent = getMostRecentEventDate();
  if (mostRecent) {
    const [y, m] = mostRecent.split("-").map(Number);
    state.calendarYear = y;
    state.calendarMonth = m - 1;
  } else {
    const today = new Date();
    state.calendarYear = today.getFullYear();
    state.calendarMonth = today.getMonth();
  }

  els.demoBadge.classList.toggle("hidden", !state.demoMode);
  els.demoBanner.classList.toggle("hidden", !state.demoMode);

  els.lastUpdated.textContent = `Atualizado em: ${formatDateTimeBr(data.atualizado_em)}`;

  updateKpis();
  updatePeriodLabels();

  if (!state.demoMode) {
    await preloadScarGeoJsons(state.cicatrizes);
  }

  renderYearPills();
  renderMapLayers();
  renderCalendar();
  renderList();
  hideDetails();
  maybeShowHelpOnFirstVisit();
}

// Período de análise exibido no cabeçalho e no guia "Como usar"
function updatePeriodLabels() {
  const dates = [...state.cicatrizes, ...state.pendentes]
    .map((e) => String(e.data_foco || "").slice(0, 7))
    .filter((d) => /^\d{4}-\d{2}$/.test(d))
    .sort();

  if (!dates.length) {
    if (els.periodBadge) els.periodBadge.textContent = "Sem dados";
    if (els.periodText) els.periodText.textContent = "sem eventos registrados";
    if (els.helpPeriod) els.helpPeriod.textContent = "período disponível";
    return;
  }

  const [minY, minM] = dates[0].split("-").map(Number);
  const [maxY, maxM] = dates[dates.length - 1].split("-").map(Number);
  const fmt = (y, m) => `${MONTH_SHORT_PT[m - 1].toLowerCase()}/${y}`;

  if (els.periodBadge) {
    els.periodBadge.textContent = minY === maxY ? String(minY) : `${minY}–${maxY}`;
  }
  if (els.periodText) els.periodText.textContent = `${fmt(minY, minM)} – ${fmt(maxY, maxM)}`;
  if (els.helpPeriod) {
    els.helpPeriod.textContent = minY === maxY ? String(minY) : `${minY} a ${maxY}`;
  }
}

// Guia "Como usar"
const HELP_SEEN_KEY = "cicatrizes_help_seen";

function openHelp() {
  if (!els.helpOverlay) return;
  els.helpOverlay.classList.remove("hidden");
  if (els.btnHelpOk) els.btnHelpOk.focus();
}

function closeHelp() {
  if (!els.helpOverlay) return;
  els.helpOverlay.classList.add("hidden");
  try {
    localStorage.setItem(HELP_SEEN_KEY, "1");
  } catch (_) {
    /* armazenamento indisponível: ignora */
  }
}

let helpAutoChecked = false;
function maybeShowHelpOnFirstVisit() {
  if (helpAutoChecked || state.demoMode) return;
  helpAutoChecked = true;
  let seen = false;
  try {
    seen = localStorage.getItem(HELP_SEEN_KEY) === "1";
  } catch (_) {
    seen = false;
  }
  if (!seen) openHelp();
}

function updateKpis() {
  const monthFilter = state.selectedMonth;
  const yearFilter = state.selectedYear;
  const matchTemporal = (isoDate) => {
    const d = String(isoDate || "");
    if (monthFilter) return d.startsWith(`${monthFilter}-`);
    if (yearFilter && yearFilter !== "todos") return d.startsWith(`${yearFilter}-`);
    return true;
  };
  const scars = state.cicatrizes.filter((c) => matchTemporal(c.data_foco));
  const pends = state.pendentes.filter((p) => matchTemporal(p.data_foco));

  const totalScars = scars.length;
  const totalArea = scars.reduce((acc, item) => acc + Number(item.area_ha || 0), 0);
  const totalAltaArea = scars.reduce(
    (acc, item) => acc + Number((item.severidade_classes && item.severidade_classes.alta_ha) || 0),
    0
  );
  const totalPending = pends.length;

  els.kpiTotalCicatrizes.textContent = String(totalScars);
  els.kpiAreaTotal.textContent = `${formatNumberBr(totalArea, 1)} ha`;
  if (els.kpiAltaArea) {
    els.kpiAltaArea.textContent = `${formatNumberBr(totalAltaArea, 1)} ha`;
  }
  if (els.kpiPendentes) {
    els.kpiPendentes.textContent = String(totalPending);
  }
  if (els.kpiPendingPill) {
    els.kpiPendingPill.classList.toggle("hidden", totalPending === 0);
  }

  if (els.mobileKpiSummary) {
    let prefix = "";
    if (monthFilter) {
      const [my, mm] = monthFilter.split("-").map(Number);
      prefix = `${MONTH_SHORT_PT[mm - 1]}/${my} · `;
    } else if (yearFilter && yearFilter !== "todos") {
      prefix = `${yearFilter} · `;
    }
    els.mobileKpiSummary.textContent = `${prefix}${totalScars} cicatrizes · ${formatNumberBr(totalArea, 1)} ha`;
  }
  if (els.mobilePendingDot) {
    els.mobilePendingDot.classList.toggle("hidden", totalPending === 0);
    if (totalPending > 0) {
      els.mobilePendingDot.textContent = `${totalPending} pend.`;
    }
  }
}

function buildYearPillList() {
  const yearStats = new Map();
  const ensureYear = (yr) => {
    if (!yearStats.has(yr)) {
      yearStats.set(yr, { scars: 0, area: 0, pendentes: 0 });
    }
    return yearStats.get(yr);
  };

  for (const s of state.cicatrizes) {
    const yr = String(s.data_foco || "").slice(0, 4);
    if (!yr) continue;
    const st = ensureYear(yr);
    st.scars += 1;
    st.area += Number(s.area_ha || 0);
  }
  for (const p of state.pendentes) {
    const yr = String(p.data_foco || "").slice(0, 4);
    if (!yr) continue;
    ensureYear(yr).pendentes += 1;
  }

  const yearsSorted = Array.from(yearStats.keys()).sort((a, b) => b.localeCompare(a));
  const totalCount = state.cicatrizes.length + state.pendentes.length;
  const pills = [{ value: "todos", label: "Todos", count: totalCount }];

  for (const yr of yearsSorted) {
    const st = yearStats.get(yr);
    pills.push({ value: yr, label: yr, count: st.scars + st.pendentes });
  }
  return pills;
}

function renderYearPills() {
  const pillsData = buildYearPillList();
  const containers = [els.yearPills, els.mobileYearPills].filter(Boolean);

  for (const container of containers) {
    container.innerHTML = "";
    const fragment = document.createDocumentFragment();
    for (const item of pillsData) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "year-pill";
      if (state.selectedYear === item.value) {
        btn.classList.add("active");
      }
      btn.innerHTML = `<span>${escapeHtml(item.label)}</span><span class="year-pill-count">${escapeHtml(item.count)}</span>`;
      btn.addEventListener("click", () => applyYearFilter(item.value));
      fragment.appendChild(btn);
    }
    container.appendChild(fragment);
  }
}

function applyYearFilter(yearVal) {
  state.selectedYear = yearVal || "todos";
  state.selectedMonth = null;
  state.selectedDate = null;
  if (state.selectedYear !== "todos") {
    state.calendarYear = Number(state.selectedYear);
  }
  const recent = getMostRecentEventDate(state.selectedYear) || getMostRecentEventDate("todos");
  if (recent) {
    const [y, m] = recent.split("-").map(Number);
    state.calendarYear = y;
    state.calendarMonth = m - 1;
  }
  updateKpis();
  renderYearPills();
  renderCalendar();
  renderList();
}

const MONTH_NAMES_PT = [
  "Janeiro",
  "Fevereiro",
  "Março",
  "Abril",
  "Maio",
  "Junho",
  "Julho",
  "Agosto",
  "Setembro",
  "Outubro",
  "Novembro",
  "Dezembro",
];

const MONTH_SHORT_PT = [
  "Jan",
  "Fev",
  "Mar",
  "Abr",
  "Mai",
  "Jun",
  "Jul",
  "Ago",
  "Set",
  "Out",
  "Nov",
  "Dez",
];

function getEventsByDateMap() {
  const byDate = new Map();
  const ensure = (d) => {
    if (!byDate.has(d)) byDate.set(d, { scars: [], pendentes: [] });
    return byDate.get(d);
  };
  for (const s of state.cicatrizes) {
    if (s.data_foco) ensure(s.data_foco).scars.push(s);
  }
  for (const p of state.pendentes) {
    if (p.data_foco) ensure(p.data_foco).pendentes.push(p);
  }
  return byDate;
}

function getMostRecentEventDate(yearFilter = "todos") {
  const allDates = [
    ...state.cicatrizes.map((c) => c.data_foco),
    ...state.pendentes.map((p) => p.data_foco),
  ].filter((d) => d && (yearFilter === "todos" || String(d).startsWith(`${yearFilter}-`)));
  if (allDates.length === 0) return null;
  allDates.sort((a, b) => String(b).localeCompare(String(a)));
  return allDates[0];
}

function getActiveFireYears() {
  const years = new Set();
  const addYear = (iso) => {
    if (!iso || iso.length < 4) return;
    years.add(String(iso).slice(0, 4));
  };
  for (const s of state.cicatrizes) addYear(s.data_foco);
  for (const p of state.pendentes) addYear(p.data_foco);
  return Array.from(years).sort((a, b) => a.localeCompare(b));
}

function setCalendarView(view) {
  state.calendarView = view === "annual" ? "annual" : "monthly";
  els.calViewButtons.forEach((btn) => {
    const active = btn.dataset.calView === state.calendarView;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  renderCalendar();
  renderList();
}

function renderAnnualCalendar(byDate) {
  const activeYears = getActiveFireYears();
  let targetYearStr = String(state.calendarYear);

  if (state.selectedYear !== "todos" && activeYears.includes(state.selectedYear)) {
    targetYearStr = state.selectedYear;
  } else if (activeYears.length > 0 && !activeYears.includes(targetYearStr)) {
    targetYearStr = activeYears[activeYears.length - 1];
  }

  const year = Number(targetYearStr) || nowDate.getFullYear();
  state.calendarYear = year;

  els.calMonthLabel.textContent = String(year);
  els.btnClearDate.classList.toggle("hidden", !(state.selectedMonth || state.selectedDate));

  const yearIdx = activeYears.indexOf(String(year));
  if (activeYears.length > 0) {
    els.calPrev.disabled = yearIdx <= 0;
    els.calNext.disabled = yearIdx < 0 || yearIdx >= activeYears.length - 1;
  } else {
    els.calPrev.disabled = true;
    els.calNext.disabled = true;
  }

  const monthStats = Array.from({ length: 12 }, () => ({
    scars: 0,
    pendentes: 0,
    area: 0,
    days: 0,
  }));

  for (const [iso, entry] of byDate.entries()) {
    if (!iso.startsWith(`${year}-`)) continue;
    const mIdx = Number(iso.slice(5, 7)) - 1;
    if (mIdx < 0 || mIdx > 11) continue;
    const st = monthStats[mIdx];
    st.days += 1;
    st.scars += entry.scars.length;
    st.pendentes += entry.pendentes.length;
    st.area += entry.scars.reduce((acc, s) => acc + Number(s.area_ha || 0), 0);
  }

  const maxArea = monthStats.reduce((acc, st) => Math.max(acc, st.area), 0);
  let activeMonthsCount = 0;
  let totalScarsYear = 0;
  let totalAreaYear = 0;

  els.calAnnualGrid.innerHTML = "";
  const fragment = document.createDocumentFragment();

  for (let mIdx = 0; mIdx < 12; mIdx += 1) {
    const st = monthStats[mIdx];
    const totalEvents = st.scars + st.pendentes;
    const ym = `${year}-${String(mIdx + 1).padStart(2, "0")}`;

    if (totalEvents > 0) {
      activeMonthsCount += 1;
      totalScarsYear += st.scars;
      totalAreaYear += st.area;
    }

    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "cal-month-tile";

    if (totalEvents === 0) {
      tile.disabled = true;
    } else {
      let heatClass = "heat-1";
      if (st.area >= 2500) heatClass = "heat-4";
      else if (st.area >= 500) heatClass = "heat-3";
      else if (st.area >= 50) heatClass = "heat-2";
      tile.classList.add(heatClass);
    }

    if (state.selectedMonth === ym) {
      tile.classList.add("selected");
    }

    const countText =
      totalEvents === 0
        ? "—"
        : st.scars > 0
          ? `${st.scars} cic.`
          : `${st.pendentes} pend.`;
    const areaText =
      st.area > 0
        ? `${formatNumberBr(st.area, st.area >= 100 ? 0 : 1)} ha`
        : totalEvents > 0
          ? `${st.days} dia(s)`
          : "sem foco";
    const fillPct =
      totalEvents === 0
        ? 0
        : maxArea > 0 && st.area > 0
          ? Math.max(10, Math.round((st.area / maxArea) * 100))
          : 20;

    tile.innerHTML = `
      <div class="cal-tile-top">
        <span class="cal-tile-name">${MONTH_SHORT_PT[mIdx]}</span>
        <span class="cal-tile-count">${escapeHtml(countText)}</span>
      </div>
      <span class="cal-tile-area">${escapeHtml(areaText)}</span>
      <span class="cal-tile-bar"><span class="cal-tile-bar-fill" style="width:${fillPct}%"></span></span>
    `;

    if (totalEvents > 0) {
      tile.title = `${MONTH_NAMES_PT[mIdx]} ${year}: ${st.days} dia(s) · ${st.scars} cicatriz(es) · ${formatNumberBr(st.area, 2)} ha`;
      tile.addEventListener("click", () => {
        if (state.selectedMonth === ym) {
          state.selectedMonth = null;
          state.selectedDate = null;
          updateKpis();
          renderCalendar();
          renderList();
          return;
        }
        state.selectedYear = String(year);
        state.selectedMonth = ym;
        state.selectedDate = null;
        state.calendarMonth = mIdx;
        updateKpis();
        renderYearPills();
        renderCalendar();
        renderList();
        fitMapToVisibleLayers();
        if (isMobileViewport()) {
          closeMobileSheet();
        }
      });
    }

    fragment.appendChild(tile);
  }

  els.calAnnualGrid.appendChild(fragment);

  els.calSummary.innerHTML = "";
  if (activeYears.length === 0) {
    els.calSummary.textContent = "Nenhum registro disponível";
  } else {
    els.calSummary.textContent = `${activeMonthsCount} meses · ${totalScarsYear} cic. · ${formatNumberBr(
      totalAreaYear,
      0
    )} ha (ano ${yearIdx + 1}/${activeYears.length})`;
  }
}

function getActiveFireMonths(yearFilter = state.selectedYear) {
  const months = new Set();
  const addDate = (iso) => {
    if (!iso || iso.length < 7) return;
    if (yearFilter !== "todos" && !String(iso).startsWith(`${yearFilter}-`)) return;
    months.add(String(iso).slice(0, 7));
  };
  for (const s of state.cicatrizes) addDate(s.data_foco);
  for (const p of state.pendentes) addDate(p.data_foco);
  return Array.from(months).sort((a, b) => a.localeCompare(b));
}

function renderCalendarJumpSelect(byDate, activeMonths) {
  const select = els.calJumpSelect;
  if (!select) return;

  if (!activeMonths || activeMonths.length === 0) {
    select.classList.add("hidden");
    select.innerHTML = "";
    return;
  }

  const activeSet = new Set(activeMonths);
  const monthMap = new Map();
  for (const [iso, entry] of byDate.entries()) {
    const ym = iso.slice(0, 7);
    if (!activeSet.has(ym)) continue;
    if (!monthMap.has(ym)) {
      monthMap.set(ym, { days: 0, scars: 0, pendentes: 0, area: 0 });
    }
    const stats = monthMap.get(ym);
    stats.days += 1;
    stats.scars += entry.scars.length;
    stats.pendentes += entry.pendentes.length;
    stats.area += entry.scars.reduce((acc, s) => acc + Number(s.area_ha || 0), 0);
  }

  const monthsSorted = Array.from(activeSet).sort((a, b) => b.localeCompare(a));
  select.classList.remove("hidden");
  select.innerHTML = "";

  const currentYm = `${state.calendarYear}-${String(state.calendarMonth + 1).padStart(2, "0")}`;

  for (const ym of monthsSorted) {
    const [y, m] = ym.split("-").map(Number);
    const stats = monthMap.get(ym) || { days: 0, scars: 0, pendentes: 0, area: 0 };
    const opt = document.createElement("option");
    opt.value = ym;
    const labelParts = [`${MONTH_NAMES_PT[m - 1]} ${y}`];
    labelParts.push(`${stats.days} dia(s)`);
    if (stats.scars > 0) {
      labelParts.push(`${stats.scars} cicatriz(es) · ${formatNumberBr(stats.area, 1)} ha`);
    } else if (stats.pendentes > 0) {
      labelParts.push(`${stats.pendentes} pendente(s)`);
    }
    opt.textContent = labelParts.join(" — ");
    if (ym === currentYm) {
      opt.selected = true;
    }
    select.appendChild(opt);
  }
}

function renderCalendar() {
  const byDate = getEventsByDateMap();
  const isAnnual = state.calendarView === "annual";

  if (els.calJumpSelect) els.calJumpSelect.classList.toggle("hidden", isAnnual);
  if (els.calWeekdays) els.calWeekdays.classList.toggle("hidden", isAnnual);
  if (els.calGrid) els.calGrid.classList.toggle("hidden", isAnnual);
  if (els.calAnnualGrid) els.calAnnualGrid.classList.toggle("hidden", !isAnnual);

  if (isAnnual) {
    renderAnnualCalendar(byDate);
    return;
  }

  const activeMonths = getActiveFireMonths(state.selectedYear);
  let currentYm = `${state.calendarYear}-${String(state.calendarMonth + 1).padStart(2, "0")}`;

  if (activeMonths.length > 0 && !activeMonths.includes(currentYm)) {
    currentYm = activeMonths[activeMonths.length - 1];
    const [snapY, snapM] = currentYm.split("-").map(Number);
    state.calendarYear = snapY;
    state.calendarMonth = snapM - 1;
  }

  const year = state.calendarYear;
  const month = state.calendarMonth;
  els.calMonthLabel.textContent = `${MONTH_NAMES_PT[month]} ${year}`;
  els.btnClearDate.classList.toggle("hidden", !(state.selectedDate || state.selectedMonth));

  const activeIdx = activeMonths.indexOf(currentYm);
  if (activeMonths.length > 0) {
    els.calPrev.disabled = activeIdx <= 0;
    els.calNext.disabled = activeIdx < 0 || activeIdx >= activeMonths.length - 1;
  } else {
    els.calPrev.disabled = true;
    els.calNext.disabled = true;
  }

  renderCalendarJumpSelect(byDate, activeMonths);
  const firstWeekday = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();

  els.calGrid.innerHTML = "";
  const fragment = document.createDocumentFragment();

  for (let i = 0; i < firstWeekday; i += 1) {
    const emptyCell = document.createElement("span");
    emptyCell.className = "cal-day cal-empty";
    fragment.appendChild(emptyCell);
  }

  let fireDaysInMonth = 0;

  for (let day = 1; day <= daysInMonth; day += 1) {
    const iso = `${year}-${String(month + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
    const entry = byDate.get(iso);
    const scarsCount = entry ? entry.scars.length : 0;
    const pendCount = entry ? entry.pendentes.length : 0;
    const hasAny = scarsCount + pendCount > 0;

    if (hasAny) fireDaysInMonth += 1;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cal-day";
    btn.textContent = String(day);

    if (scarsCount > 0 && pendCount > 0) {
      btn.classList.add("has-both");
    } else if (scarsCount > 0) {
      btn.classList.add("has-scar");
    } else if (pendCount > 0) {
      btn.classList.add("has-pending");
    } else {
      btn.disabled = true;
    }

    if (state.selectedDate === iso) {
      btn.classList.add("selected");
    }

    if (hasAny) {
      const parts = [];
      if (scarsCount > 0) {
        const dayArea = entry.scars.reduce((acc, s) => acc + Number(s.area_ha || 0), 0);
        parts.push(`${scarsCount} cicatriz(es) (${formatNumberBr(dayArea, 2)} ha)`);
      }
      if (pendCount > 0) {
        parts.push(`${pendCount} foco(s) pendente(s)`);
      }
      btn.title = `${formatDateBr(iso)}: ${parts.join(" · ")}`;
      btn.addEventListener("click", () => {
        if (state.selectedDate === iso) {
          state.selectedDate = null;
          renderCalendar();
          renderList();
          return;
        }
        state.selectedDate = iso;
        state.selectedMonth = null;
        if (state.selectedYear !== "todos" && !iso.startsWith(`${state.selectedYear}-`)) {
          state.selectedYear = iso.slice(0, 4);
          renderYearPills();
        }
        updateKpis();
        renderCalendar();
        renderList();
        const dayEvents = [...entry.scars, ...entry.pendentes];
        const firstEvent = dayEvents[0];
        if (firstEvent) {
          if (dayEvents.length === 1) {
            selectEvent(firstEvent.id_evento, true);
          } else {
            selectEvent(firstEvent.id_evento, false);
            const bounds = L.latLngBounds([]);
            for (const ev of dayEvents) {
              const scarLayer = state.scarLayers.get(ev.id_evento);
              if (scarLayer) {
                const b = scarLayer.getBounds();
                if (b && b.isValid()) bounds.extend(b);
              }
              const pendMarker = state.pendingMarkers.get(ev.id_evento);
              if (pendMarker) {
                bounds.extend(pendMarker.getLatLng());
              }
            }
            if (bounds.isValid()) {
              map.fitBounds(bounds.pad(0.25), getMapFitOptions(15));
            }
          }
        }
        if (isMobileViewport()) {
          closeMobileSheet();
        }
      });
    }

    fragment.appendChild(btn);
  }

  els.calGrid.appendChild(fragment);

  els.calSummary.innerHTML = "";
  if (activeMonths.length === 0) {
    els.calSummary.textContent = "Nenhum mês com foco registrado";
  } else {
    const dayLabel =
      fireDaysInMonth === 1
        ? "1 dia com incêndio"
        : `${fireDaysInMonth} dias com incêndio`;
    els.calSummary.textContent = `${dayLabel} · mês ${activeIdx + 1} de ${activeMonths.length}`;
  }
}

async function preloadScarGeoJsons(cicatrizes) {
  const versionTag = encodeURIComponent(state.catalogo?.atualizado_em || Date.now());
  const queue = cicatrizes.filter(
    (item) => item.geojson_path && !state.geoJsonCache.has(item.id_evento)
  );
  const concurrency = 12;
  let index = 0;

  async function worker() {
    while (index < queue.length) {
      const current = queue[index];
      index += 1;
      try {
        const resp = await fetch(`${current.geojson_path}?v=${versionTag}`, {
          cache: "no-store",
        });
        if (!resp.ok) continue;
        const geojson = await resp.json();
        state.geoJsonCache.set(current.id_evento, geojson);
      } catch (err) {
        console.warn(`Erro ao carregar GeoJSON ${current.geojson_path}:`, err);
      }
    }
  }

  const workers = Array.from({ length: Math.min(concurrency, queue.length) }, () => worker());
  await Promise.allSettled(workers);
}

function renderMapLayers() {
  scarsLayerGroup.clearLayers();
  pendingLayerGroup.clearLayers();
  state.scarLayers.clear();
  state.pendingMarkers.clear();

  for (const scar of state.cicatrizes) {
    const geojson = state.geoJsonCache.get(scar.id_evento);
    if (!geojson) continue;

    const layer = L.geoJSON(geojson, {
      style: (feature) => getFeatureStyle(feature, scar, false),
      onEachFeature: (feature, subLayer) => {
        const props = feature.properties || {};
        const zonaHtml = props.severidade_classe
          ? `<br/>Zona: <strong>${escapeHtml(props.severidade_classe)}</strong> (${escapeHtml(
              formatNumberBr(props.area_classe_ha, 2)
            )} ha · ${escapeHtml(formatNumberBr(props.pct_area_cicatriz, 1))}%)`
          : "";
        subLayer.bindPopup(`
          <strong>${escapeHtml(scar.id_evento)}</strong><br/>
          Foco: ${escapeHtml(formatDateBr(scar.data_foco))}<br/>
          Área total: <strong>${escapeHtml(formatNumberBr(scar.area_ha, 2))} ha</strong><br/>
          dNBR médio: ${escapeHtml(formatNumberBr(scar.dnbr_medio, 3))} (${escapeHtml(scar.severidade || "—")})${zonaHtml}
        `);
        subLayer.on("click", () => {
          if (isMobileViewport()) {
            setTimeout(() => subLayer.closePopup(), 0);
          }
        });
      },
    });

    layer.on("click", () => selectEvent(scar.id_evento, false));
    layer.on("mouseover", () => {
      if (state.selectedId !== scar.id_evento) {
        layer.eachLayer((sub) => {
          sub.setStyle({
            weight: 0.9,
            fillOpacity: Math.min(0.95, state.scarOpacity + 0.14),
          });
        });
      }
    });
    layer.on("mouseout", () => {
      if (state.selectedId !== scar.id_evento) {
        layer.eachLayer((sub) => {
          sub.setStyle(getFeatureStyle(sub.feature, scar, false));
        });
      }
    });

    layer.addTo(scarsLayerGroup);
    state.scarLayers.set(scar.id_evento, layer);
  }

  for (const pend of state.pendentes) {
    if (pend.lat === undefined || pend.lon === undefined) continue;
    const icon = L.divIcon({
      className: "pending-marker-wrapper",
      html: '<div class="pending-pulse-dot"></div>',
      iconSize: [16, 16],
      iconAnchor: [8, 8],
    });

    const marker = L.marker([Number(pend.lat), Number(pend.lon)], { icon });
    marker.on("click", () => selectEvent(pend.id_evento, false));
    marker.bindPopup(`
      <strong>${escapeHtml(pend.id_evento)}</strong> (Pendente)<br/>
      Foco: ${escapeHtml(formatDateBr(pend.data_foco))} ${escapeHtml(pend.hora_foco_utc || "")} UTC<br/>
      Satélite: ${escapeHtml(pend.satelite_foco || "—")}<br/>
      <em>${escapeHtml(pend.observacao || "Aguardando imagem Sentinel-2 limpa")}</em>
    `);

    marker.addTo(pendingLayerGroup);
    state.pendingMarkers.set(pend.id_evento, marker);
  }
}

function getCombinedFilteredEvents() {
  const scarItems = state.cicatrizes.map((item) => ({
    ...item,
    _tipo: "cicatriz",
  }));
  const pendingItems = state.pendentes.map((item) => ({
    ...item,
    _tipo: "pendente",
  }));

  const combined = [...scarItems, ...pendingItems].sort((a, b) => {
    const cmp = String(b.data_foco || "").localeCompare(String(a.data_foco || ""));
    if (cmp !== 0) return cmp;
    return String(b.id_evento || "").localeCompare(String(a.id_evento || ""));
  });

  const q = state.searchQuery.trim().toLowerCase();

  return combined.filter((item) => {
    if (state.statusFilter !== "todos" && item._tipo !== state.statusFilter) {
      return false;
    }
    if (state.selectedYear !== "todos") {
      if (!String(item.data_foco || "").startsWith(`${state.selectedYear}-`)) {
        return false;
      }
    }
    if (state.selectedMonth) {
      if (!String(item.data_foco || "").startsWith(`${state.selectedMonth}-`)) {
        return false;
      }
    }
    if (state.selectedDate && String(item.data_foco || "") !== state.selectedDate) {
      return false;
    }
    if (q) {
      const haystack = [
        item.id_evento,
        item.data_foco,
        item.satelite_foco,
        item.severidade,
        item.observacao,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (!haystack.includes(q)) return false;
    }
    return true;
  });
}

function syncMapVisibility(filteredEvents) {
  const visibleIds = new Set(filteredEvents.map((item) => item.id_evento));

  for (const [id, layer] of state.scarLayers.entries()) {
    const shouldShow = visibleIds.has(id);
    const isShown = scarsLayerGroup.hasLayer(layer);
    if (shouldShow && !isShown) {
      scarsLayerGroup.addLayer(layer);
    } else if (!shouldShow && isShown) {
      scarsLayerGroup.removeLayer(layer);
    }
  }

  for (const [id, marker] of state.pendingMarkers.entries()) {
    const shouldShow = visibleIds.has(id);
    const isShown = pendingLayerGroup.hasLayer(marker);
    if (shouldShow && !isShown) {
      pendingLayerGroup.addLayer(marker);
    } else if (!shouldShow && isShown) {
      pendingLayerGroup.removeLayer(marker);
    }
  }

  if (state.selectedId && !visibleIds.has(state.selectedId)) {
    hideDetails();
  }

  if (els.mapFilterBanner && els.mapFilterText) {
    if (state.selectedDate) {
      const total = filteredEvents.length;
      els.mapFilterText.textContent = `${formatDateBr(state.selectedDate)} · ${total} ${
        total === 1 ? "evento" : "eventos"
      }`;
      els.mapFilterBanner.classList.remove("hidden");
    } else if (state.selectedMonth) {
      const total = filteredEvents.length;
      const [my, mm] = state.selectedMonth.split("-").map(Number);
      els.mapFilterText.textContent = `${MONTH_NAMES_PT[mm - 1]} ${my} · ${total} ${
        total === 1 ? "evento" : "eventos"
      }`;
      els.mapFilterBanner.classList.remove("hidden");
    } else if (state.selectedYear !== "todos") {
      const total = filteredEvents.length;
      els.mapFilterText.textContent = `Ano ${state.selectedYear} · ${total} ${
        total === 1 ? "evento" : "eventos"
      }`;
      els.mapFilterBanner.classList.remove("hidden");
    } else {
      els.mapFilterBanner.classList.add("hidden");
    }
  }
}

function createEventCardElement(item) {
  const isScar = item._tipo === "cicatriz";
  const sevClass = isScar ? `sev-${getSeverityTier(item.dnbr_medio)}` : "sev-pending";

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = `event-card ${sevClass}`;
  if (state.selectedId === item.id_evento) {
    btn.classList.add("selected");
  }

  const pillClass = isScar ? "pill-scar" : "pill-pending";
  const pillLabel = isScar ? "Cicatriz" : "Pendente";

  const metaHtml = isScar
    ? `
      <span>Foco: <strong>${escapeHtml(formatDateBr(item.data_foco))}</strong></span>
      <span>Área: <strong>${escapeHtml(formatNumberBr(item.area_ha, 2))} ha</strong></span>
      <span>dNBR: <strong>${escapeHtml(formatNumberBr(item.dnbr_medio, 3))}</strong></span>
      <span>Severidade: <strong>${escapeHtml(item.severidade || "—")}</strong></span>
    `
    : `
      <span>Foco: <strong>${escapeHtml(formatDateBr(item.data_foco))}</strong></span>
      <span>Detecções: <strong>${escapeHtml(item.num_focos || 1)}</strong></span>
      <span>Satélite: <strong>${escapeHtml(item.satelite_foco || "—")}</strong></span>
      <span>Status: <strong>Aguardando S2</strong></span>
    `;

  btn.innerHTML = `
    <div class="event-card-top">
      <span class="event-id">${escapeHtml(item.id_evento)}</span>
      <span class="status-pill ${pillClass}">${pillLabel}</span>
    </div>
    <div class="event-meta">${metaHtml}</div>
  `;

  btn.addEventListener("click", () => {
    selectEvent(item.id_evento, true);
    if (isMobileViewport()) {
      closeMobileSheet();
    }
  });
  return btn;
}

function renderCalendarDayEvents(filteredEvents) {
  if (!els.calendarDayEvents) return;
  els.calendarDayEvents.innerHTML = "";

  if (!state.selectedDate && !state.selectedMonth) {
    const hintText =
      state.calendarView === "annual"
        ? "Clique em um mês com incêndio para filtrar o mapa e ver os registros."
        : "Clique em um dia destacado para isolar o incêndio no mapa e ver suas zonas de severidade.";
    els.calendarDayEvents.innerHTML = `<div class="cal-day-hint">${hintText}</div>`;
    return;
  }

  const heading = document.createElement("div");
  heading.className = "cal-day-heading";

  if (state.selectedDate) {
    heading.innerHTML = `
      <span>Registros de ${escapeHtml(formatDateBr(state.selectedDate))}</span>
      <span>${filteredEvents.length}</span>
    `;
  } else if (state.selectedMonth) {
    const [my, mm] = state.selectedMonth.split("-").map(Number);
    const titleSpan = document.createElement("span");
    titleSpan.textContent = `Registros de ${MONTH_NAMES_PT[mm - 1]} ${my}`;

    const actionsSpan = document.createElement("span");
    actionsSpan.className = "cal-day-heading-actions";

    const openMonthBtn = document.createElement("button");
    openMonthBtn.type = "button";
    openMonthBtn.className = "cal-open-month-btn";
    openMonthBtn.textContent = "Ver dias →";
    openMonthBtn.addEventListener("click", () => {
      state.calendarYear = my;
      state.calendarMonth = mm - 1;
      setCalendarView("monthly");
    });

    const countSpan = document.createElement("span");
    countSpan.textContent = String(filteredEvents.length);

    actionsSpan.appendChild(openMonthBtn);
    actionsSpan.appendChild(countSpan);
    heading.appendChild(titleSpan);
    heading.appendChild(actionsSpan);
  }
  els.calendarDayEvents.appendChild(heading);

  if (filteredEvents.length === 0) {
    const empty = document.createElement("div");
    empty.className = "cal-day-hint";
    empty.textContent = "Nenhum evento correspondente ao filtro atual nesta data.";
    els.calendarDayEvents.appendChild(empty);
    return;
  }

  const fragment = document.createDocumentFragment();
  for (const item of filteredEvents) {
    fragment.appendChild(createEventCardElement(item));
  }
  els.calendarDayEvents.appendChild(fragment);
}

function renderList() {
  const totalRealItems = state.cicatrizes.length + state.pendentes.length;
  const filtered = getCombinedFilteredEvents();
  syncMapVisibility(filtered);

  if (els.tabListCount) {
    els.tabListCount.textContent = String(filtered.length);
  }
  if (els.mobileListCount) {
    els.mobileListCount.textContent = String(filtered.length);
  }

  renderCalendarDayEvents(filtered);

  els.eventList.innerHTML = "";

  if (totalRealItems === 0) {
    els.emptyState.classList.remove("hidden");
    els.eventList.classList.add("hidden");
    return;
  }

  els.emptyState.classList.add("hidden");
  els.eventList.classList.remove("hidden");

  if (filtered.length === 0) {
    els.eventList.innerHTML = `
      <div class="empty-state" style="padding: 18px 8px;">
        <p>Nenhum evento corresponde aos filtros aplicados.</p>
      </div>
    `;
    return;
  }

  const fragment = document.createDocumentFragment();
  for (const item of filtered) {
    fragment.appendChild(createEventCardElement(item));
  }

  els.eventList.appendChild(fragment);
}

function selectEvent(eventId, shouldZoom = true) {
  state.selectedId = eventId;

  for (const [id, layer] of state.scarLayers.entries()) {
    const itemScar = state.cicatrizes.find((c) => c.id_evento === id);
    if (!itemScar) continue;
    const isSelected = id === eventId;
    layer.eachLayer((sub) => {
      sub.setStyle(getFeatureStyle(sub.feature, itemScar, isSelected));
    });
  }

  const scar = state.cicatrizes.find((c) => c.id_evento === eventId);
  if (scar) {
    const layer = state.scarLayers.get(eventId);
    if (layer && shouldZoom) {
      const bounds = layer.getBounds();
      if (bounds && bounds.isValid()) {
        map.fitBounds(bounds.pad(0.25), getMapFitOptions(15));
      }
      if (!isMobileViewport()) {
        const subLayers = layer.getLayers();
        if (subLayers.length > 0) {
          subLayers[subLayers.length - 1].openPopup();
        }
      } else {
        map.closePopup();
      }
    }
    showDetails(scar, "cicatriz");
    renderList();
    return;
  }

  const pend = state.pendentes.find((p) => p.id_evento === eventId);
  if (pend) {
    const marker = state.pendingMarkers.get(eventId);
    if (marker && shouldZoom) {
      map.setView(marker.getLatLng(), 14);
    }
    if (marker && !isMobileViewport()) {
      marker.openPopup();
    } else if (isMobileViewport()) {
      map.closePopup();
    }
    showDetails(pend, "pendente");
    renderList();
  }
}

function showDetails(item, tipo) {
  els.detailPanel.classList.remove("hidden");
  els.detailTitle.textContent = item.id_evento;

  const isScar = tipo === "cicatriz";
  els.detailStatusBadge.textContent = isScar ? "Cicatriz Mapeada" : "Aguardando Sentinel-2";
  els.detailStatusBadge.className = `status-pill ${isScar ? "pill-scar" : "pill-pending"}`;

  const rows = isScar
    ? [
        ["Data do Foco", formatDateBr(item.data_foco)],
        ["Imagem Sentinel-2", formatDateBr(item.data_imagem_pos)],
        ["Área Queimada", `${formatNumberBr(item.area_ha, 2)} ha`],
        [
          "dNBR Médio / Máx",
          `${formatNumberBr(item.dnbr_medio, 3)} / ${formatNumberBr(item.dnbr_max ?? item.dnbr_medio, 3)}`,
        ],
        ["Severidade", item.severidade || "—"],
        ["Satélite do Foco", item.satelite_foco || "—"],
      ]
    : [
        ["Data do Foco", formatDateBr(item.data_foco)],
        ["Hora (UTC)", item.hora_foco_utc || "—"],
        ["Focos Agrupados", String(item.num_focos || 1)],
        ["FRP Máximo", item.frp_max_mw ? `${formatNumberBr(item.frp_max_mw, 1)} MW` : "—"],
        ["Satélite", item.satelite_foco || "—"],
        ["Coordenadas", `${Number(item.lat).toFixed(4)}, ${Number(item.lon).toFixed(4)}`],
      ];

  els.detailGrid.innerHTML = rows
    .map(
      ([label, value]) => `
      <div class="detail-item">
        <dt>${escapeHtml(label)}</dt>
        <dd>${escapeHtml(value)}</dd>
      </div>
    `
    )
    .join("");

  const existingBreakdown = els.detailPanel.querySelector(".severity-breakdown");
  if (existingBreakdown) {
    existingBreakdown.remove();
  }

  if (isScar && item.severidade_classes) {
    const cls = item.severidade_classes;
    const totalHa = Math.max(
      Number(item.area_ha || 0),
      Number(cls.alta_ha || 0) +
        Number(cls.moderada_alta_ha || 0) +
        Number(cls.moderada_baixa_ha || 0) +
        Number(cls.baixa_ha || 0)
    );
    if (totalHa > 0) {
      const items = [
        { clsId: 4, label: "Alta", ha: Number(cls.alta_ha || 0) },
        { clsId: 3, label: "Mod.-Alta", ha: Number(cls.moderada_alta_ha || 0) },
        { clsId: 2, label: "Mod.-Baixa", ha: Number(cls.moderada_baixa_ha || 0) },
        { clsId: 1, label: "Baixa", ha: Number(cls.baixa_ha || 0) },
      ];
      const barSegs = items
        .filter((x) => x.ha > 0)
        .map(
          (x) =>
            `<span class="sev-seg-${x.clsId}" style="width:${((x.ha / totalHa) * 100).toFixed(
              1
            )}%" title="${escapeHtml(x.label)}: ${formatNumberBr(x.ha, 2)} ha"></span>`
        )
        .join("");

      const legendItems = items
        .map((x) => {
          const pct = ((x.ha / totalHa) * 100).toFixed(0);
          return `
            <span class="sev-breakdown-item">
              <i class="legend-swatch-sev-${x.clsId}"></i>
              <span>${escapeHtml(x.label)}: <strong>${formatNumberBr(x.ha, 1)} ha</strong> (${pct}%)</span>
            </span>
          `;
        })
        .join("");

      const box = document.createElement("div");
      box.className = "severity-breakdown";
      box.innerHTML = `
        <div class="severity-breakdown-title">Intensidade interna da queimada</div>
        <div class="severity-bar">${barSegs}</div>
        <div class="severity-breakdown-list">${legendItems}</div>
      `;
      els.detailPanel.insertBefore(box, els.detailActions);
    }
  }

  els.detailActions.innerHTML = "";

  if (isScar) {
    const btnGeoJson = document.createElement("button");
    btnGeoJson.type = "button";
    btnGeoJson.className = "btn btn-primary btn-sm";
    btnGeoJson.textContent = "Baixar GeoJSON";
    btnGeoJson.addEventListener("click", () => downloadScarGeoJson(item));
    els.detailActions.appendChild(btnGeoJson);
  }

  const btnZoom = document.createElement("button");
  btnZoom.type = "button";
  btnZoom.className = "btn btn-secondary btn-sm";
  btnZoom.textContent = "Centralizar";
  btnZoom.addEventListener("click", () => selectEvent(item.id_evento, true));
  els.detailActions.appendChild(btnZoom);

  const btnCsv = document.createElement("button");
  btnCsv.type = "button";
  btnCsv.className = "btn btn-ghost btn-sm";
  btnCsv.textContent = "CSV";
  btnCsv.addEventListener("click", downloadCatalogCsv);
  els.detailActions.appendChild(btnCsv);
}

function hideDetails() {
  state.selectedId = null;
  els.detailPanel.classList.add("hidden");
}

function triggerBlobDownload(filename, content, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

async function downloadScarGeoJson(scar) {
  let geojson = state.geoJsonCache.get(scar.id_evento);
  if (!geojson && scar.geojson_path) {
    try {
      const resp = await fetch(scar.geojson_path, { cache: "no-store" });
      if (resp.ok) {
        geojson = await resp.json();
        state.geoJsonCache.set(scar.id_evento, geojson);
      }
    } catch (err) {
      console.error("Erro ao baixar GeoJSON:", err);
    }
  }

  if (!geojson) {
    alert("Arquivo GeoJSON ainda não disponível para este evento.");
    return;
  }

  triggerBlobDownload(
    `${scar.id_evento}.geojson`,
    JSON.stringify(geojson, null, 2),
    "application/geo+json;charset=utf-8"
  );
}

function csvEscape(value) {
  const str = String(value ?? "");
  if (/[",;\n\r]/.test(str)) {
    return `"${str.replaceAll('"', '""')}"`;
  }
  return str;
}

function downloadCatalogCsv() {
  const headers = [
    "id_evento",
    "status",
    "data_foco",
    "data_imagem_pos",
    "area_ha",
    "dnbr_medio",
    "severidade",
    "area_baixa_ha",
    "area_mod_baixa_ha",
    "area_mod_alta_ha",
    "area_alta_ha",
    "satelite_foco",
    "lat",
    "lon",
    "municipio",
    "uf",
    "cod_ibge",
    "geojson_path",
  ];

  const rows = [
    ...state.cicatrizes.map((c) => {
      const sc = c.severidade_classes || {};
      return [
        c.id_evento,
        "processado",
        c.data_foco,
        c.data_imagem_pos || "",
        c.area_ha ?? "",
        c.dnbr_medio ?? "",
        c.severidade || "",
        sc.baixa_ha ?? "",
        sc.moderada_baixa_ha ?? "",
        sc.moderada_alta_ha ?? "",
        sc.alta_ha ?? "",
        c.satelite_foco || "",
        c.lat ?? "",
        c.lon ?? "",
        "São Carlos",
        "SP",
        3548906,
        c.geojson_path || "",
      ];
    }),
    ...state.pendentes.map((p) => [
      p.id_evento,
      "pendente",
      p.data_foco,
      "",
      "",
      "",
      "",
      "",
      "",
      "",
      "",
      p.satelite_foco || "",
      p.lat ?? "",
      p.lon ?? "",
      "São Carlos",
      "SP",
      3548906,
      "",
    ]),
  ];

  const csvContent =
    "\uFEFF" +
    [headers, ...rows].map((row) => row.map(csvEscape).join(",")).join("\r\n") +
    "\r\n";

  triggerBlobDownload(
    "catalogo_cicatrizes_sao_carlos.csv",
    csvContent,
    "text/csv;charset=utf-8"
  );
}

// Eventos da interface
els.searchInput.addEventListener("input", (e) => {
  state.searchQuery = e.target.value;
  renderList();
});

els.panelModeButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    setPanelTab(btn.dataset.panel || "calendar");
  });
});

els.dockButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    const target = btn.dataset.mobileTab || "map";
    if (target === "map") {
      closeMobileSheet();
    } else {
      openMobileSheet(target);
    }
  });
});

if (els.btnCloseSheet) {
  els.btnCloseSheet.addEventListener("click", closeMobileSheet);
}

window.addEventListener("resize", () => {
  map.invalidateSize();
});

els.calViewButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    setCalendarView(btn.dataset.calView || "monthly");
  });
});

els.calPrev.addEventListener("click", () => {
  if (state.calendarView === "annual") {
    const activeYears = getActiveFireYears();
    const idx = activeYears.indexOf(String(state.calendarYear));
    if (idx > 0) {
      const nextYear = activeYears[idx - 1];
      state.calendarYear = Number(nextYear);
      state.selectedYear = nextYear;
      state.selectedMonth = null;
      state.selectedDate = null;
      updateKpis();
      renderYearPills();
      renderCalendar();
      renderList();
    }
    return;
  }

  const activeMonths = getActiveFireMonths(state.selectedYear);
  const currentYm = `${state.calendarYear}-${String(state.calendarMonth + 1).padStart(2, "0")}`;
  const idx = activeMonths.indexOf(currentYm);
  if (idx > 0) {
    const [y, m] = activeMonths[idx - 1].split("-").map(Number);
    state.calendarYear = y;
    state.calendarMonth = m - 1;
    state.selectedMonth = null;
    state.selectedDate = null;
    updateKpis();
    renderCalendar();
    renderList();
  }
});

els.calNext.addEventListener("click", () => {
  if (state.calendarView === "annual") {
    const activeYears = getActiveFireYears();
    const idx = activeYears.indexOf(String(state.calendarYear));
    if (idx >= 0 && idx < activeYears.length - 1) {
      const nextYear = activeYears[idx + 1];
      state.calendarYear = Number(nextYear);
      state.selectedYear = nextYear;
      state.selectedMonth = null;
      state.selectedDate = null;
      updateKpis();
      renderYearPills();
      renderCalendar();
      renderList();
    }
    return;
  }

  const activeMonths = getActiveFireMonths(state.selectedYear);
  const currentYm = `${state.calendarYear}-${String(state.calendarMonth + 1).padStart(2, "0")}`;
  const idx = activeMonths.indexOf(currentYm);
  if (idx >= 0 && idx < activeMonths.length - 1) {
    const [y, m] = activeMonths[idx + 1].split("-").map(Number);
    state.calendarYear = y;
    state.calendarMonth = m - 1;
    state.selectedMonth = null;
    state.selectedDate = null;
    updateKpis();
    renderCalendar();
    renderList();
  }
});

els.btnClearDate.addEventListener("click", () => {
  state.selectedDate = null;
  state.selectedMonth = null;
  updateKpis();
  renderCalendar();
  renderList();
});

if (els.btnMapShowAll) {
  els.btnMapShowAll.addEventListener("click", () => {
    state.selectedDate = null;
    state.selectedMonth = null;
    state.selectedYear = "todos";
    updateKpis();
    renderYearPills();
    renderCalendar();
    renderList();
  });
}

els.calJumpSelect.addEventListener("change", (e) => {
  const ym = e.target.value;
  if (!ym) return;
  const [y, m] = ym.split("-").map(Number);
  state.calendarYear = y;
  state.calendarMonth = m - 1;
  state.selectedMonth = null;
  state.selectedDate = null;
  if (state.selectedYear !== "todos" && state.selectedYear !== String(y)) {
    state.selectedYear = String(y);
    renderYearPills();
  }
  updateKpis();
  renderCalendar();
  renderList();
});

els.tabButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    state.statusFilter = btn.dataset.filter || "todos";
    els.tabButtons.forEach((b) => b.classList.toggle("active", b === btn));
    renderList();
  });
});

els.btnDownloadCsv.addEventListener("click", downloadCatalogCsv);
els.btnCloseDetail.addEventListener("click", () => {
  hideDetails();
  renderList();
});

els.btnLoadDemo.addEventListener("click", async () => {
  state.demoMode = true;
  const demoCatalog = createDemoCatalog();
  await applyCatalogData(demoCatalog);
  selectEvent("DEMO-20240824-001", true);
});

els.btnExitDemo.addEventListener("click", () => {
  state.demoMode = false;
  state.geoJsonCache.clear();
  map.setView(SAO_CARLOS_CENTER, DEFAULT_ZOOM);
  fetchCatalog();
});

if (els.btnHelp) els.btnHelp.addEventListener("click", openHelp);
if (els.btnHelpClose) els.btnHelpClose.addEventListener("click", closeHelp);
if (els.btnHelpOk) els.btnHelpOk.addEventListener("click", closeHelp);
if (els.helpOverlay) {
  els.helpOverlay.addEventListener("click", (e) => {
    if (e.target === els.helpOverlay) closeHelp();
  });
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && els.helpOverlay && !els.helpOverlay.classList.contains("hidden")) {
    closeHelp();
  }
});

// Carrega o perímetro oficial e o catálogo inicial ao abrir a página
loadMunicipalityBoundary();
fetchCatalog();
