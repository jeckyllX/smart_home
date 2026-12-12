const WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const DAY_LABELS = {
    mon: "Mo",
    tue: "Tu",
    wed: "We",
    thu: "Th",
    fri: "Fr",
    sat: "Sa",
    sun: "Su",
};
const TIMEFRAME_LABELS = {
    6: "6h",
    24: "24h",
    72: "72h",
    168: "7d",
};

const SVG_SUN_ICON = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>';
const SVG_MOON_ICON = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';

const CHART_W = 520;
const CHART_H = 204;
const CHART_PAD_LEFT = 36;
const CHART_PAD_RIGHT = 10;
const CHART_PLOT_W = CHART_W - CHART_PAD_LEFT - CHART_PAD_RIGHT;
const T1_TOP = 16;
const T1_HEIGHT = 62;
const T1_BOTTOM = 78;
const T2_TOP = 98;
const T2_HEIGHT = 82;
const T2_BOTTOM = 180;

const RESTING_INSPECT_HTML = '<span class="inspect-hint">Hover chart to inspect</span>';

let currentConfig = null;
let currentState = null;
let roomHistory = {};
let selectedHistoryHours = 24;
let isHoveringChart = false;
let isDraggingControl = false;
let pendingFilterResetDevId = null;
let pendingFilterResetTimer = null;
let pendingPowerToggle = null;
let pendingPowerToggleTimer = null;

window.__roomCharts = window.__roomCharts || {};

function escapeHtml(str) {
    if (str == null) return "";
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function formatRoomName(room) {
    if (!room) return "";
    return String(room)
        .split("_")
        .filter(Boolean)
        .map(w => w.charAt(0).toUpperCase() + w.slice(1))
        .join(" ");
}

function formatModeLabel(mode) {
    if (!mode) return "";
    const s = String(mode);
    return s.charAt(0).toUpperCase() + s.slice(1);
}

function formatDuration(seconds) {
    const total = Math.max(0, Math.round(seconds));
    const mins = Math.floor(total / 60);
    const secs = total % 60;
    if (mins === 0) return `${secs}s`;
    if (secs === 0) return `${mins}m`;
    return `${mins}m ${secs}s`;
}

function formatAxisTime(tsSeconds) {
    const d = new Date(tsSeconds * 1000);
    const timeStr = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
    if (selectedHistoryHours > 24) {
        const dateStr = d.toLocaleDateString([], { month: "short", day: "numeric" });
        return `${dateStr} ${timeStr}`;
    }
    return timeStr;
}

function resolveInitialTheme() {
    const qs = new URLSearchParams(window.location.search);
    const paramTheme = qs.get("theme");
    if (paramTheme === "light" || paramTheme === "dark") {
        return paramTheme;
    }
    try {
        const stored = window.localStorage.getItem("sh_theme");
        if (stored === "light" || stored === "dark") {
            return stored;
        }
    } catch (_) {
        // Ignore localStorage access errors in restricted contexts.
    }
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
        return "dark";
    }
    return "light";
}

function applyTheme(theme, { persist = false } = {}) {
    const resolved = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", resolved);
    if (persist) {
        try {
            window.localStorage.setItem("sh_theme", resolved);
        } catch (_) {
            // Ignore localStorage write errors.
        }
    }
    const btn = document.getElementById("btn-theme");
    if (btn) {
        const isDark = resolved === "dark";
        btn.innerHTML = `${isDark ? SVG_SUN_ICON : SVG_MOON_ICON}<span>${isDark ? "Light" : "Dark"}</span>`;
        btn.setAttribute("aria-label", isDark ? "Switch to light theme" : "Switch to dark theme");
    }
}

function toggleTheme() {
    const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
    applyTheme(cur === "dark" ? "light" : "dark", { persist: true });
}

function showToast(message, type = "info") {
    const container = document.getElementById("toast-container");
    if (!container || !message) return;
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    const dismiss = () => {
        if (toast.parentNode) toast.parentNode.removeChild(toast);
    };
    toast.addEventListener("click", dismiss);
    container.appendChild(toast);
    setTimeout(dismiss, 4500);
}

function updateConnectionBadge(connected, lastEvalTs, pollIntervalSec) {
    const badge = document.getElementById("live-badge");
    const textEl = document.getElementById("live-text");
    if (!badge || !textEl) return;

    badge.classList.remove("stale", "disconnected");
    if (!connected) {
        badge.classList.add("disconnected");
        textEl.textContent = "Disconnected";
        return;
    }

    const interval = Number(pollIntervalSec) || 60;
    const staleAfterSec = Math.max(180, interval * 3);
    const nowSec = Date.now() / 1000;
    if (lastEvalTs != null && (nowSec - lastEvalTs) > staleAfterSec) {
        badge.classList.add("stale");
        textEl.textContent = "Stale";
        return;
    }

    textEl.textContent = "Live";
}

function toggleAccordion(forceState) {
    const el = document.getElementById("config-accordion");
    const header = document.getElementById("config-accordion-header");
    const arrow = document.getElementById("accordion-arrow");
    if (!el || !arrow) return;
    const isOpen = typeof forceState === "boolean"
        ? (el.classList.toggle("open", forceState), forceState)
        : el.classList.toggle("open");
    arrow.textContent = isOpen ? "Hide" : "Configure";
    if (header) header.setAttribute("aria-expanded", String(isOpen));
}

async function fetchState(opts = {}) {
    const background = Boolean(opts && opts.background);
    try {
        const [stateRes, histRes] = await Promise.all([
            fetch("/api/state"),
            fetch(`/api/history?hours=${selectedHistoryHours}`),
        ]);
        if (!stateRes.ok) {
            throw new Error(`HTTP ${stateRes.status}`);
        }
        currentState = await stateRes.json();
        if (histRes.ok) {
            const histData = await histRes.json();
            roomHistory = histData.rooms || {};
        }
        const pollSec = currentState.config && currentState.config.polling_interval_seconds;
        updateConnectionBadge(true, currentState.last_evaluation_time, pollSec);
        renderAlerts(currentState.alerts || []);
        renderOutdoorStrip(currentState);
        if (!(background && (isHoveringChart || isDraggingControl || pendingFilterResetDevId !== null || pendingPowerToggle !== null))) {
            renderRooms(currentState);
        }
        renderLogs(currentState);
    } catch (err) {
        console.error("Failed to fetch state:", err);
        updateConnectionBadge(false, null, 60);
        if (!background) {
            showToast("Failed to reach server for live state.", "error");
        }
    }
}

function renderAlerts(alerts) {
    const container = document.getElementById("alerts-banner");
    if (!alerts || !alerts.length) {
        container.style.display = "none";
        container.innerHTML = "";
        return;
    }
    container.style.display = "flex";
    container.innerHTML = alerts.map(a => {
        const isCrit = a.severity === "critical";
        return `
            <div class="alert-banner ${isCrit ? "alert-critical" : "alert-warning"}">
                <span>${escapeHtml(a.message)}</span>
                <span class="status-tag ${isCrit ? "tag-danger" : "tag-warning"}">
                    <span class="status-dot ${isCrit ? "dot-danger" : "dot-warning"}"></span>
                    ${escapeHtml(formatModeLabel(a.severity || "warning"))}
                </span>
            </div>
        `;
    }).join("");
}

function renderOutdoorStrip(state) {
    const strip = document.getElementById("outdoor-strip");
    if (!strip) return;
    const outdoorDevs = state && state.rooms ? (state.rooms.outdoor || []) : [];
    if (!outdoorDevs.length) {
        strip.style.display = "none";
        strip.innerHTML = "";
        return;
    }

    const dev = outdoorDevs[0];
    const sourceFlag = (dev.status_flags && dev.status_flags.length) ? dev.status_flags[0] : "";
    const tempStr = dev.temperature_celsius != null ? `${dev.temperature_celsius.toFixed(1)}°C` : "--";
    const rhStr = dev.humidity_percent != null ? `${Math.round(dev.humidity_percent)}%` : "--";
    const minStr = dev.forecast_12h_min != null ? `${dev.forecast_12h_min.toFixed(1)}°C` : "--";
    const lookahead = dev.forecast_lookahead_hours ?? 12;

    strip.style.display = "flex";
    strip.innerHTML = `
        <div class="outdoor-title">
            <span class="status-dot ${dev.is_online ? "dot-success" : "dot-danger"}"></span>
            <span class="outdoor-name">${escapeHtml(dev.name || "Outdoor Weather")}</span>
            ${sourceFlag ? `<span class="outdoor-source">&middot; ${escapeHtml(sourceFlag)}</span>` : ""}
        </div>
        <div class="outdoor-metrics">
            <div class="outdoor-metric">
                <span class="outdoor-metric-label">Outdoor</span>
                <strong class="outdoor-metric-value">${tempStr}</strong>
            </div>
            <div class="outdoor-metric">
                <span class="outdoor-metric-label">Humidity</span>
                <strong class="outdoor-metric-value">${rhStr}</strong>
            </div>
            <div class="outdoor-metric">
                <span class="outdoor-metric-label">${lookahead}h Min</span>
                <strong class="outdoor-metric-value metric-primary">${minStr}</strong>
            </div>
        </div>
    `;
}

