/* ==========================================================================
   BAREM MASAUSTU — ISTEMCI KONTROLCUSU
   C hesaplama motoru ile gercek zamanli iletisim, Excel surukle-birak,
   maliyet rontgeni cekmecesi ve barem egrisi simulasyonu.
   ========================================================================== */

const App = {
  state: null,
  csrfToken: "",
  activeFilter: "ALL",
  searchQuery: "",
  activeView: "portfolio",
  editingItemId: null,
  simTimer: null,
  drawerSimTimer: null,
};

const fmtTL = (val) => {
  const num = Number(val || 0);
  return num.toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " ₺";
};

const fmtPct = (val) => {
  const num = Number(val || 0);
  return "%" + num.toLocaleString("tr-TR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
};

const escapeHtml = (str) => {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
};

function showToast(msg, isError = false) {
  const stack = document.getElementById("toastStack");
  const el = document.createElement("div");
  el.className = "toast" + (isError ? " error" : "");
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3800);
}

async function apiPost(url, payload = {}) {
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Barem-Token": App.csrfToken,
    },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok || !data.ok) {
    throw new Error(data.error || "İşlem sırasında bir hata oluştu.");
  }
  return data;
}

/* ==========================================================================
   UYGULAMA BASLATMA VE PENCERE YASAM DONGUSU
   ========================================================================== */
async function initApp() {
  const metaCsrf = document.querySelector('meta[name="barem-csrf"]');
  App.csrfToken = metaCsrf ? metaCsrf.getAttribute("content") || "" : "";
  if (window.location.search.includes("boot=")) {
    window.history.replaceState({}, document.title, "/");
  }

  bindNavigation();
  bindPortfolioActions();
  bindSimulatorActions();
  bindTelegramActions();
  bindSettingsActions();
  bindDrawerActions();
  startWindowHeartbeat();

  try {
    const resp = await fetch("/api/state", {
      headers: { "X-Barem-Token": App.csrfToken },
    });
    const data = await resp.json();
    if (data.ok) {
      updateState(data.state);
      runSimulator();
    }
  } catch (err) {
    showToast("Yerel motor bağlantısı kurulamadı: " + err.message, true);
  }
}

function startWindowHeartbeat() {
  setInterval(() => {
    fetch("/api/heartbeat", {
      method: "POST",
      headers: { "X-Barem-Token": App.csrfToken },
    }).catch(() => {});
  }, 2500);

  window.addEventListener("pagehide", () => {
    if (navigator.sendBeacon) {
      navigator.sendBeacon(`/api/window-closed?t=${encodeURIComponent(App.csrfToken)}`, "{}");
    }
  });
}

function updateState(newState) {
  App.state = newState;
  renderSidebarAndHeader();
  renderPortfolioKPIs();
  renderPortfolioTable();
  renderTelegramPreview();
  renderSettingsAndLicense();
}

/* ==========================================================================
   GORUNUM GECISLERI
   ========================================================================== */
function switchView(viewName) {
  App.activeView = viewName;
  const titles = {
    portfolio: "Portföy & Hakediş Denetimi",
    simulator: "Tekil Ürün & Barem Kırılım Simülatörü",
    telegram: "Telegram Uyarı & Rapor Merkezi",
    settings: "Pazaryeri Barem Tarifesi & Lisans",
  };
  document.getElementById("pageTitle").textContent = titles[viewName] || "Barem";

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  document.querySelectorAll(".view-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `view-${viewName}`);
  });

  if (viewName === "simulator") {
    runSimulator();
  }
}

function bindNavigation() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  document.getElementById("sidebarLicenseCard").addEventListener("click", () => switchView("settings"));
  document.getElementById("btnGoActivate").addEventListener("click", () => switchView("settings"));
}

/* ==========================================================================
   SOL PANEL VE UST BILGI GUNCELLEMESI
   ========================================================================== */
