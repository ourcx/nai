const gallery = document.querySelector("#gallery");
const emptyState = document.querySelector("#empty-state");
const loadMoreButton = document.querySelector("#load-more");
const sortSelect = document.querySelector("#sort-select");
const searchInput = document.querySelector("#search-input");
const annotationSelect = document.querySelector("#annotation-select");
const annotationReady = document.querySelector("#annotation-ready");
const manageButton = document.querySelector("#manage-button");
const manageBar = document.querySelector("#manage-bar");
const adminToken = document.querySelector("#admin-token");
const backfillButton = document.querySelector("#backfill-button");
const downloadQuotes = document.querySelector("#download-quotes");
const manageStatus = document.querySelector("#manage-status");
const resultCount = document.querySelector("#result-count");
const collectionTitle = document.querySelector("#collection-title");
const filterButtons = [...document.querySelectorAll(".stat-card")];

const dialog = document.querySelector("#image-dialog");
const dialogClose = document.querySelector("#dialog-close");
const dialogImage = document.querySelector("#dialog-image");
const dialogLoader = document.querySelector("#dialog-loader");
const dialogLabel = document.querySelector("#dialog-label");
const dialogTitle = document.querySelector("#dialog-title");
const dialogDate = document.querySelector("#dialog-date");
const dialogSeen = document.querySelector("#dialog-seen");
const dialogDiscovererRow = document.querySelector("#dialog-discoverer-row");
const dialogDiscoverer = document.querySelector("#dialog-discoverer");
const dialogSource = document.querySelector("#dialog-source");
const dialogOriginal = document.querySelector("#dialog-original");
const dialogDescription = document.querySelector("#dialog-description");
const dialogDescriptionEditor = dialogDescription.closest(".description-editor");
const dialogDescriptionStatus = document.querySelector("#dialog-description-status");
const dialogDescriptionSave = document.querySelector("#dialog-description-save");
const quoteText = document.querySelector("#quote-text");
const quoteSource = document.querySelector("#quote-source");
const quoteRandom = document.querySelector("#quote-random");

const labelTitles = {
  "": "全部收藏",
  nailong: "奶龙",
  naiwa: "奶蛙",
  other: "其他图片",
};

let dialogMediaController;
let dialogMediaUrl;

const state = {
  label: "",
  sort: "newest",
  page: 1,
  pageSize: 36,
  hasMore: false,
  loading: false,
  controller: null,
  search: "",
  annotation: "all",
  currentAsset: null,
};

const dateFormatter = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

function formatDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "时间未知" : dateFormatter.format(date);
}

function makeElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showSkeletons() {
  protectedThumbnails.disconnect();
  gallery.replaceChildren();
  for (let index = 0; index < 8; index += 1) {
    const skeleton = makeElement("div", "skeleton");
    skeleton.setAttribute("aria-hidden", "true");
    gallery.append(skeleton);
  }
}

async function loadProtectedImage(url, signal) {
  const response = await fetch(url, { headers: managementHeaders(), signal });
  if (!response.ok) throw new Error("图片暂时无法加载");
  return URL.createObjectURL(await response.blob());
}

const protectedThumbnails = new IntersectionObserver((entries, observer) => {
  for (const { target: image, isIntersecting } of entries) {
    if (!isIntersecting) continue;
    observer.unobserve(image);
    loadProtectedImage(image.dataset.thumbnail).then((url) => {
      if (!image.isConnected) {
        URL.revokeObjectURL(url);
        return;
      }
      const revoke = () => URL.revokeObjectURL(url);
      image.addEventListener("load", revoke, { once: true });
      image.addEventListener("error", revoke, { once: true });
      image.src = url;
    }).catch(() => image.classList.add("is-broken"));
  }
}, { rootMargin: "200px" });