async function fetchConfig() {
    try {
        const res = await fetch("/api/config");
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        currentConfig = await res.json();
        populateConfigForm(currentConfig);
    } catch (err) {
        console.error("Failed to fetch config:", err);
        showToast("Failed to load settings.", "error");
    }
}

function onChartHover(e, safeId) {
    isHoveringChart = true;
    const meta = window.__roomCharts[safeId];
    if (!meta || !meta.points || meta.points.length < 2) return;
    const svg = document.getElementById("chart-svg-" + safeId);
    if (!svg) return;

    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const clientX = e.clientX ?? (e.touches && e.touches[0] ? e.touches[0].clientX : null);
    if (clientX == null) return;

    const relX = clientX - rect.left;
    const svgX = (relX / rect.width) * CHART_W;
    const clampedX = Math.max(CHART_PAD_LEFT, Math.min(CHART_W - CHART_PAD_RIGHT, svgX));
    const ratio = (clampedX - CHART_PAD_LEFT) / CHART_PLOT_W;
    const targetTs = meta.minTs + ratio * meta.spanTs;

    let idx = 0;
    let bestDiff = Infinity;
    for (let i = 0; i < meta.points.length; i++) {
        const diff = Math.abs(meta.points[i].timestamp - targetTs);
        if (diff < bestDiff) {
            bestDiff = diff;
            idx = i;
        }
    }

    const pt = meta.points[idx];
    const snapX = CHART_PAD_LEFT + ((pt.timestamp - meta.minTs) / meta.spanTs) * CHART_PLOT_W;
    const snapXStr = snapX.toFixed(1);

    const curLine = document.getElementById("cursor-line-" + safeId);
    if (curLine) {
        curLine.setAttribute("x1", snapXStr);
        curLine.setAttribute("x2", snapXStr);
        curLine.setAttribute("visibility", "visible");
    }

    const setDot = (dotId, val, minV, maxV, bottom, height) => {
        const dot = document.getElementById(dotId);
        if (!dot) return;
        if (val == null) {
            dot.setAttribute("visibility", "hidden");
            return;
        }
        const clamped = Math.min(maxV, Math.max(minV, val));
        const y = bottom - ((clamped - minV) / (maxV - minV)) * height;
        dot.setAttribute("cx", snapXStr);
        dot.setAttribute("cy", y.toFixed(1));
        dot.setAttribute("visibility", "visible");
    };

    setDot("cursor-dot-rh-" + safeId, pt.indoor_rh_percent, meta.rhMin, meta.rhMax, T1_BOTTOM, T1_HEIGHT);
    setDot("cursor-dot-temp-" + safeId, pt.indoor_temp_c, meta.tMin, meta.tMax, T2_BOTTOM, T2_HEIGHT);
    setDot("cursor-dot-dp-" + safeId, pt.dew_point_c, meta.tMin, meta.tMax, T2_BOTTOM, T2_HEIGHT);

    updateInspectBar(safeId, pt, false);
}

function onChartLeave(safeId) {
    isHoveringChart = false;
    const hideIds = [
        "cursor-line-" + safeId,
        "cursor-dot-rh-" + safeId,
        "cursor-dot-temp-" + safeId,
        "cursor-dot-dp-" + safeId,
    ];
    hideIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) el.setAttribute("visibility", "hidden");
    });

    const bar = document.getElementById("chart-inspect-" + safeId);
    if (bar) {
        bar.classList.remove("inspect-active");
        bar.innerHTML = RESTING_INSPECT_HTML;
    }
}

function renderPointStateTag(pt) {
    if (pt.is_defrost) {
        return `<span class="status-tag tag-purple"><span class="status-dot dot-purple"></span>Defrost</span>`;
    }
    if (pt.is_on != null) {
        return `<span class="status-tag ${pt.is_on ? "tag-primary" : ""}"><span class="status-dot ${pt.is_on ? "dot-primary" : "dot-muted"}"></span>${pt.is_on ? "Running" : "Standby"}</span>`;
    }
    return "";
}

function renderInspectContent(pt) {
    const timeStr = formatAxisTime(pt.timestamp);
    const tStr = pt.indoor_temp_c != null ? `${pt.indoor_temp_c.toFixed(1)}°C` : "--";
    const rhStr = pt.indoor_rh_percent != null ? `${Math.round(pt.indoor_rh_percent)}%` : "--";
    const dpStr = pt.dew_point_c != null ? `${pt.dew_point_c.toFixed(1)}°C` : "--";
    const safeStr = pt.safe_dew_point_c != null ? `${pt.safe_dew_point_c.toFixed(1)}°C` : "--";

    return `
        <span class="inspect-metrics">
            <strong>${timeStr}</strong>
            <span class="inspect-sep">&middot;</span>
            <span class="val-temp">${tStr}</span>
            <span class="inspect-sep">&middot;</span>
            <span class="val-rh">${rhStr} RH</span>
            <span class="inspect-sep">&middot;</span>
            <span>Dew <span class="val-dew">${dpStr}</span></span>
            <span class="inspect-sep">&middot;</span>
            <span>Limit <span class="val-limit">${safeStr}</span></span>
        </span>
        ${renderPointStateTag(pt)}
    `;
}

function updateInspectBar(safeId, pt) {
    const bar = document.getElementById("chart-inspect-" + safeId);
    if (!bar || !pt) return;
    bar.classList.add("inspect-active");
    bar.innerHTML = renderInspectContent(pt);
}

function renderSafetyTag(psycho) {
    if (!psycho || psycho.dew_point_c == null || psycho.safe_dew_point_c == null) {
        return "";
    }
    const margin = psycho.safe_dew_point_c - psycho.dew_point_c;
    if (margin < 0) {
        return `<span class="status-tag tag-danger"><span class="status-dot dot-danger"></span>Condensation risk (${margin.toFixed(1)}°C)</span>`;
    }
    if (margin < 1.0) {
        return `<span class="status-tag tag-warning"><span class="status-dot dot-warning"></span>Tight margin (+${margin.toFixed(1)}°C)</span>`;
    }
    return `<span class="status-tag tag-success"><span class="status-dot dot-success"></span>Safe (+${margin.toFixed(1)}°C)</span>`;
}