function renderSidebarAndHeader() {
  const st = App.state;
  if (!st) return;

  document.getElementById("headerStoreName").textContent = st.store_name || "Mağazam";
  const presetLabel = (st.tariff && st.tariff.label) ? st.tariff.label.split("(")[0].trim() : "Özel Tarife";
  document.getElementById("sidebarPresetName").textContent = presetLabel;

  const lic = st.license || {};
  const badge = document.getElementById("sidebarLicBadge");
  const sub = document.getElementById("sidebarLicSub");
  document.getElementById("sidebarHwid").textContent = lic.hwid || "----";

  if (lic.is_valid) {
    badge.textContent = "ÖMÜR BOYU";
    badge.classList.add("licensed");
    if (lic.service_active) {
      sub.textContent = `Servis desteği: ${lic.days_remaining} gün aktif`;
    } else {
      sub.textContent = "Kullanım açık · Yıllık servis doldu";
    }
  } else {
    badge.textContent = "DENEME KİPİ";
    badge.classList.remove("licensed");
    sub.textContent = `İlk ${st.demo_limit} ürün analizi açık`;
  }

  const demoBanner = document.getElementById("demoBanner");
  if (!lic.is_valid) {
    demoBanner.classList.remove("hidden");
    document.getElementById("demoLimitNum").textContent = st.demo_limit;
    const hiddenCnt = st.summary.hidden_demo_count || 0;
    const remUp = lic.trial_quota ? lic.trial_quota.uploads_remaining : 3;
    const extraNotes = [];
    if (hiddenCnt > 0) extraNotes.push(`yüklenen ${hiddenCnt} ek ürün kilitli`);
    extraNotes.push(`kalan deneme tablo yükleme hakkı: ${remUp}`);
    document.getElementById("hiddenCountInfo").textContent = `(${extraNotes.join(" · ")})`;
  } else {
    demoBanner.classList.add("hidden");
  }
}

/* ==========================================================================
   PORTFOY KPI VE MUHASEBE TABLOSU
   ========================================================================== */
function renderPortfolioKPIs() {
  const s = App.state.summary;
  const netEl = document.getElementById("kpiPeriodNet");
  netEl.textContent = fmtTL(s.period_net_profit);
  netEl.className = "kpi-value mono " + (s.period_net_profit < 0 ? "text-crimson" : "text-emerald");

  document.getElementById("kpiPeriodRev").textContent = fmtTL(s.period_revenue);
  document.getElementById("kpiAvgMargin").textContent = fmtPct(s.avg_margin);
  document.getElementById("kpiDeductions").textContent = fmtTL(s.period_deductions);
  document.getElementById("kpiOrderCount").textContent = s.total_orders;

  const riskTotal = s.loss_count + s.trap_count;
  const riskEl = document.getElementById("kpiRiskSummary");
  riskEl.textContent = `${riskTotal} Ürün`;
  riskEl.className = "kpi-value mono " + (s.loss_count > 0 ? "text-crimson" : s.trap_count > 0 ? "text-amber" : "");
  document.getElementById("kpiRiskDetail").textContent =
    `${s.loss_count} zararına satış · ${s.trap_count} barem tuzağı · ${s.critical_count} kritik marj`;

  document.getElementById("kpiRecoverable").textContent =
    (s.recoverable_potential > 0 ? "+" : "") + fmtTL(s.recoverable_potential);

  document.getElementById("cntAll").textContent = s.total_products;
  document.getElementById("cntLoss").textContent = s.loss_count;
  document.getElementById("cntTrap").textContent = s.trap_count;
  document.getElementById("cntCrit").textContent = s.critical_count;
  document.getElementById("cntOk").textContent = s.healthy_count;
}