function makeCard(asset) {
  const card = makeElement("button", "image-card");
  card.type = "button";
  card.setAttribute("aria-label", `查看${asset.label_name}图片 #${String(asset.id).padStart(4, "0")}`);

  const frame = makeElement("div", "image-frame");
  const image = document.createElement("img");
  if (asset.label === "other") {
    image.dataset.thumbnail = asset.thumbnail_url;
    protectedThumbnails.observe(image);
  } else {
    image.src = asset.thumbnail_url;
    image.loading = "lazy";
  }
  image.alt = `${asset.label_name} #${String(asset.id).padStart(4, "0")}`;
  image.decoding = "async";
  image.fetchPriority = "low";
  image.addEventListener("error", () => image.classList.add("is-broken"));
  frame.append(image);

  const meta = makeElement("div", "card-meta");
  const topLine = makeElement("div", "card-topline");
  const label = makeElement("span", "label-pill", asset.label_name);
  label.dataset.label = asset.label;
  const number = makeElement("span", "asset-number", `#${String(asset.id).padStart(4, "0")}`);
  topLine.append(label, number);

  const bottomLine = makeElement("div", "card-bottomline");
  bottomLine.append(
    makeElement("span", "", formatDate(asset.first_seen_at)),
    makeElement("span", "", `出现 ${asset.seen_count} 次`),
  );
  const description = makeElement(
    "p",
    `card-description ${asset.description ? "" : "is-missing"}`,
    asset.description || "等待标注",
  );
  meta.append(topLine, description, bottomLine);
  card.append(frame, meta);
  card.addEventListener("click", () => openDialog(asset));
  return card;
}

async function openDialog(asset) {
  const other = asset.label === "other";
  state.currentAsset = asset;
  dialogLabel.textContent = asset.label_name;
  dialogLabel.dataset.label = asset.label;
  dialogTitle.textContent = `图鉴 #${String(asset.id).padStart(4, "0")}`;
  dialogDate.textContent = formatDate(asset.first_seen_at);
  dialogSeen.textContent = `${asset.seen_count} 次`;
  dialogDiscovererRow.hidden = !asset.discoverer_name;
  dialogDiscoverer.textContent = asset.discoverer_name || "";
  dialogSource.textContent = asset.corrected
    ? "人工确认"
    : asset.origin === "seed"
      ? "初始图库"
      : `模型识别 · ${Math.round(asset.confidence * 100)}%`;
  dialogOriginal.hidden = other;
  dialogOriginal.removeAttribute("href");
  dialogDescriptionEditor.hidden = other;
  dialogDescription.value = asset.description || "";
  dialogDescriptionStatus.textContent = {
    ready: "已完成",
    processing: "标注中",
    failed: asset.description_error || "标注失败",
    manual: asset.description_error || "需人工标注",
    pending: "待标注",
  }[asset.description_status] || "待标注";
  dialogImage.alt = `${asset.label_name} #${String(asset.id).padStart(4, "0")} 原图`;
  dialogLoader.textContent = "原图加载中…";
  dialogLoader.hidden = false;
  dialogImage.removeAttribute("src");
  dialog.showModal();
  if (!other) {
    dialogOriginal.href = asset.original_url;
    dialogImage.src = asset.original_url;
    return;
  }
  const controller = new AbortController();
  dialogMediaController = controller;
  try {
    const url = await loadProtectedImage(asset.original_url, controller.signal);
    if (controller.signal.aborted) {
      URL.revokeObjectURL(url);
      return;
    }
    dialogMediaUrl = url;
    dialogOriginal.href = url;
    dialogOriginal.hidden = false;
    dialogImage.src = url;
  } catch (error) {
    if (!controller.signal.aborted) dialogLoader.textContent = error.message;
  }
}

function closeDialog() {
  dialog.close();
}

dialogImage.addEventListener("load", () => {
  dialogLoader.hidden = true;
});

dialogImage.addEventListener("error", () => {
  dialogLoader.textContent = "原图暂时无法加载";
});

dialogClose.addEventListener("click", closeDialog);
dialog.addEventListener("click", (event) => {
  if (event.target === dialog) closeDialog();
});
dialog.addEventListener("close", () => {
  state.currentAsset = null;
  dialogMediaController?.abort();
  if (dialogMediaUrl) URL.revokeObjectURL(dialogMediaUrl);
  dialogMediaController = undefined;
  dialogMediaUrl = undefined;
  dialogImage.removeAttribute("src");
});