function renderRooms(state) {
    const grid = document.getElementById("rooms-grid");
    const workspace = document.getElementById("dashboard-workspace");
    if (!grid || !state || !state.rooms) return;

    const indoorEntries = Object.entries(state.rooms)
        .filter(([room]) => room !== "outdoor")
        .sort(([roomA, devsA], [roomB, devsB]) => {
            const hasDehumA = devsA.some(d => d.category === "dehumidifier");
            const hasDehumB = devsB.some(d => d.category === "dehumidifier");
            if (hasDehumA !== hasDehumB) return hasDehumA ? -1 : 1;
            return roomA.localeCompare(roomB);
        });

    const dehumRoomCount = indoorEntries.filter(
        ([, devs]) => devs.some(d => d.category === "dehumidifier")
    ).length;
    const isBalancedPair = indoorEntries.length === 2 && dehumRoomCount === 1;
    if (workspace) {
        workspace.classList.toggle("workspace-balanced", isBalancedPair);
    }

    grid.innerHTML = "";
    if (!indoorEntries.length) {
        grid.innerHTML = `<div class="muted-placeholder">No indoor rooms configured.</div>`;
        return;
    }

    for (const [room, devices] of indoorEntries) {
        const hasDehum = devices.some(d => d.category === "dehumidifier");
        const climateSensorCount = devices.filter(
            d => d.category !== "dehumidifier" && (d.temperature_celsius != null || d.humidity_percent != null)
        ).length;
        const psycho = state.psychrometrics && state.psychrometrics[room];
        const card = document.createElement("article");
        card.className = "card" + (isBalancedPair ? (hasDehum ? " room-primary" : " room-secondary") : "");

        const safetyTag = renderSafetyTag(psycho);
        const exclusionTag = (psycho && psycho.is_excluded)
            ? `<span class="status-tag tag-danger"><span class="status-dot dot-danger"></span>Excluded (${escapeHtml(psycho.exclusion_label || "Active")})</span>`
            : "";

        const headerHtml = `
            <div class="card-header">
                <h2 class="room-title">${escapeHtml(formatRoomName(room))}</h2>
                <div class="header-badges">${safetyTag}${exclusionTag}</div>
            </div>
        `;

        let climateBandHtml = "";
        if (psycho) {
            const tempVal = psycho.indoor_temp_c != null ? psycho.indoor_temp_c.toFixed(1) : "--";
            const rhVal = psycho.indoor_rh_percent != null ? String(Math.round(psycho.indoor_rh_percent)) : "--";
            const dpStr = psycho.dew_point_c != null ? `${psycho.dew_point_c.toFixed(1)}°C` : "--";
            const limitStr = psycho.safe_dew_point_c != null ? `${psycho.safe_dew_point_c.toFixed(1)}°C` : "--";
            const rawSafeStr = psycho.raw_safe_rh_percent != null ? `${psycho.raw_safe_rh_percent.toFixed(1)}%` : "--";
            const targetSub = (hasDehum && psycho.safe_target_rh) ? `Target ${psycho.safe_target_rh}%` : "";

            let autoLineHtml = "";
            if (hasDehum && psycho.turn_on_threshold_rh != null && psycho.turn_off_threshold_rh != null) {
                const cooldownHtml = (psycho.cooldown_remaining_seconds && psycho.cooldown_remaining_seconds > 1)
                    ? `<span class="status-tag tag-warning"><span class="status-dot dot-warning"></span>Cooldown ${formatDuration(psycho.cooldown_remaining_seconds)}</span>`
                    : "";
                autoLineHtml = `
                    <div class="auto-power-line">
                        <span>Auto power &middot; ON &ge; <strong>${psycho.turn_on_threshold_rh.toFixed(1)}%</strong> &middot; OFF &le; <strong>${psycho.turn_off_threshold_rh.toFixed(1)}%</strong></span>
                        ${cooldownHtml}
                    </div>
                `;
            }

            climateBandHtml = `
                <div class="climate-band">
                    <div class="hero-readings">
                        <div class="hero-stat">
                            <div class="hero-val-row">
                                <span class="hero-num">${tempVal}</span><span class="hero-unit">&deg;C</span>
                            </div>
                            <span class="hero-label">Temperature</span>
                        </div>
                        <div class="hero-stat">
                            <div class="hero-val-row">
                                <span class="hero-num hero-rh">${rhVal}</span><span class="hero-unit hero-rh">%</span>
                            </div>
                            <span class="hero-label">Humidity</span>
                        </div>
                    </div>
                    <div class="psycho-strip">
                        <div class="psycho-cell">
                            <div class="psycho-label">Dew point</div>
                            <div class="psycho-value val-dew">${dpStr}</div>
                        </div>
                        <div class="psycho-cell">
                            <div class="psycho-label">Window limit</div>
                            <div class="psycho-value val-limit">${limitStr}</div>
                        </div>
                        <div class="psycho-cell">
                            <div class="psycho-label">Safe max RH</div>
                            <div class="psycho-value">${rawSafeStr}</div>
                            ${targetSub ? `<div class="psycho-sub">${targetSub}</div>` : ""}
                        </div>
                    </div>
                    ${autoLineHtml}
                </div>
            `;
        }

        const chartHtml = renderRoomChart(room, roomHistory[room] || []);

        let devicesHtml = `<div class="hardware-band">`;
        for (const dev of devices) {
            devicesHtml += renderDeviceCard(dev, climateSensorCount);
        }
        devicesHtml += `</div>`;

        card.innerHTML = headerHtml + climateBandHtml + chartHtml + devicesHtml;
        grid.appendChild(card);
    }

    grid.querySelectorAll("svg[data-chart-id]").forEach(svg => {
        const safeId = svg.dataset.chartId;
        svg.addEventListener("mousemove", e => onChartHover(e, safeId));
        svg.addEventListener("mouseleave", () => onChartLeave(safeId));
        svg.addEventListener("touchstart", e => {
            if (e.touches && e.touches.length) onChartHover(e.touches[0], safeId);
        }, { passive: true });
        svg.addEventListener("touchmove", e => {
            if (e.touches && e.touches.length) onChartHover(e.touches[0], safeId);
        }, { passive: true });
        svg.addEventListener("touchend", () => onChartLeave(safeId));
    });
}