function renderPortfolioTable() {
  const items = App.state.items || [];
  const q = App.searchQuery.trim().toLowerCase();

  const filtered = items.filter((it) => {
    if (App.activeFilter === "BAREM_TUZAGI") {
      if (!it.barem_trap_detected) return false;
    } else if (App.activeFilter !== "ALL") {
      if (it.status_key !== App.activeFilter) return false;
    }
    if (q) {
      const hay = `${it.sku} ${it.name} ${it.category}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const tbody = document.getElementById("portfolioBody");
  const empty = document.getElementById("emptyState");
  tbody.innerHTML = "";

  if (filtered.length === 0) {
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  for (const it of filtered) {
    const tr = document.createElement("tr");
    if (it.status_key === "ZARARDA") tr.classList.add("row-loss");
    else if (it.barem_trap_detected) tr.classList.add("row-trap");

    const profitClass = it.net_profit < 0 ? "text-crimson" : it.net_margin_rate < 8 ? "text-amber" : "text-emerald";
    const periodClass = it.period_net_profit < 0 ? "text-crimson" : "text-main";

    let actionBtnHtml = "";
    if (it.barem_trap_detected) {
      actionBtnHtml = `<button class="quick-fix-btn" data-fix-id="${escapeHtml(it.id)}" data-fix-price="${it.trap_optimal_price}" title="Barem altına çekerek sipariş başı +${fmtTL(it.trap_extra_profit)} ek kâr al">${fmtTL(it.trap_optimal_price)} Yap</button>`;
    } else if (it.status_key === "ZARARDA") {
      actionBtnHtml = `<button class="quick-fix-btn" data-fix-id="${escapeHtml(it.id)}" data-fix-price="${it.recommended_price}" title="Hedef marj kurtarma fiyatına yükselt">${fmtTL(it.recommended_price)} Yap</button>`;
    }

    const prescriptionPrice = it.barem_trap_detected ? it.trap_optimal_price : it.recommended_price;

    tr.innerHTML = `
      <td>
        <span class="prod-cell-sku">${escapeHtml(it.sku)} · ${escapeHtml(it.category)}</span>
        <span class="prod-cell-name" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</span>
      </td>
      <td class="num mono">
        <strong>${fmtTL(it.sale_price)}</strong>
        <span class="sub-detail">${escapeHtml(it.barem_tier_label)}</span>
      </td>
      <td class="num mono">
        ${fmtTL(it.buy_cost + it.packaging_cost)}
        <span class="sub-detail">Alış ${fmtTL(it.buy_cost)}</span>
      </td>
      <td class="num mono">
        ${fmtTL(it.shipping_cost + it.return_bleed_cost)}
        <span class="sub-detail">${it.desi} desi · İade %${it.return_rate}</span>
      </td>
      <td class="num mono">
        ${fmtTL(it.commission_cost + it.service_fee + it.payable_vat)}
        <span class="sub-detail">Kom. %${it.commission_rate} · KDV ${fmtTL(it.payable_vat)}</span>
      </td>
      <td class="num mono ${profitClass}">
        <strong>${it.net_profit > 0 ? "+" : ""}${fmtTL(it.net_profit)}</strong>
        <span class="sub-detail">${fmtPct(it.net_margin_rate)} marj</span>
      </td>
      <td class="num mono ${periodClass}">
        <strong>${it.period_net_profit > 0 ? "+" : ""}${fmtTL(it.period_net_profit)}</strong>
        <span class="sub-detail">${it.order_count} sipariş</span>
      </td>
      <td class="num mono">
        <strong>${fmtTL(prescriptionPrice)}</strong>
        <span class="sub-detail">Başabaş: ${fmtTL(it.breakeven_price)}</span>
      </td>
      <td>
        <span class="status-pill status-${it.status_key}">${escapeHtml(it.status_label)}</span>
        ${actionBtnHtml}
      </td>
    `;

    tr.addEventListener("click", (ev) => {
      const fixBtn = ev.target.closest(".quick-fix-btn");
      if (fixBtn) {
        ev.stopPropagation();
        applyQuickFix(fixBtn.dataset.fixId, parseFloat(fixBtn.dataset.fixPrice));
        return;
      }
      openInspectorDrawer(it);
    });

    tbody.appendChild(tr);
  }
}

async function applyQuickFix(id, newPrice) {
  try {
    const res = await apiPost("/api/product/apply-fix", { id, new_price: newPrice });
    updateState(res.state);
    showToast(res.message);
  } catch (err) {
    showToast(err.message, true);
  }
}

function bindPortfolioActions() {
  document.getElementById("filterTabs").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".filter-tab");
    if (!btn) return;
    App.activeFilter = btn.dataset.filter;
    document.querySelectorAll(".filter-tab").forEach((b) => b.classList.toggle("active", b === btn));
    renderPortfolioTable();
  });

  document.getElementById("searchInput").addEventListener("input", (ev) => {
    App.searchQuery = ev.target.value;
    renderPortfolioTable();
  });

  document.getElementById("btnDownloadTemplate").addEventListener("click", () => {
    window.location.href = `/api/export/template.xlsx?t=${encodeURIComponent(App.csrfToken)}`;
  });

  document.getElementById("btnExportReport").addEventListener("click", () => {
    if (!App.state?.license?.is_valid) {
      showToast("Toplu Excel kurtarma raporu çıktısı için Ömür Boyu Lisans gereklidir.", true);
      switchView("settings");
      return;
    }
    window.location.href = `/api/export/report.xlsx?t=${encodeURIComponent(App.csrfToken)}`;
  });

  document.getElementById("btnResetSample").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/load-sample");
      updateState(res.state);
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btnAddProduct").addEventListener("click", () => {
    openInspectorDrawer(null);
  });

  const fileInput = document.getElementById("excelUploadInput");
  fileInput.addEventListener("change", (ev) => {
    if (ev.target.files && ev.target.files[0]) {
      handleFileUpload(ev.target.files[0]);
      ev.target.value = "";
    }
  });

  const dropZone = document.getElementById("dropZone");
  dropZone.addEventListener("dragover", (ev) => {
    ev.preventDefault();
    dropZone.classList.add("drag-over");
  });
  dropZone.addEventListener("dragleave", () => {
    dropZone.classList.remove("drag-over");
  });
  dropZone.addEventListener("drop", (ev) => {
    ev.preventDefault();
    dropZone.classList.remove("drag-over");
    if (ev.dataTransfer.files && ev.dataTransfer.files[0]) {
      handleFileUpload(ev.dataTransfer.files[0]);
    }
  });
}

function handleFileUpload(file) {
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const base64 = String(reader.result).split(",")[1] || "";
      const res = await apiPost("/api/upload", {
        filename: file.name,
        data_base64: base64,
      });
      updateState(res.state);
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  };
  reader.readAsDataURL(file);
}

/* ==========================================================================
   SAG MALIYET RONTGENI VE DUZENLEME CEKMECESI (SLIDE-OVER DRAWER)
   ========================================================================== */
function openInspectorDrawer(item) {
  const isNew = !item;
  const defMargin = App.state?.default_target_margin || 20;
  const data = item || {
    id: "",
    sku: "URN-" + Math.floor(1000 + Math.random() * 9000),
    name: "",
    category: "Genel",
    sale_price: 249.90,
    buy_cost: 110.00,
    packaging_cost: 5.00,
    desi: 2.0,
    commission_rate: 18.0,
    vat_rate: 20.0,
    return_rate: 5.0,
    ad_rate: 2.0,
    order_count: 10,
    target_margin: defMargin,
  };

  App.editingItemId = data.id || "";
  document.getElementById("drawerSku").textContent = isNew ? "YENİ ÜRÜN KAYDI" : `${data.sku} · ${data.category}`;
  document.getElementById("drawerTitle").textContent = isNew ? "Portföye Ürün Ekle" : data.name;
  document.getElementById("btnDeleteProduct").classList.toggle("hidden", isNew);

  document.getElementById("editId").value = data.id || "";
  document.getElementById("editSku").value = data.sku;
  document.getElementById("editCategory").value = data.category;
  document.getElementById("editName").value = data.name;
  document.getElementById("editSalePrice").value = data.sale_price;
  document.getElementById("editBuyCost").value = data.buy_cost;
  document.getElementById("editPackCost").value = data.packaging_cost;
  document.getElementById("editDesi").value = data.desi;
  document.getElementById("editCommission").value = data.commission_rate;
  document.getElementById("editVat").value = data.vat_rate;
  document.getElementById("editReturn").value = data.return_rate;
  document.getElementById("editAd").value = data.ad_rate;
  document.getElementById("editOrders").value = data.order_count;
  document.getElementById("editTargetMargin").value = data.target_margin;

  document.getElementById("inspectorBackdrop").classList.remove("hidden");
  document.getElementById("inspectorDrawer").classList.remove("hidden");

  refreshDrawerLivePreview();
}

function closeInspectorDrawer() {
  document.getElementById("inspectorBackdrop").classList.add("hidden");
  document.getElementById("inspectorDrawer").classList.add("hidden");
}

function collectDrawerProduct() {
  return {
    id: document.getElementById("editId").value,
    sku: document.getElementById("editSku").value,
    category: document.getElementById("editCategory").value,
    name: document.getElementById("editName").value || "Yeni Ürün",
    sale_price: parseFloat(document.getElementById("editSalePrice").value) || 0,
    buy_cost: parseFloat(document.getElementById("editBuyCost").value) || 0,
    packaging_cost: parseFloat(document.getElementById("editPackCost").value) || 0,
    desi: parseFloat(document.getElementById("editDesi").value) || 1,
    commission_rate: parseFloat(document.getElementById("editCommission").value) || 0,
    vat_rate: parseFloat(document.getElementById("editVat").value) || 20,
    return_rate: parseFloat(document.getElementById("editReturn").value) || 0,
    ad_rate: parseFloat(document.getElementById("editAd").value) || 0,
    order_count: parseInt(document.getElementById("editOrders").value, 10) || 1,
    target_margin: parseFloat(document.getElementById("editTargetMargin").value) || 20,
  };
}

async function refreshDrawerLivePreview() {
  try {
    const prod = collectDrawerProduct();
    const res = await apiPost("/api/simulate", { product: prod });
    const r = res.result;

    document.getElementById("drawerTierLabel").textContent = r.barem_tier_label;

    const verdict = document.getElementById("drawerVerdictBox");
    if (r.barem_trap_detected) {
      verdict.innerHTML = `
        <strong class="text-amber">Barem Tuzağı Yakalandı:</strong>
        Ürünü <strong>${fmtTL(r.sale_price)}</strong> yerine <strong>${fmtTL(r.trap_optimal_price)}</strong> fiyatına çekerseniz alt kargo baremine iner ve sipariş başı <strong>+${fmtTL(r.trap_extra_profit)}</strong> daha fazla net kâr bırakır.
      `;
    } else if (r.net_profit < 0) {
      verdict.innerHTML = `
        <strong class="text-crimson">Zararına Satış Uyarısı:</strong>
        Her siparişte <strong>${fmtTL(r.net_profit)}</strong> içeridesiniz. Sıfır zarar için en az <strong>${fmtTL(r.breakeven_price)}</strong>, hedef kâr için <strong>${fmtTL(r.recommended_price)}</strong> fiyatına çıkmalısınız.
      `;
    } else {
      verdict.innerHTML = `
        <strong class="text-emerald">Net Kâr Pozitif:</strong>
        Sipariş başı <strong>+${fmtTL(r.net_profit)}</strong> (${fmtPct(r.net_margin_rate)} marj · ${fmtPct(r.roi_rate)} ROI). Hedef marj fiyatı: <strong>${fmtTL(r.recommended_price)}</strong>.
      `;
    }

    const bd = document.getElementById("drawerBreakdown");
    bd.innerHTML = `
      <div class="bd-row"><span>Satış Fiyatı (KDV Dahil)</span><strong class="mono">${fmtTL(r.sale_price)}</strong></div>
      <div class="bd-row"><span>Alış + Paketleme Maliyeti</span><span class="mono">-${fmtTL(r.buy_cost + r.packaging_cost)}</span></div>
      <div class="bd-row"><span>Pazaryeri Komisyonu (%${r.commission_rate})</span><span class="mono">-${fmtTL(r.commission_cost)}</span></div>
      <div class="bd-row"><span>Kargo Kesintisi (${escapeHtml(r.barem_tier_label)})</span><span class="mono">-${fmtTL(r.shipping_cost)}</span></div>
      <div class="bd-row"><span>Platform Hizmet Bedeli</span><span class="mono">-${fmtTL(r.service_fee)}</span></div>
      <div class="bd-row"><span>İade Kaynaklı Yanık Kargo Payı (%${r.return_rate})</span><span class="mono">-${fmtTL(r.return_bleed_cost)}</span></div>
      <div class="bd-row"><span>Reklam Gideri (%${r.ad_rate})</span><span class="mono">-${fmtTL(r.ad_cost)}</span></div>
      <div class="bd-row"><span>Ödenecek Net KDV Farkı</span><span class="mono">-${fmtTL(r.payable_vat)}</span></div>
      <div class="bd-row bd-total">
        <span>Sipariş Başı Gerçek Net Kâr</span>
        <span class="mono ${r.net_profit < 0 ? "text-crimson" : "text-emerald"}">${r.net_profit > 0 ? "+" : ""}${fmtTL(r.net_profit)}</span>
      </div>
    `;
  } catch (_) {}
}

function bindDrawerActions() {
  document.getElementById("btnCloseDrawer").addEventListener("click", closeInspectorDrawer);
  document.getElementById("btnCancelDrawer").addEventListener("click", closeInspectorDrawer);
  document.getElementById("inspectorBackdrop").addEventListener("click", closeInspectorDrawer);

  const liveInputs = [
    "editSalePrice", "editBuyCost", "editPackCost", "editDesi",
    "editCommission", "editVat", "editReturn", "editAd", "editTargetMargin",
  ];
  liveInputs.forEach((id) => {
    document.getElementById(id).addEventListener("input", () => {
      clearTimeout(App.drawerSimTimer);
      App.drawerSimTimer = setTimeout(refreshDrawerLivePreview, 120);
    });
  });

  document.getElementById("btnSaveProduct").addEventListener("click", async () => {
    try {
      const prod = collectDrawerProduct();
      const res = await apiPost("/api/product/save", { product: prod });
      updateState(res.state);
      closeInspectorDrawer();
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btnDeleteProduct").addEventListener("click", async () => {
    if (!App.editingItemId) return;
    try {
      const res = await apiPost("/api/product/delete", { id: App.editingItemId });
      updateState(res.state);
      closeInspectorDrawer();
      showToast("Ürün portföyden kaldırıldı.");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

/* ==========================================================================
   TEKIL URUN VE BAREM KIRILIM SIMULATORU
   ========================================================================== */
function collectSimProduct() {
  return {
    sku: "SIM-" + Math.floor(100 + Math.random() * 900),
    name: "Simülasyon Ürünü",
    category: "Simülasyon",
    sale_price: parseFloat(document.getElementById("simSalePrice").value) || 0,
    buy_cost: parseFloat(document.getElementById("simBuyCost").value) || 0,
    packaging_cost: parseFloat(document.getElementById("simPackCost").value) || 0,
    desi: parseFloat(document.getElementById("simDesi").value) || 1,
    commission_rate: parseFloat(document.getElementById("simCommission").value) || 0,
    vat_rate: parseFloat(document.getElementById("simVat").value) || 20,
    return_rate: parseFloat(document.getElementById("simReturn").value) || 0,
    ad_rate: parseFloat(document.getElementById("simAd").value) || 0,
    target_margin: parseFloat(document.getElementById("simTargetMargin").value) || 20,
    order_count: 1,
  };
}

async function runSimulator() {
  try {
    const prod = collectSimProduct();
    const res = await apiPost("/api/simulate", { product: prod });
    renderSimulatorResult(res.result);
  } catch (_) {}
}

function renderSimulatorResult(r) {
  const bigEl = document.getElementById("simNetProfit");
  bigEl.textContent = (r.net_profit > 0 ? "+" : "") + fmtTL(r.net_profit);
  bigEl.className = "sim-big-profit mono " + (r.net_profit < 0 ? "text-crimson" : "text-emerald");

  document.getElementById("simMarginPct").textContent = fmtPct(r.net_margin_rate);
  document.getElementById("simRoiPct").textContent = fmtPct(r.roi_rate);
  document.getElementById("simTierBadge").textContent = r.barem_tier_label;
  document.getElementById("simBreakeven").textContent = fmtTL(r.breakeven_price);
  document.getElementById("simRecommended").textContent = fmtTL(r.recommended_price);

  const trapBox = document.getElementById("simTrapAlert");
  if (r.barem_trap_detected) {
    trapBox.classList.remove("hidden");
    trapBox.innerHTML = `
      <div>
        <strong>Barem Tuzağı Uyarısı:</strong> Bu ürünü <strong>${fmtTL(r.sale_price)}</strong> yerine
        <strong>${fmtTL(r.trap_optimal_price)}</strong> fiyatına çekerseniz kargo baremi düşer ve sipariş başı
        <strong>+${fmtTL(r.trap_extra_profit)}</strong> daha fazla net kâr elde edersiniz!
      </div>
      <button class="btn btn-compact" type="button" id="btnApplySimTrap">${fmtTL(r.trap_optimal_price)} Dene</button>
    `;
    document.getElementById("btnApplySimTrap").addEventListener("click", () => {
      document.getElementById("simSalePrice").value = r.trap_optimal_price.toFixed(2);
      runSimulator();
    });
  } else {
    trapBox.classList.add("hidden");
  }

  // Maliyet Dagilim Cubugu
  const parts = [
    { label: "Alış + Paket", val: r.buy_cost + r.packaging_cost, color: "#334155" },
    { label: "Kargo + İade", val: r.shipping_cost + r.return_bleed_cost, color: "#D97706" },
    { label: "Komisyon + Hizmet", val: r.commission_cost + r.service_fee + r.ad_cost, color: "#7C5832" },
    { label: "Net KDV", val: r.payable_vat, color: "#94A3B8" },
  ];
  if (r.net_profit > 0) {
    parts.push({ label: "Net Kâr", val: r.net_profit, color: "#0E6F4F" });
  }

  const totalBase = parts.reduce((acc, p) => acc + Math.max(0, p.val), 0) || 1;
  const barEl = document.getElementById("simCostBar");
  const legEl = document.getElementById("simCostLegend");
  barEl.innerHTML = parts
    .map((p) => {
      const w = Math.max(0, (p.val / totalBase) * 100).toFixed(2);
      return `<div class="cost-seg" style="width:${w}%;background:${p.color}" title="${p.label}: ${fmtTL(p.val)}"></div>`;
    })
    .join("");

  legEl.innerHTML = parts
    .map(
      (p) =>
        `<span class="legend-item"><span class="legend-dot" style="background:${p.color}"></span>${p.label}: <strong class="mono">${fmtTL(p.val)}</strong></span>`
    )
    .join("");

  // 25 Noktali Barem Egrisi
  const chart = document.getElementById("simCurveChart");
  const curve = r.curve || [];
  const maxAbs = Math.max(10, ...curve.map((c) => Math.abs(c.net_profit)));

  chart.innerHTML = curve
    .map((pt, idx) => {
      const hPct = Math.max(6, Math.round((Math.abs(pt.net_profit) / maxAbs) * 100));
      const cls = pt.net_profit < 0 ? "neg" : `tier-${pt.tier}`;
      const isNear = Math.abs(pt.price - r.sale_price) <= ((curve[1]?.price || 10) - (curve[0]?.price || 0)) * 0.6;
      const showLbl = idx % 4 === 0 || idx === curve.length - 1;
      return `
        <div class="curve-col ${isNear ? "selected" : ""}" data-price="${pt.price}" title="Fiyat: ${fmtTL(pt.price)} → Net Kâr: ${fmtTL(pt.net_profit)} (${pt.tier}. Kademe)">
          <div class="curve-bar ${cls}" style="height:${hPct}%"></div>
          ${showLbl ? `<span class="curve-price-lbl">${Math.round(pt.price)}₺</span>` : ""}
        </div>
      `;
    })
    .join("");

  chart.querySelectorAll(".curve-col").forEach((col) => {
    col.addEventListener("click", () => {
      document.getElementById("simSalePrice").value = parseFloat(col.dataset.price).toFixed(2);
      runSimulator();
    });
  });
}

function bindSimulatorActions() {
  const ids = [
    "simSalePrice", "simBuyCost", "simPackCost", "simDesi",
    "simCommission", "simVat", "simReturn", "simAd", "simTargetMargin",
  ];
  ids.forEach((id) => {
    document.getElementById(id).addEventListener("input", () => {
      clearTimeout(App.simTimer);
      App.simTimer = setTimeout(runSimulator, 100);
    });
  });

  document.getElementById("btnAddSimToPortfolio").addEventListener("click", async () => {
    const prod = collectSimProduct();
    openInspectorDrawer({
      ...prod,
      id: "",
      name: "Yeni Simülasyon Ürünü",
      order_count: 10,
    });
  });
}

/* ==========================================================================
   TELEGRAM UYARI MERKEZI
   ========================================================================== */
function renderTelegramPreview() {
  const st = App.state;
  if (!st) return;

  const tokInput = document.getElementById("tgBotToken");
  tokInput.value = "";
  tokInput.placeholder = st.telegram?.has_token
    ? `Kayıtlı Token Aktif (${st.telegram.masked_token}) — Değiştirmek için yeni girin`
    : "123456789:AAH...";
  document.getElementById("tgChatId").value = st.telegram?.chat_id || "";

  const losses = (st.items || []).filter((x) => x.status_key === "ZARARDA");
  const traps = (st.items || []).filter((x) => x.barem_trap_detected);

  const lines = [
    `BAREM KÂRLILIK & KESİNTİ RAPORU`,
    `Mağaza: ${st.store_name}`,
    `İncelenen Ürün: ${st.summary.total_products} SKU`,
    `Dönemlik Gerçek Net Sonuç: ${fmtTL(st.summary.period_net_profit)}`,
    ``,
  ];

  if (losses.length > 0) {
    lines.push(`ACİL MÜDAHALE — ZARARDAKİ ÜRÜNLER (${losses.length})`);
    losses.slice(0, 5).forEach((it) => {
      lines.push(`• [${it.sku}] ${it.name}`);
      lines.push(`  Mevcut: ${fmtTL(it.sale_price)} | Zarar: ${fmtTL(it.net_profit)}/ad`);
      lines.push(`  Önerilen Kurtarma Fiyatı: ${fmtTL(it.recommended_price)}`);
    });
    lines.push(``);
  }

  if (traps.length > 0) {
    lines.push(`BAREM TUZAĞI FIRSATLARI (${traps.length})`);
    traps.slice(0, 5).forEach((it) => {
      lines.push(`• [${it.sku}] ${it.name}`);
      lines.push(`  ${fmtTL(it.sale_price)} yerine ${fmtTL(it.trap_optimal_price)} yapılırsa sipariş başı +${fmtTL(it.trap_extra_profit)} ek kâr!`);
    });
  }

  if (losses.length === 0 && traps.length === 0) {
    lines.push(`Tüm ürünleriniz pozitif net kâr bölgesinde görünüyor.`);
  }

  document.getElementById("tgMessagePreview").textContent = lines.join("\n");
}

function bindTelegramActions() {
  document.getElementById("btnSaveTelegram").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/telegram/save", {
        bot_token: document.getElementById("tgBotToken").value,
        chat_id: document.getElementById("tgChatId").value,
      });
      updateState(res.state);
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btnTestTelegram").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/telegram/test", {
        bot_token: document.getElementById("tgBotToken").value,
        chat_id: document.getElementById("tgChatId").value,
      });
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btnSendTelegramReport").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/telegram/send-report");
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

/* ==========================================================================
   TARIFE AYARLARI VE LISANS YONETIMI
   ========================================================================== */
function renderSettingsAndLicense() {
  const st = App.state;
  if (!st) return;

  document.getElementById("cfgStoreName").value = st.store_name || "";
  document.getElementById("cfgDefaultMargin").value = st.default_target_margin || 20;
  document.getElementById("cfgPresetSelect").value = st.active_preset || "trendyol_2026";

  const t = st.tariff || {};
  document.getElementById("cfgTier1Limit").value = t.tier1_limit ?? 199.99;
  document.getElementById("cfgTier1Ship").value = t.tier1_shipping ?? 39.90;
  document.getElementById("cfgTier2Limit").value = t.tier2_limit ?? 299.99;
  document.getElementById("cfgTier2Ship").value = t.tier2_shipping ?? 62.90;
  document.getElementById("cfgBaseDesi").value = t.base_desi_shipping ?? 86.90;
  document.getElementById("cfgExtraDesi").value = t.per_extra_desi ?? 12.50;
  document.getElementById("cfgServiceFee").value = t.platform_service_fee ?? 8.49;
  document.getElementById("cfgServiceVat").value = t.service_vat_rate ?? 20.0;

  const lic = st.license || {};
  document.getElementById("settingsHwid").textContent = lic.hwid || "----";
  document.getElementById("licenseKeyInput").value = lic.masked_key || "";

  const box = document.getElementById("licenseDetailBox");
  if (lic.is_valid) {
    box.className = "license-status-panel valid";
    const servText = lic.service_active
      ? `1 Yıllık Servis & Güncelleme Desteği Aktif (${lic.expiry_formatted} tarihine kadar — ${lic.days_remaining} gün kaldı)`
      : `Ömür boyu kullanım açık · 1 yıllık ücretsiz servis süresi (${lic.expiry_formatted}) tamamlandı`;
    box.innerHTML = `
      <strong>Lisans Durumu: Ömür Boyu Tam Sürüm Etkin</strong><br/>
      <span>${escapeHtml(servText)}</span>
    `;
  } else {
    box.className = "license-status-panel";
    box.innerHTML = `
      <strong>Lisans Durumu: Deneme Kipi (İlk ${st.demo_limit} Ürün Açık)</strong><br/>
      <span>Yukarıdaki Cihaz Kodunuzu yazılım sağlayıcınıza ileterek bu bilgisayara özel üretilmiş Ömür Boyu Lisans anahtarınızı alabilirsiniz.</span>
    `;
  }
}

function bindSettingsActions() {
  document.getElementById("cfgPresetSelect").addEventListener("change", (ev) => {
    const presetId = ev.target.value;
    const p = App.state?.presets?.[presetId];
    if (p && presetId !== "custom") {
      document.getElementById("cfgTier1Limit").value = p.tier1_limit;
      document.getElementById("cfgTier1Ship").value = p.tier1_shipping;
      document.getElementById("cfgTier2Limit").value = p.tier2_limit;
      document.getElementById("cfgTier2Ship").value = p.tier2_shipping;
      document.getElementById("cfgBaseDesi").value = p.base_desi_shipping;
      document.getElementById("cfgExtraDesi").value = p.per_extra_desi;
      document.getElementById("cfgServiceFee").value = p.platform_service_fee;
      document.getElementById("cfgServiceVat").value = p.service_vat_rate;
    }
  });

  document.getElementById("btnSaveTariff").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/tariff/save", {
        store_name: document.getElementById("cfgStoreName").value,
        default_target_margin: parseFloat(document.getElementById("cfgDefaultMargin").value) || 20,
        active_preset: document.getElementById("cfgPresetSelect").value,
        tariff: {
          tier1_limit: parseFloat(document.getElementById("cfgTier1Limit").value),
          tier1_shipping: parseFloat(document.getElementById("cfgTier1Ship").value),
          tier2_limit: parseFloat(document.getElementById("cfgTier2Limit").value),
          tier2_shipping: parseFloat(document.getElementById("cfgTier2Ship").value),
          base_desi_shipping: parseFloat(document.getElementById("cfgBaseDesi").value),
          per_extra_desi: parseFloat(document.getElementById("cfgExtraDesi").value),
          platform_service_fee: parseFloat(document.getElementById("cfgServiceFee").value),
          service_vat_rate: parseFloat(document.getElementById("cfgServiceVat").value),
        },
      });
      updateState(res.state);
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btnCopyHwid").addEventListener("click", () => {
    const code = App.state?.license?.hwid || "";
    navigator.clipboard.writeText(code).then(() => {
      showToast(`Cihaz kodu kopyalandı: ${code}`);
    });
  });

  document.getElementById("btnActivateLicense").addEventListener("click", async () => {
    try {
      const key = document.getElementById("licenseKeyInput").value.trim();
      const res = await apiPost("/api/license/activate", { license_key: key });
      updateState(res.state);
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btnClearLicense").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/license/activate", { license_key: "" });
      updateState(res.state);
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

document.addEventListener("DOMContentLoaded", initApp);