async function loadStats() {
  const response = await fetch("api/stats?v=2");
  if (!response.ok) throw new Error("统计加载失败");
  const stats = await response.json();
  for (const name of ["total", "nailong", "naiwa"]) {
    const element = document.querySelector(`[data-stat="${name}"]`);
    element.textContent = new Intl.NumberFormat("zh-CN").format(stats[name]);
  }
}

async function loadAnnotationStats() {
  const response = await fetch("api/annotations");
  if (!response.ok) throw new Error("标注统计加载失败");
  const stats = await response.json();
  annotationReady.textContent = new Intl.NumberFormat("zh-CN").format(stats.ready);
}

async function loadAssets({ append = false } = {}) {
  if (state.controller) state.controller.abort();
  const controller = new AbortController();
  state.controller = controller;
  state.loading = true;
  loadMoreButton.disabled = true;
  if (!append) showSkeletons();

  const parameters = new URLSearchParams({
    page: String(state.page),
    page_size: String(state.pageSize),
    sort: state.sort,
  });
  const other = state.label === "other";
  if (state.label && !other) parameters.set("label", state.label);
  if (state.search) parameters.set("q", state.search);
  if (state.annotation !== "all") parameters.set("annotation", state.annotation);

  try {
    parameters.set("v", "2");
    const endpoint = other ? "api/other/assets" : "api/assets";
    const response = await fetch(`${endpoint}?${parameters}`, {
      headers: other ? managementHeaders() : {},
      signal: controller.signal,
    });
    if (other && response.status === 401) throw new Error("请在「管理」里输入正确的管理口令。");
    if (other && response.status === 503) throw new Error("图库管理尚未配置管理口令。");
    if (!response.ok) throw new Error("图片加载失败");
    const payload = await response.json();
    if (controller.signal.aborted) return;
    if (!append) gallery.replaceChildren();
    const fragment = document.createDocumentFragment();
    for (const asset of payload.items) fragment.append(makeCard(asset));
    gallery.append(fragment);
    state.hasMore = payload.has_more;
    resultCount.textContent = new Intl.NumberFormat("zh-CN").format(payload.total);
    emptyState.hidden = payload.total !== 0;
    emptyState.querySelector("h3").textContent = "这一格还是空的";
    emptyState.querySelector("p").textContent = "等机器人再遇见几张新图吧。";
    loadMoreButton.hidden = !payload.has_more;
  } catch (error) {
    if (error.name === "AbortError") return;
    if (!append) gallery.replaceChildren();
    state.hasMore = false;
    loadMoreButton.hidden = true;
    resultCount.textContent = "—";
    emptyState.hidden = false;
    emptyState.querySelector("h3").textContent = "图片没有加载出来";
    emptyState.querySelector("p").textContent = other ? error.message : "稍后刷新页面再试一次。";
  } finally {
    if (state.controller !== controller) return;
    state.loading = false;
    loadMoreButton.disabled = false;
    loadMoreButton.textContent = "再看一些";
  }
}

function managementHeaders() {
  const token = adminToken.value.trim();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function setManageStatus(text, tone = "") {
  manageStatus.textContent = text;
  manageStatus.dataset.tone = tone;
}

manageButton.addEventListener("click", () => {
  manageBar.hidden = !manageBar.hidden;
  if (!manageBar.hidden) adminToken.focus();
});

adminToken.value = sessionStorage.getItem("gallery-admin-token") || "";
adminToken.addEventListener("change", () => {
  sessionStorage.setItem("gallery-admin-token", adminToken.value.trim());
  if (state.label === "other") {
    state.page = 1;
    loadAssets();
  }
});
adminToken.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.isComposing) adminToken.blur();
});