function renderRoomChart(room, points) {
    const safeId = room.replace(/[^a-zA-Z0-9_-]/g, "_");
    const tfLabel = TIMEFRAME_LABELS[selectedHistoryHours] || `${selectedHistoryHours}h`;

    if (!points || points.length === 0) {
        window.__roomCharts[safeId] = { points: [] };
        return `
            <div class="chart-band">
                <div class="chart-header">
                    <span class="chart-title">${tfLabel} climate &amp; condensation</span>
                </div>
                <div class="chart-hint">
                    Gathering telemetry. Periodic sensor snapshots are recorded every cycle and trend lines will appear shortly.
                </div>
            </div>
        `;
    }

    if (points.length === 1) {
        const pt = points[0];
        window.__roomCharts[safeId] = { points };
        return `
            <div class="chart-band">
                <div class="chart-header">
                    <span class="chart-title">${tfLabel} climate &amp; condensation (1 pt)</span>
                </div>
                <div class="chart-inspect-bar inspect-active" id="chart-inspect-${safeId}">
                    ${renderInspectContent(pt)}
                </div>
            </div>
        `;
    }

    const rhVals = points.map(p => p.indoor_rh_percent).filter(v => v != null);
    const rhMinRaw = rhVals.length ? Math.min(...rhVals) : 40;
    const rhMaxRaw = rhVals.length ? Math.max(...rhVals) : 60;
    const rhMin = Math.max(20, Math.floor((rhMinRaw - 3) / 5) * 5);
    let rhMax = Math.min(95, Math.ceil((rhMaxRaw + 3) / 5) * 5);
    if (rhMax - rhMin < 15) rhMax = rhMin + 15;
    const rhMid = Math.round((rhMin + rhMax) / 2);

    const minTs = points[0].timestamp;
    const maxTs = points[points.length - 1].timestamp;
    const spanTs = Math.max(1, maxTs - minTs);
    const xFor = i => CHART_PAD_LEFT + ((points[i].timestamp - minTs) / spanTs) * CHART_PLOT_W;
    const yRh = v => T1_BOTTOM - ((Math.min(rhMax, Math.max(rhMin, v)) - rhMin) / (rhMax - rhMin)) * T1_HEIGHT;

    const tVals = [];
    points.forEach(p => {
        if (p.indoor_temp_c != null) tVals.push(p.indoor_temp_c);
        if (p.dew_point_c != null) tVals.push(p.dew_point_c);
        if (p.safe_dew_point_c != null) tVals.push(p.safe_dew_point_c);
    });
    const tMinRaw = tVals.length ? Math.min(...tVals) : 10;
    const tMaxRaw = tVals.length ? Math.max(...tVals) : 25;
    const tMin = Math.floor(tMinRaw - 1);
    let tMax = Math.ceil(tMaxRaw + 1);
    if (tMax - tMin < 4) tMax = tMin + 4;
    const tMid = Math.round((tMin + tMax) / 2);
    const yTemp = v => T2_BOTTOM - ((Math.min(tMax, Math.max(tMin, v)) - tMin) / (tMax - tMin)) * T2_HEIGHT;

    window.__roomCharts[safeId] = { points, minTs, spanTs, rhMin, rhMax, tMin, tMax };

    const polyCoords = (getter, yFn) => points
        .map((p, i) => {
            const v = getter(p);
            return v != null ? [xFor(i), yFn(v)] : null;
        })
        .filter(Boolean);
    const fmtCoords = coords => coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");

    const rhCoords = polyCoords(p => p.indoor_rh_percent, yRh);
    const rhLine = fmtCoords(rhCoords);
    const tempLine = fmtCoords(polyCoords(p => p.indoor_temp_c, yTemp));
    const dpLine = fmtCoords(polyCoords(p => p.dew_point_c, yTemp));
    const safeDpLine = fmtCoords(polyCoords(p => p.safe_dew_point_c, yTemp));

    let rhArea = "";
    if (rhCoords.length > 0) {
        const firstRhX = rhCoords[0][0].toFixed(1);
        const lastRhX = rhCoords[rhCoords.length - 1][0].toFixed(1);
        rhArea = `<polygon points="${firstRhX},${T1_BOTTOM} ${rhLine} ${lastRhX},${T1_BOTTOM}" fill="url(#rhGrad-${safeId})" />`;
    }

    let onBars = "";
    let hasPowerData = false;
    let hasDefrostData = false;
    const maxRight = CHART_W - CHART_PAD_RIGHT;
    points.forEach((p, i) => {
        if (!p.is_defrost && !p.is_on) return;
        let x0 = Math.max(CHART_PAD_LEFT, Math.min(maxRight, xFor(i)));
        let w;
        if (i < points.length - 1) {
            const x1 = Math.max(x0, Math.min(maxRight, xFor(i + 1)));
            w = Math.min(Math.max(1.5, x1 - x0), maxRight - x0);
        } else {
            w = 1.5;
            x0 = Math.max(CHART_PAD_LEFT, maxRight - w);
        }
        if (w <= 0) return;
        if (p.is_defrost) {
            hasPowerData = true;
            hasDefrostData = true;
            onBars += `<rect x="${x0.toFixed(1)}" y="${T1_TOP}" width="${w.toFixed(1)}" height="${T1_HEIGHT}" fill="var(--chart-defrost-fill)" />`;
        } else if (p.is_on) {
            hasPowerData = true;
            onBars += `<rect x="${x0.toFixed(1)}" y="${T1_TOP}" width="${w.toFixed(1)}" height="${T1_HEIGHT}" fill="var(--chart-on-fill)" />`;
        }
    });

    let riskAreas = "";
    let hasRiskData = false;
    let segStart = -1;
    const flushRiskSegment = (startIdx, endIdx) => {
        if (startIdx < 0 || endIdx < startIdx) return;
        hasRiskData = true;
        if (startIdx === endIdx) {
            const x = xFor(startIdx);
            const yTop = yTemp(points[startIdx].dew_point_c);
            const yBot = yTemp(points[startIdx].safe_dew_point_c);
            const h = Math.max(2, yBot - yTop);
            riskAreas += `<rect x="${Math.max(CHART_PAD_LEFT, x - 1.5).toFixed(1)}" y="${yTop.toFixed(1)}" width="3" height="${h.toFixed(1)}" fill="var(--chart-risk-fill)" />`;
            return;
        }
        const topPts = [];
        const botPts = [];
        for (let k = startIdx; k <= endIdx; k++) {
            const x = xFor(k).toFixed(1);
            topPts.push(`${x},${yTemp(points[k].dew_point_c).toFixed(1)}`);
            botPts.push(`${x},${yTemp(points[k].safe_dew_point_c).toFixed(1)}`);
        }
        botPts.reverse();
        riskAreas += `<polygon points="${topPts.join(" ")} ${botPts.join(" ")}" fill="var(--chart-risk-fill)" />`;
    };
    points.forEach((p, i) => {
        const isRisk = p.dew_point_c != null && p.safe_dew_point_c != null && p.dew_point_c > p.safe_dew_point_c;
        if (isRisk && segStart < 0) {
            segStart = i;
        } else if (!isRisk && segStart >= 0) {
            flushRiskSegment(segStart, i - 1);
            segStart = -1;
        }
    });
    if (segStart >= 0) {
        flushRiskSegment(segStart, points.length - 1);
    }

    let targetRhLine = "";
    let hasTargetRh = false;
    const lastTarget = points.findLast
        ? points.findLast(p => p.target_rh != null)?.target_rh
        : points.slice().reverse().find(p => p.target_rh != null)?.target_rh;
    if (lastTarget != null && lastTarget >= rhMin && lastTarget <= rhMax) {
        hasTargetRh = true;
        const targetY = yRh(lastTarget).toFixed(1);
        targetRhLine = `<line x1="${CHART_PAD_LEFT}" y1="${targetY}" x2="${CHART_W - CHART_PAD_RIGHT}" y2="${targetY}" stroke="var(--success)" stroke-width="1.2" stroke-dasharray="3,3" opacity="0.85" />`;
    }

    const xTickFracs = [0, 0.25, 0.5, 0.75];
    const xTicksSvg = xTickFracs.map((f, idx) => {
        const anchor = idx === 0 ? "start" : "middle";
        const xPos = (CHART_PAD_LEFT + CHART_PLOT_W * f).toFixed(1);
        return `<text x="${xPos}" y="${CHART_H - 4}" fill="var(--chart-axis)" font-size="8.5" text-anchor="${anchor}">${formatAxisTime(minTs + spanTs * f)}</text>`;
    }).join("") + `<text x="${CHART_W - CHART_PAD_RIGHT}" y="${CHART_H - 4}" fill="var(--chart-axis)" font-size="8.5" text-anchor="end">Now</text>`;

    return `
        <div class="chart-band">
            <div class="chart-header">
                <span class="chart-title">${tfLabel} climate &amp; condensation</span>
                <div class="chart-inspect-bar" id="chart-inspect-${safeId}">
                    ${RESTING_INSPECT_HTML}
                </div>
            </div>

            <svg id="chart-svg-${safeId}" class="chart-svg" data-chart-id="${safeId}" viewBox="0 0 ${CHART_W} ${CHART_H}">
                <defs>
                    <linearGradient id="rhGrad-${safeId}" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stop-color="var(--primary)" stop-opacity="0.18"/>
                        <stop offset="100%" stop-color="var(--primary)" stop-opacity="0.0"/>
                    </linearGradient>
                </defs>

                <text x="${CHART_PAD_LEFT}" y="11" fill="var(--chart-axis)" font-size="8.5" font-weight="600" letter-spacing="0.04em">HUMIDITY (%)</text>
                <line x1="${CHART_PAD_LEFT}" y1="${T1_TOP}" x2="${CHART_W - CHART_PAD_RIGHT}" y2="${T1_TOP}" stroke="var(--chart-grid-light)" stroke-dasharray="2,2" />
                <text x="${CHART_PAD_LEFT - 5}" y="${T1_TOP + 3}" fill="var(--chart-axis)" font-size="8.5" text-anchor="end">${rhMax}%</text>

                <line x1="${CHART_PAD_LEFT}" y1="${T1_TOP + T1_HEIGHT / 2}" x2="${CHART_W - CHART_PAD_RIGHT}" y2="${T1_TOP + T1_HEIGHT / 2}" stroke="var(--chart-grid-light)" stroke-dasharray="2,2" />
                <text x="${CHART_PAD_LEFT - 5}" y="${T1_TOP + T1_HEIGHT / 2 + 3}" fill="var(--chart-axis)" font-size="8.5" text-anchor="end">${rhMid}%</text>

                <line x1="${CHART_PAD_LEFT}" y1="${T1_BOTTOM}" x2="${CHART_W - CHART_PAD_RIGHT}" y2="${T1_BOTTOM}" stroke="var(--chart-grid)" />
                <text x="${CHART_PAD_LEFT - 5}" y="${T1_BOTTOM + 3}" fill="var(--chart-axis)" font-size="8.5" text-anchor="end">${rhMin}%</text>

                ${onBars}
                ${rhArea}
                ${targetRhLine}
                ${rhLine ? `<polyline fill="none" stroke="var(--primary)" stroke-width="1.8" stroke-linejoin="round" points="${rhLine}" />` : ""}

                <text x="${CHART_PAD_LEFT}" y="93" fill="var(--chart-axis)" font-size="8.5" font-weight="600" letter-spacing="0.04em">TEMPERATURE &amp; DEW POINT (&deg;C)</text>
                <line x1="${CHART_PAD_LEFT}" y1="${T2_TOP}" x2="${CHART_W - CHART_PAD_RIGHT}" y2="${T2_TOP}" stroke="var(--chart-grid-light)" stroke-dasharray="2,2" />
                <text x="${CHART_PAD_LEFT - 5}" y="${T2_TOP + 3}" fill="var(--chart-axis)" font-size="8.5" text-anchor="end">${tMax}°</text>

                <line x1="${CHART_PAD_LEFT}" y1="${T2_TOP + T2_HEIGHT / 2}" x2="${CHART_W - CHART_PAD_RIGHT}" y2="${T2_TOP + T2_HEIGHT / 2}" stroke="var(--chart-grid-light)" stroke-dasharray="2,2" />
                <text x="${CHART_PAD_LEFT - 5}" y="${T2_TOP + T2_HEIGHT / 2 + 3}" fill="var(--chart-axis)" font-size="8.5" text-anchor="end">${tMid}°</text>

                <line x1="${CHART_PAD_LEFT}" y1="${T2_BOTTOM}" x2="${CHART_W - CHART_PAD_RIGHT}" y2="${T2_BOTTOM}" stroke="var(--chart-grid)" />
                <text x="${CHART_PAD_LEFT - 5}" y="${T2_BOTTOM + 3}" fill="var(--chart-axis)" font-size="8.5" text-anchor="end">${tMin}°</text>

                ${riskAreas}
                ${safeDpLine ? `<polyline fill="none" stroke="var(--warning)" stroke-width="1.4" stroke-dasharray="3,3" points="${safeDpLine}" />` : ""}
                ${dpLine ? `<polyline fill="none" stroke="var(--dew)" stroke-width="1.8" stroke-linejoin="round" points="${dpLine}" />` : ""}
                ${tempLine ? `<polyline fill="none" stroke="var(--temp)" stroke-width="1.7" stroke-linejoin="round" points="${tempLine}" />` : ""}

                ${xTicksSvg}

                <line id="cursor-line-${safeId}" x1="0" y1="${T1_TOP}" x2="0" y2="${T2_BOTTOM}" stroke="var(--chart-cursor)" stroke-width="1" stroke-dasharray="2,2" visibility="hidden" />
                <circle id="cursor-dot-rh-${safeId}" cx="0" cy="0" r="3.2" fill="var(--primary)" stroke="var(--surface)" stroke-width="1.2" visibility="hidden" />
                <circle id="cursor-dot-temp-${safeId}" cx="0" cy="0" r="3.2" fill="var(--temp)" stroke="var(--surface)" stroke-width="1.2" visibility="hidden" />
                <circle id="cursor-dot-dp-${safeId}" cx="0" cy="0" r="3.2" fill="var(--dew)" stroke="var(--surface)" stroke-width="1.2" visibility="hidden" />
            </svg>

            <div class="chart-legend">
                <span class="chart-legend-item"><span class="swatch swatch-line" style="background: var(--primary);"></span>RH</span>
                ${hasTargetRh ? `<span class="chart-legend-item"><span class="swatch swatch-dashed" style="color: var(--success);"></span>Target</span>` : ""}
                <span class="chart-legend-item"><span class="swatch swatch-line" style="background: var(--temp);"></span>Temp</span>
                <span class="chart-legend-item"><span class="swatch swatch-line" style="background: var(--dew);"></span>Dew pt</span>
                <span class="chart-legend-item"><span class="swatch swatch-dashed" style="color: var(--warning);"></span>Limit</span>
                ${hasPowerData ? `<span class="chart-legend-item"><span class="swatch swatch-fill" style="background: var(--chart-on-fill); border: 1px solid var(--primary);"></span>ON</span>` : ""}
                ${hasDefrostData ? `<span class="chart-legend-item"><span class="swatch swatch-fill" style="background: var(--chart-defrost-fill); border: 1px solid var(--purple);"></span>Defrost</span>` : ""}
                ${hasRiskData ? `<span class="chart-legend-item"><span class="swatch swatch-fill" style="background: var(--chart-risk-fill); border: 1px solid var(--danger);"></span>Risk</span>` : ""}
            </div>
        </div>
    `;
}

function renderDeviceCard(dev, roomClimateSensorCount = 1) {
    const isDehum = dev.category === "dehumidifier";
    const isOnline = dev.is_online;
    const safeDevId = escapeHtml(dev.id);
    const isSleep = dev.current_mode === "sleep";

    if (!isDehum) {
        const readouts = [];
        if (roomClimateSensorCount > 1) {
            if (dev.temperature_celsius != null) readouts.push(`${dev.temperature_celsius.toFixed(1)}°C`);
            if (dev.humidity_percent != null) readouts.push(`${Math.round(dev.humidity_percent)}% RH`);
        }
        if (dev.battery_percent != null) readouts.push(`${dev.battery_percent}% batt`);
        readouts.push(isOnline ? "Online" : "Offline");

        return `
            <div class="sensor-row">
                <span class="sensor-identity">
                    <span class="status-dot ${isOnline ? "dot-success" : "dot-danger"}"></span>
                    <span>${escapeHtml(dev.name)}</span>
                </span>
                <span class="sensor-readouts">${readouts.join(" &middot; ")}</span>
            </div>
        `;
    }

    const isOn = dev.is_on;
    const isHeld = dev.is_overridden;
    const holdMins = dev.override_remaining_seconds ? Math.max(1, Math.ceil(dev.override_remaining_seconds / 60)) : 0;
    const minRh = dev.humidity_range ? dev.humidity_range[0] : 35;
    const maxRh = dev.humidity_range ? dev.humidity_range[1] : 70;
    const stepRh = dev.humidity_step ?? 5;
    const targetRh = dev.target_humidity_percent ?? 55;
    const sliderDisabled = isSleep ? "disabled" : "";
    const decDisabled = (isSleep || targetRh <= minRh) ? "disabled" : "";
    const incDisabled = (isSleep || targetRh >= maxRh) ? "disabled" : "";

    let flagsHtml = "";
    if (dev.is_tank_full) {
        flagsHtml += `<span class="status-tag tag-danger"><span class="status-dot dot-danger"></span>Tank full</span>`;
    }
    if (isHeld) {
        flagsHtml += `<span class="status-tag tag-warning"><span class="status-dot dot-warning"></span>Hold ${holdMins}m</span>`;
    }
    if (dev.status_flags && dev.status_flags.length) {
        const flagsText = dev.status_flags.join(", ");
        const isDefrost = dev.status_flags.includes("defrost");
        flagsHtml += `<span class="status-tag ${isDefrost ? "tag-purple" : ""}"><span class="status-dot ${isDefrost ? "dot-purple" : "dot-muted"}"></span>${escapeHtml(flagsText)}</span>`;
    }

    const builtinNote = dev.humidity_percent != null
        ? `<div class="builtin-sensor-note">Unit sensor: ${Math.round(dev.humidity_percent)}%${isSleep ? " (paused in sleep)" : ""}</div>`
        : "";

    let filterHtml = "";
    if (dev.filter_life) {
        const fl = dev.filter_life;
        const remPct = Math.max(0, Math.min(100, Math.round(fl.remaining_percent ?? 100)));
        const daysLeft = Math.max(0, Math.round(fl.estimated_days_left ?? 0));
        const tone = fl.status === "replace" ? "filter-danger" : (fl.status === "due_soon" ? "filter-warn" : "filter-good");
        const paceLabel = fl.limiting_factor === "usage" ? "usage pace" : "guideline";
        const isConfirming = pendingFilterResetDevId === dev.id;

        filterHtml = `
            <div class="control-row filter-row">
                <div class="filter-head">
                    <div class="filter-title-wrap">
                        <span class="control-label">HEPA filter</span>
                        <span class="filter-pct ${tone}">${remPct}% left</span>
                        <span class="filter-eta">&middot; ~${daysLeft}d (${paceLabel})</span>
                    </div>
                    <div class="filter-actions">
                        ${isConfirming ? `
                            <span class="filter-confirm-prompt">Reset filter?</span>
                            <button type="button" class="btn-danger btn-sm" data-device-id="${safeDevId}" data-action="confirm_reset_filter">Confirm</button>
                            <button type="button" class="btn-secondary btn-sm" data-device-id="${safeDevId}" data-action="cancel_reset_filter">Cancel</button>
                        ` : `
                            <button type="button" class="btn-secondary btn-sm" data-device-id="${safeDevId}" data-action="prompt_reset_filter">Reset</button>
                        `}
                    </div>
                </div>
                <div class="filter-bar-track" role="progressbar" aria-valuenow="${remPct}" aria-valuemin="0" aria-valuemax="100">
                    <div class="filter-bar-fill ${tone}" style="width: ${remPct}%;"></div>
                </div>
                <div class="filter-meta">
                    <span>${Number(fl.runtime_hours || 0).toFixed(1)}h / ${fl.rated_runtime_hours}h runtime</span>
                    <span>&middot;</span>
                    <span>${Math.round(fl.days_elapsed || 0)}d / ${fl.max_days}d guideline</span>
                </div>
            </div>
        `;
    }

    const isConfirmingPower = pendingPowerToggle && pendingPowerToggle.devId === dev.id;
    const targetPowerAction = isOn ? "turn_off" : "turn_on";

    return `
        <div class="dehum-panel">
            <div class="dehum-header">
                <div class="dehum-identity">
                    <div class="dehum-name-row">
                        <span class="status-dot ${isOnline ? "dot-success" : "dot-danger"}"></span>
                        <span>${escapeHtml(dev.name)}</span>
                        ${!isOnline ? `<span class="status-tag tag-danger">Offline</span>` : ""}
                    </div>
                    ${builtinNote}
                </div>
                <div class="dehum-flags">${flagsHtml}</div>
            </div>

            <div class="control-group">
                <div class="control-row">
                    <span class="control-label">Power</span>
                    ${isConfirmingPower ? `
                        <div class="power-confirm-actions">
                            <span class="power-confirm-prompt">${isOn ? "Turn OFF?" : "Turn ON?"}</span>
                            <button type="button" class="btn-sm ${isOn ? "btn-danger" : "btn-primary"}" data-device-id="${safeDevId}" data-action="confirm_power_toggle" data-target-action="${targetPowerAction}">Confirm</button>
                            <button type="button" class="btn-secondary btn-sm" data-device-id="${safeDevId}" data-action="cancel_power_toggle">Cancel</button>
                        </div>
                    ` : `
                        <button type="button" class="btn-sm power-toggle ${isOn ? "btn-primary" : "btn-secondary"}" data-device-id="${safeDevId}" data-action="prompt_power_toggle" data-target-action="${targetPowerAction}">
                            <span class="status-dot ${isOn ? "dot-success" : "dot-muted"}" style="${isOn ? "background: currentColor;" : ""}"></span>
                            ${isOn ? "Running" : "Standby"}
                        </button>
                    `}
                </div>
                <div class="control-row control-row-mode">
                    <span class="control-label">Mode</span>
                    <div class="segmented-control">
                        ${(dev.supported_modes || ["manual", "sleep", "laundry", "purify"]).map(m => `
                            <button type="button" class="seg-btn ${dev.current_mode === m ? "active" : ""}" data-device-id="${safeDevId}" data-action="set_mode" data-mode="${escapeHtml(m)}">${escapeHtml(formatModeLabel(m))}</button>
                        `).join("")}
                    </div>
                </div>
                <div class="control-row control-row-slider">
                    <span class="control-label">Target RH</span>
                    <div class="range-slider">
                        <button type="button" class="btn-secondary btn-sm step-btn" data-device-id="${safeDevId}" data-action="step_target" data-delta="-${stepRh}" ${decDisabled} aria-label="Decrease target humidity by ${stepRh}%">&minus;</button>
                        <input type="range" data-device-id="${safeDevId}" data-action="set_target" min="${minRh}" max="${maxRh}" step="${stepRh}" value="${targetRh}" ${sliderDisabled}>
                        <button type="button" class="btn-secondary btn-sm step-btn" data-device-id="${safeDevId}" data-action="step_target" data-delta="${stepRh}" ${incDisabled} aria-label="Increase target humidity by ${stepRh}%">+</button>
                        <span class="slider-value">${targetRh}%</span>
                        ${isSleep ? `<span class="locked-note">(locked in sleep)</span>` : ""}
                    </div>
                </div>
                <div class="control-row control-row-hold">
                    <span class="control-label">Manual hold</span>
                    <div class="segmented-control">
                        <button type="button" class="seg-btn" data-device-id="${safeDevId}" data-action="set_override" data-minutes="30">30m</button>
                        <button type="button" class="seg-btn" data-device-id="${safeDevId}" data-action="set_override" data-minutes="60">1h</button>
                        <button type="button" class="seg-btn" data-device-id="${safeDevId}" data-action="set_override" data-minutes="120">2h</button>
                        <button type="button" class="seg-btn" data-device-id="${safeDevId}" data-action="set_override" data-minutes="240">4h</button>
                        ${isHeld ? `<button type="button" class="seg-btn active" data-device-id="${safeDevId}" data-action="clear_override">Resume</button>` : ""}
                    </div>
                </div>
                ${filterHtml}
            </div>
        </div>
    `;
}