backfillButton.addEventListener("click", async () => {
  backfillButton.disabled = true;
  setManageStatus("正在补全描述");
  try {
    const response = await fetch("api/annotations/backfill", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...managementHeaders() },
      body: JSON.stringify({ limit: 10 }),
    });
    if (!response.ok) throw new Error("补全失败，请检查管理口令");
    const result = await response.json();
    setManageStatus(`完成 ${result.completed.length} 张，失败 ${result.failed.length} 张`);
    await Promise.all([loadAnnotationStats(), loadAssets()]);
  } catch (error) {
    setManageStatus(error.message, "error");
  } finally {
    backfillButton.disabled = false;
  }
});

downloadQuotes.addEventListener("click", async () => {
  setManageStatus("正在生成语录档案");
  try {
    const response = await fetch("api/quotes/document", {
      headers: managementHeaders(),
    });
    if (!response.ok) throw new Error("下载失败，请检查管理口令");
    const blob = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "表情语录档案.md";
    link.click();
    URL.revokeObjectURL(link.href);
    setManageStatus("语录档案已下载");
  } catch (error) {
    setManageStatus(error.message, "error");
  }
});

dialogDescriptionSave.addEventListener("click", async () => {
  const asset = state.currentAsset;
  if (!asset) return;
  dialogDescriptionSave.disabled = true;
  dialogDescriptionStatus.textContent = "保存中";
  try {
    const response = await fetch(`api/assets/${asset.id}/description`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...managementHeaders() },
      body: JSON.stringify({ description: dialogDescription.value }),
    });
    if (!response.ok) throw new Error("保存失败，请检查管理口令");
    const payload = await response.json();
    Object.assign(asset, payload.item);
    dialogDescriptionStatus.textContent = "已保存";
    await Promise.all([loadAnnotationStats(), loadAssets()]);
  } catch (error) {
    dialogDescriptionStatus.textContent = error.message;
  } finally {
    dialogDescriptionSave.disabled = false;
  }
});

let searchTimer;
searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  if (searchInput.value.trim() === "/其他") return;
  searchTimer = setTimeout(() => {
    state.search = searchInput.value.trim();
    state.page = 1;
    loadAssets();
  }, 240);
});

searchInput.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.isComposing || searchInput.value.trim() !== "/其他") return;
  event.preventDefault();
  clearTimeout(searchTimer);
  searchInput.value = "";
  state.search = "";
  state.annotation = annotationSelect.value = "all";
  if (!adminToken.value.trim()) {
    manageBar.hidden = false;
    adminToken.focus();
  }
  selectLabel("other");
});

annotationSelect.addEventListener("change", () => {
  state.annotation = annotationSelect.value;
  state.page = 1;
  loadAssets();
});

async function loadRandomQuote() {
  quoteRandom.disabled = true;
  try {
    const response = await fetch("api/quotes/random", { cache: "no-store" });
    if (!response.ok) throw new Error("语录暂时无法读取");
    const quote = await response.json();
    quoteText.textContent = quote.text;
    quoteSource.textContent = `${quote.speaker} · ${quote.source === "naiva-abstract" ? "本地抽象语录" : "梗Wiki"}`;
  } catch (error) {
    quoteText.textContent = error.message;
    quoteSource.textContent = "";
  } finally {
    quoteRandom.disabled = false;
  }
}

quoteRandom.addEventListener("click", loadRandomQuote);

function selectLabel(label) {
  state.label = label;
  state.page = 1;
  collectionTitle.textContent = labelTitles[label];
  for (const button of filterButtons) {
    const active = button.dataset.label === label;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  }
  loadAssets();
}

for (const button of filterButtons) {
  button.addEventListener("click", () => selectLabel(button.dataset.label));
}

sortSelect.addEventListener("change", () => {
  state.sort = sortSelect.value;
  state.page = 1;
  loadAssets();
});

loadMoreButton.addEventListener("click", () => {
  if (!state.hasMore) return;
  state.page += 1;
  loadMoreButton.textContent = "正在加载…";
  loadAssets({ append: true });
});

Promise.allSettled([loadStats(), loadAnnotationStats(), loadAssets(), loadRandomQuote()]);