function formatLogLine(line) {
    const escaped = escapeHtml(line);
    return escaped.replace(/\[([^\]]+)\]/g, (_, inner) => {
        if (inner.startsWith("ACTION:")) {
            return `<span class="log-tag-action">[${inner}]</span>`;
        }
        if (inner.startsWith("ERROR:") || inner === "CONDENSATION RISK ACTIVE") {
            return `<span class="log-tag-err">[${inner}]</span>`;
        }
        if (inner.startsWith("EXCLUDED:") || inner.startsWith("MANUAL HOLD:") || inner.startsWith("turn-")) {
            return `<span class="log-tag-warn">[${inner}]</span>`;
        }
        return `[${inner}]`;
    });
}

function renderLogs(state) {
    const consoleEl = document.getElementById("log-console");
    if (!consoleEl) return;
    if (!state.last_evaluation_logs || !state.last_evaluation_logs.length) {
        consoleEl.innerHTML = `<div class="log-line">No evaluation events logged yet.</div>`;
    } else {
        consoleEl.innerHTML = state.last_evaluation_logs.map(l => `<div class="log-line">${formatLogLine(l)}</div>`).join("");
    }
    if (state.last_evaluation_time) {
        const d = new Date(state.last_evaluation_time * 1000);
        document.getElementById("last-eval-time").textContent = "Updated " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
    }
}

function renderWeekdayCheckboxes(containerId, inputName, selectedDays) {
    const container = document.getElementById(containerId);
    if (!container) return;
    const active = new Set((selectedDays || []).map(d => d.toLowerCase()));
    container.innerHTML = WEEKDAYS.map(day => `
        <label class="day-check">
            <input type="checkbox" name="${inputName}" value="${day}" ${active.has(day) ? "checked" : ""}>
            ${DAY_LABELS[day]}
        </label>
    `).join("");
}

function populateConfigForm(cfg) {
    if (!cfg) return;
    const c = cfg.condensation || {};
    document.getElementById("cfg-cond-enabled").checked = c.enabled !== false;
    document.getElementById("cfg-auto-power").checked = c.auto_power !== false;
    document.getElementById("cfg-min-rh").value = c.min_target_rh ?? 40;
    document.getElementById("cfg-max-rh").value = c.max_target_rh ?? 60;
    document.getElementById("cfg-on-offset").value = c.turn_on_offset_rh ?? 2.0;
    document.getElementById("cfg-off-offset").value = c.turn_off_offset_rh ?? 2.0;
    document.getElementById("cfg-rh-deadband").value = c.rh_deadband ?? 5;
    document.getElementById("cfg-min-cycle").value = c.min_cycle_seconds ?? 600;
    document.getElementById("cfg-lookahead").value = c.lookahead_hours ?? 12;
    document.getElementById("cfg-glazing").value = c.glazing || "double";
    document.getElementById("cfg-safety-margin").value = c.safety_margin_c ?? 1.5;
    document.getElementById("cfg-fixed-dp").value = c.target_dew_point_c != null ? c.target_dew_point_c : "";
    document.getElementById("cfg-override-mins").value = c.manual_override_minutes ?? 120;

    const a = cfg.alerts || {};
    document.getElementById("cfg-alerts-enabled").checked = a.enabled !== false;
    document.getElementById("cfg-low-batt").value = a.low_battery_threshold_percent ?? 20;
    document.getElementById("cfg-webhook-url").value = a.webhook_url || "";

    const s = cfg.quiet_schedule || {};
    document.getElementById("cfg-sched-enabled").checked = s.enabled !== false;
    document.getElementById("cfg-start-time").value = (s.start_time || "23:00").slice(0, 5);
    document.getElementById("cfg-end-time").value = (s.end_time || "07:00").slice(0, 5);
    document.getElementById("cfg-night-mode").value = s.night_mode || "sleep";
    document.getElementById("cfg-day-mode").value = s.day_mode || "manual";

    renderWeekdayCheckboxes("night-days", "night-days", s.night_days || WEEKDAYS);
    renderWeekdayCheckboxes("all-day-sleep-days", "all-day-sleep", s.all_day_sleep_days || []);
    renderExclusionsTable(s.exclusion_windows || []);

    const loc = cfg.location || {};
    document.getElementById("cfg-loc-city").value = loc.city || "";
    document.getElementById("cfg-loc-lat").value = loc.latitude ?? 0;
    document.getElementById("cfg-loc-lon").value = loc.longitude ?? 0;
    document.getElementById("cfg-poll-interval").value = cfg.polling_interval_seconds ?? 60;
}

function buildExclusionRow(win) {
    const tr = document.createElement("tr");
    const activeDays = new Set((win.days || WEEKDAYS).map(d => d.toLowerCase()));
    const startVal = (win.start_time || "00:00").slice(0, 5);
    const endVal = (win.end_time || "07:00").slice(0, 5);
    const roomsVal = Array.isArray(win.rooms) ? win.rooms.join(", ") : "";

    tr.innerHTML = `
        <td data-label="Enabled"><input type="checkbox" class="ex-enabled" ${win.enabled ? "checked" : ""}></td>
        <td data-label="Label"><input type="text" class="ex-label" value="${escapeHtml(win.label || "")}"></td>
        <td data-label="Time">
            <span class="ex-time-pair">
                <input type="time" class="ex-start" value="${escapeHtml(startVal)}" required>
                <span>to</span>
                <input type="time" class="ex-end" value="${escapeHtml(endVal)}" required>
            </span>
        </td>
        <td data-label="Days">
            <div class="days-selector">
                ${WEEKDAYS.map(day => `
                    <label class="day-check" style="padding: 0.2rem 0.38rem; font-size: 0.7rem;">
                        <input type="checkbox" class="ex-day-${day}" ${activeDays.has(day) ? "checked" : ""}>${DAY_LABELS[day]}
                    </label>
                `).join("")}
            </div>
        </td>
        <td data-label="Room"><input type="text" class="ex-rooms" value="${escapeHtml(roomsVal)}" placeholder="All rooms"></td>
        <td data-label="Action"><button type="button" class="btn-danger btn-sm btn-remove-exclusion">Remove</button></td>
    `;
    return tr;
}

function renderExclusionsTable(windows) {
    const tbody = document.getElementById("exclusions-body");
    if (!tbody) return;
    tbody.innerHTML = "";
    windows.forEach(win => tbody.appendChild(buildExclusionRow(win)));
}

function addExclusionRow() {
    const tbody = document.getElementById("exclusions-body");
    if (!tbody) return;
    tbody.appendChild(buildExclusionRow({
        enabled: true,
        label: "Night Silence",
        start_time: "00:00",
        end_time: "07:00",
        days: WEEKDAYS,
        rooms: ["bedroom"],
    }));
}

async function saveConfig(e) {
    e.preventDefault();
    const saveBtn = document.getElementById("btn-save-config");

    const nightDays = Array.from(document.querySelectorAll('input[name="night-days"]:checked')).map(c => c.value);
    const allDaySleepDays = Array.from(document.querySelectorAll('input[name="all-day-sleep"]:checked')).map(c => c.value);

    const exclusionRows = document.querySelectorAll("#exclusions-body tr");
    const exclusions = [];
    for (const tr of exclusionRows) {
        const days = WEEKDAYS.filter(day => tr.querySelector(`.ex-day-${day}`).checked);
        const startT = tr.querySelector(".ex-start").value.trim().slice(0, 5);
        const endT = tr.querySelector(".ex-end").value.trim().slice(0, 5);
        if (!startT || !endT) {
            showToast("Please set start and end times for all exclusion windows.", "error");
            return;
        }
        const roomsRaw = tr.querySelector(".ex-rooms").value.trim();
        exclusions.push({
            enabled: tr.querySelector(".ex-enabled").checked,
            label: tr.querySelector(".ex-label").value.trim() || "Exclusion",
            start_time: startT,
            end_time: endT,
            days: days,
            rooms: roomsRaw ? roomsRaw.split(",").map(r => r.trim()).filter(Boolean) : null,
        });
    }

    const minTargetRh = parseInt(document.getElementById("cfg-min-rh").value, 10);
    const maxTargetRh = parseInt(document.getElementById("cfg-max-rh").value, 10);
    const turnOnOffset = parseFloat(document.getElementById("cfg-on-offset").value);
    const turnOffOffset = parseFloat(document.getElementById("cfg-off-offset").value);
    const rhDeadband = parseInt(document.getElementById("cfg-rh-deadband").value, 10);
    const minCycleSec = parseInt(document.getElementById("cfg-min-cycle").value, 10);
    const lookaheadHrs = parseInt(document.getElementById("cfg-lookahead").value, 10);
    const safetyMarginC = parseFloat(document.getElementById("cfg-safety-margin").value);
    const overrideMins = parseInt(document.getElementById("cfg-override-mins").value, 10);
    const lowBattPct = parseInt(document.getElementById("cfg-low-batt").value, 10);
    const locLat = parseFloat(document.getElementById("cfg-loc-lat").value);
    const locLon = parseFloat(document.getElementById("cfg-loc-lon").value);
    const pollInterval = parseInt(document.getElementById("cfg-poll-interval").value, 10);

    const fixedDpRaw = document.getElementById("cfg-fixed-dp").value.trim();
    const fixedDp = fixedDpRaw === "" ? null : parseFloat(fixedDpRaw);
    if (fixedDpRaw !== "" && !Number.isFinite(fixedDp)) {
        showToast('Please enter a valid number for "Fixed Target Dew Point" or leave empty.', "error");
        return;
    }

    const startTime = document.getElementById("cfg-start-time").value.trim().slice(0, 5);
    const endTime = document.getElementById("cfg-end-time").value.trim().slice(0, 5);
    if (!startTime || !endTime) {
        showToast("Please specify valid Night Start and Night End times.", "error");
        return;
    }

    const numericFields = [
        ["Min Target RH", minTargetRh],
        ["Max Target RH", maxTargetRh],
        ["Turn-ON Offset RH", turnOnOffset],
        ["Turn-OFF Offset RH", turnOffOffset],
        ["RH Deadband", rhDeadband],
        ["Compressor Cooldown", minCycleSec],
        ["Forecast Lookahead", lookaheadHrs],
        ["Safety Margin", safetyMarginC],
        ["Manual Hold Duration", overrideMins],
        ["Low Battery Alert", lowBattPct],
        ["Latitude", locLat],
        ["Longitude", locLon],
        ["Polling Interval", pollInterval],
    ];
    for (const [label, val] of numericFields) {
        if (!Number.isFinite(val)) {
            showToast(`Please enter a valid number for "${label}".`, "error");
            return;
        }
    }

    const payload = {
        condensation: {
            enabled: document.getElementById("cfg-cond-enabled").checked,
            auto_power: document.getElementById("cfg-auto-power").checked,
            min_target_rh: minTargetRh,
            max_target_rh: maxTargetRh,
            turn_on_offset_rh: turnOnOffset,
            turn_off_offset_rh: turnOffOffset,
            rh_deadband: rhDeadband,
            min_cycle_seconds: minCycleSec,
            lookahead_hours: lookaheadHrs,
            glazing: document.getElementById("cfg-glazing").value,
            safety_margin_c: safetyMarginC,
            target_dew_point_c: fixedDp,
            manual_override_minutes: overrideMins,
        },
        alerts: {
            enabled: document.getElementById("cfg-alerts-enabled").checked,
            low_battery_threshold_percent: lowBattPct,
            webhook_url: document.getElementById("cfg-webhook-url").value.trim() || null,
        },
        quiet_schedule: {
            enabled: document.getElementById("cfg-sched-enabled").checked,
            start_time: startTime,
            end_time: endTime,
            night_mode: document.getElementById("cfg-night-mode").value,
            day_mode: document.getElementById("cfg-day-mode").value,
            night_days: nightDays,
            all_day_sleep_days: allDaySleepDays,
            exclusion_windows: exclusions,
        },
        location: {
            city: document.getElementById("cfg-loc-city").value.trim() || "Unknown",
            latitude: locLat,
            longitude: locLon,
        },
        polling_interval_seconds: pollInterval,
    };

    if (saveBtn) saveBtn.disabled = true;
    try {
        const res = await fetch("/api/config", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok) {
            showToast("Configuration saved and applied.", "success");
            await Promise.all([fetchState(), fetchConfig()]);
        } else {
            showToast("Failed to save config: " + (data.error || res.statusText), "error");
        }
    } catch (err) {
        showToast("Error connecting to server: " + err.message, "error");
    } finally {
        if (saveBtn) saveBtn.disabled = false;
    }
}

async function sendCommand(deviceId, action, params = {}, triggerEl = null) {
    const groupEl = triggerEl ? triggerEl.closest(".control-group") : null;
    const controls = groupEl ? Array.from(groupEl.querySelectorAll("button, input")) : [];
    controls.forEach(el => { el.disabled = true; });
    try {
        const res = await fetch(`/api/devices/${encodeURIComponent(deviceId)}/command`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action, ...params }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
            showToast(data.message || data.error || "Command failed.", "error");
        } else {
            showToast(data.message || "Command applied.", "success");
        }
        await fetchState();
    } catch (err) {
        console.error("Command error:", err);
        showToast("Command failed: " + err.message, "error");
    } finally {
        controls.forEach(el => { el.disabled = false; });
    }
}

async function triggerEvaluate(btn) {
    if (btn) btn.disabled = true;
    try {
        const res = await fetch("/api/evaluate", { method: "POST" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        showToast("Evaluation cycle completed.", "info");
        await fetchState();
    } catch (err) {
        console.error("Evaluation error:", err);
        showToast("Evaluation failed: " + err.message, "error");
    } finally {
        if (btn) btn.disabled = false;
    }
}

function initDashboard() {
    applyTheme(resolveInitialTheme());

    document.getElementById("btn-theme").addEventListener("click", toggleTheme);

    document.getElementById("btn-refresh").addEventListener("click", async e => {
        const btn = e.currentTarget;
        btn.disabled = true;
        try {
            await fetchState();
        } finally {
            btn.disabled = false;
        }
    });

    document.getElementById("btn-evaluate").addEventListener("click", e => {
        triggerEvaluate(e.currentTarget);
    });

    document.querySelectorAll(".tf-btn[data-hours]").forEach(btn => {
        btn.addEventListener("click", () => {
            const hrs = parseInt(btn.dataset.hours, 10);
            if (!Number.isFinite(hrs) || hrs === selectedHistoryHours) return;
            selectedHistoryHours = hrs;
            document.querySelectorAll(".tf-btn[data-hours]").forEach(b => b.classList.remove("active"));
            btn.classList.add("active");
            fetchState();
        });
    });

    const accHeader = document.getElementById("config-accordion-header");
    accHeader.addEventListener("click", () => toggleAccordion());
    accHeader.addEventListener("keydown", e => {
        if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            toggleAccordion();
        }
    });

    document.getElementById("btn-add-exclusion").addEventListener("click", addExclusionRow);
    document.getElementById("btn-reset-config").addEventListener("click", () => {
        fetchConfig();
        showToast("Settings form reset.", "info");
    });
    document.getElementById("exclusions-body").addEventListener("click", e => {
        const rmBtn = e.target.closest(".btn-remove-exclusion");
        if (rmBtn) {
            const tr = rmBtn.closest("tr");
            if (tr) tr.remove();
        }
    });
    document.getElementById("config-form").addEventListener("submit", saveConfig);

    const roomsGridEl = document.getElementById("rooms-grid");
    roomsGridEl.addEventListener("click", e => {
        const btn = e.target.closest("button[data-device-id][data-action]");
        if (!btn || btn.disabled) return;
        const devId = btn.dataset.deviceId;
        const action = btn.dataset.action;

        if (action === "prompt_power_toggle") {
            pendingPowerToggle = { devId, action: btn.dataset.targetAction };
            if (pendingPowerToggleTimer) clearTimeout(pendingPowerToggleTimer);
            pendingPowerToggleTimer = setTimeout(() => {
                pendingPowerToggle = null;
                pendingPowerToggleTimer = null;
                if (currentState) renderRooms(currentState);
            }, 8000);
            if (currentState) renderRooms(currentState);
            return;
        }
        if (action === "cancel_power_toggle") {
            pendingPowerToggle = null;
            if (pendingPowerToggleTimer) clearTimeout(pendingPowerToggleTimer);
            pendingPowerToggleTimer = null;
            if (currentState) renderRooms(currentState);
            return;
        }
        if (action === "confirm_power_toggle") {
            const targetAction = btn.dataset.targetAction;
            pendingPowerToggle = null;
            if (pendingPowerToggleTimer) clearTimeout(pendingPowerToggleTimer);
            pendingPowerToggleTimer = null;
            if (targetAction) {
                sendCommand(devId, targetAction, {}, btn);
            }
            return;
        }

        if (action === "prompt_reset_filter") {
            pendingFilterResetDevId = devId;
            if (pendingFilterResetTimer) clearTimeout(pendingFilterResetTimer);
            pendingFilterResetTimer = setTimeout(() => {
                pendingFilterResetDevId = null;
                pendingFilterResetTimer = null;
                if (currentState) renderRooms(currentState);
            }, 10000);
            if (currentState) renderRooms(currentState);
            return;
        }
        if (action === "cancel_reset_filter") {
            pendingFilterResetDevId = null;
            if (pendingFilterResetTimer) clearTimeout(pendingFilterResetTimer);
            pendingFilterResetTimer = null;
            if (currentState) renderRooms(currentState);
            return;
        }
        if (action === "confirm_reset_filter") {
            pendingFilterResetDevId = null;
            if (pendingFilterResetTimer) clearTimeout(pendingFilterResetTimer);
            pendingFilterResetTimer = null;
            sendCommand(devId, "reset_filter", { confirm: true }, btn);
            return;
        }
        if (action === "step_target") {
            const delta = parseInt(btn.dataset.delta || "0", 10);
            const allDevs = currentState && currentState.rooms ? Object.values(currentState.rooms).flat() : [];
            const devObj = allDevs.find(d => d.id === devId);
            if (!devObj || !delta) return;
            const range = devObj.humidity_range || [35, 70];
            const cur = devObj.target_humidity_percent ?? 55;
            const next = Math.max(range[0], Math.min(range[1], cur + delta));
            if (next !== cur) {
                sendCommand(devId, "set_target", { humidity: next }, btn);
            }
            return;
        }

        const params = {};
        if (btn.dataset.mode) params.mode = btn.dataset.mode;
        if (btn.dataset.minutes) params.minutes = parseInt(btn.dataset.minutes, 10);
        sendCommand(devId, action, params, btn);
    });
    roomsGridEl.addEventListener("pointerdown", e => {
        if (e.target.matches('input[type="range"]')) {
            isDraggingControl = true;
        }
    });
    roomsGridEl.addEventListener("input", e => {
        const slider = e.target.closest('input[type="range"][data-action="set_target"]');
        if (!slider) return;
        const valEl = slider.parentElement && slider.parentElement.querySelector(".slider-value");
        if (valEl) valEl.textContent = `${slider.value}%`;
    });
    roomsGridEl.addEventListener("change", e => {
        const slider = e.target.closest('input[type="range"][data-device-id][data-action="set_target"]');
        if (!slider) return;
        isDraggingControl = false;
        sendCommand(slider.dataset.deviceId, "set_target", { humidity: slider.value }, slider);
    });
    window.addEventListener("pointerup", () => { isDraggingControl = false; });
    window.addEventListener("pointercancel", () => { isDraggingControl = false; });

    fetchState();
    fetchConfig();
    setInterval(() => fetchState({ background: true }), 10000);
}

initDashboard();
