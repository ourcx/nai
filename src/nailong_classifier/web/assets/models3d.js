(() => {
  const FIGURINES = {
    nai_drumstick: {
      slug: "nai_drumstick",
      name: "奶鸡腿",
      series: "限定款 · 01",
      subtitle: "左手大鸡腿，右手奶力值，群里头号干饭王。",
      src: "../models/nai_drumstick.glb",
      lines: [
        "别戳啦，鸡腿都快被你戳掉渣了！",
        "看什么看，快去群里给我投喂一根大鸡腿！",
        "今日奶力充沛，随时可以开炫！",
        "转晕了转晕了，本龙先啃一口压压惊～",
      ],
    },
    nai_coder: {
      slug: "nai_coder",
      name: "奶程序员",
      series: "打工人 · 02",
      subtitle: "需求改了八百遍，头发没了但奶力还在燃烧。",
      src: "../models/nai_coder.glb",
      lines: [
        "别戳！线上正在发版，这行代码我发誓没 Bug！",
        "这个需求很简单，下周三（哪年没说）上线。",
        "刚喝完两杯美式，奶力值 +99%！",
        "让我看看是谁又在群里 @奶龙 查奶力？",
      ],
    },
    sigma_naiwa: {
      slug: "sigma_naiwa",
      name: "西格玛奶蛙",
      series: "隐藏款 · 03",
      subtitle: "情绪稳定，眼神拉丝，拒绝一切精神内耗。",
      src: "../models/sigma_naiwa.glb",
      lines: [
        "哼，区区人类，也配戳本西格玛奶蛙？",
        "女人只会影响我刮刮乐暴击的速度。",
        "情绪稳定，内心毫无波澜，甚至想笑出声。",
        "保持酷，保持沉默，顺便领一下今天的奶币。",
      ],
    },
    nailong_classic: {
      slug: "nailong_classic",
      name: "经典奶龙",
      series: "4K PBR · 04",
      subtitle: "圆滚滚小黄龙本体，双爪一举，奶力拉满。",
      src: "../models/nailong_classic.glb",
      lines: [
        "我是奶龙！我才是奶龙！",
        "举起小爪爪，今天也要开心炫鸡腿！",
        "别戳肚皮啦，痒死了哈哈哈哈！",
        "4K 高清皮肤上线，快夸本龙可爱！",
      ],
    },
  };

  const MOODS = {
    studio: { exposure: "1.05", shadowIntensity: "0.85" },
    cyber: { exposure: "1.2", shadowIntensity: "1.0" },
    drumstick: { exposure: "1.15", shadowIntensity: "0.9" },
  };

  const viewer = document.getElementById("figurine-viewer");
  const stageFrame = document.getElementById("stage-frame");
  const stageSeries = document.getElementById("stage-series");
  const titleEl = document.getElementById("model-title");
  const subtitleEl = document.getElementById("model-subtitle");
  const bubbleEl = document.getElementById("speech-bubble");
  const speechTextEl = document.getElementById("speech-text");
  const progressBar = viewer ? viewer.querySelector(".progress-bar") : null;
  const progressFill = document.getElementById("progress-fill");
  const progressLabel = document.getElementById("progress-label");
  const btnPoke = document.getElementById("btn-poke");
  const pokeCountEl = document.getElementById("poke-count");
  const btnRotate = document.getElementById("btn-rotate");
  const btnReset = document.getElementById("btn-reset");
  const btnDownload = document.getElementById("btn-download");
  const btnShare = document.getElementById("btn-share");
  const figurineButtons = Array.from(document.querySelectorAll(".figurine-card"));
  const moodButtons = Array.from(document.querySelectorAll(".mood-pill"));

  if (!viewer) return;

  let currentSlug = "nai_drumstick";
  let pokeCount = 0;
  let bubbleTimer = null;
  let pokeAnimTimer = null;
  let lineIndex = 0;

  function showBubble(text) {
    if (!bubbleEl || !speechTextEl) return;
    speechTextEl.textContent = text;
    bubbleEl.hidden = false;
    bubbleEl.style.animation = "none";
    void bubbleEl.offsetWidth;
    bubbleEl.style.animation = "";
    if (bubbleTimer) clearTimeout(bubbleTimer);
    bubbleTimer = setTimeout(() => {
      bubbleEl.hidden = true;
    }, 3600);
  }

  function selectFigurine(slug, { syncUrl = true, announce = false } = {}) {
    const item = FIGURINES[slug] || FIGURINES.nai_drumstick;
    currentSlug = item.slug;

    if (progressBar) progressBar.classList.remove("hide");
    if (progressFill) progressFill.style.width = "8%";
    if (progressLabel) progressLabel.textContent = `正在拆箱「${item.name}」…`;

    viewer.setAttribute("src", item.src);
    viewer.setAttribute("alt", `${item.name} 3D 手办`);
    if (stageSeries) stageSeries.textContent = item.series;
    if (titleEl) titleEl.textContent = item.name;
    if (subtitleEl) subtitleEl.textContent = item.subtitle;

    if (btnDownload) {
      btnDownload.setAttribute("href", item.src);
      btnDownload.setAttribute("download", `${item.slug}.glb`);
    }

    figurineButtons.forEach((btn) => {
      const active = btn.dataset.model === item.slug;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });

    if (syncUrl && window.history && window.history.replaceState) {
      const url = new URL(window.location.href);
      url.searchParams.set("model", item.slug);
      window.history.replaceState({}, "", url.toString());
    }

    if (announce) {
      showBubble(item.lines[0]);
    }
  }

  function selectMood(moodKey) {
    const mood = MOODS[moodKey] || MOODS.studio;
    if (stageFrame) {
      stageFrame.classList.remove("mood-studio", "mood-cyber", "mood-drumstick");
      stageFrame.classList.add(`mood-${moodKey}`);
    }
    viewer.setAttribute("exposure", mood.exposure);
    viewer.setAttribute("shadow-intensity", mood.shadowIntensity);
    moodButtons.forEach((btn) => {
      const active = btn.dataset.mood === moodKey;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", active ? "true" : "false");
    });
  }

  function pokeFigurine() {
    const item = FIGURINES[currentSlug] || FIGURINES.nai_drumstick;
    pokeCount += 1;
    if (pokeCountEl) {
      pokeCountEl.textContent = String(pokeCount);
      pokeCountEl.hidden = false;
    }
    const line = item.lines[lineIndex % item.lines.length];
    lineIndex += 1;
    showBubble(line);

    viewer.classList.remove("is-poked");
    void viewer.offsetWidth;
    viewer.classList.add("is-poked");
    if (pokeAnimTimer) clearTimeout(pokeAnimTimer);
    pokeAnimTimer = setTimeout(() => {
      viewer.classList.remove("is-poked");
    }, 260);
  }

  viewer.addEventListener("progress", (event) => {
    const progress = event.detail ? event.detail.totalProgress : 0;
    const pct = Math.max(5, Math.min(100, Math.round(progress * 100)));
    if (progressFill) progressFill.style.width = `${pct}%`;
    if (progressLabel) {
      progressLabel.textContent = pct >= 100 ? "渲染材质中…" : `3D 手办拆箱中 ${pct}%`;
    }
    if (progress >= 1 && progressBar) {
      setTimeout(() => progressBar.classList.add("hide"), 220);
    }
  });

  viewer.addEventListener("load", () => {
    if (progressBar) progressBar.classList.add("hide");
  });

  figurineButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const slug = btn.dataset.model;
      if (slug && slug !== currentSlug) {
        selectFigurine(slug, { syncUrl: true, announce: true });
      }
    });
  });

  moodButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const mood = btn.dataset.mood;
      if (mood) selectMood(mood);
    });
  });

  if (btnPoke) {
    btnPoke.addEventListener("click", pokeFigurine);
  }

  if (btnRotate) {
    btnRotate.addEventListener("click", () => {
      const enabled = viewer.hasAttribute("auto-rotate");
      if (enabled) {
        viewer.removeAttribute("auto-rotate");
      } else {
        viewer.setAttribute("auto-rotate", "");
      }
      btnRotate.classList.toggle("is-active", !enabled);
      btnRotate.setAttribute("aria-pressed", !enabled ? "true" : "false");
    });
  }

  if (btnReset) {
    btnReset.addEventListener("click", () => {
      viewer.cameraOrbit = "auto auto auto";
      viewer.fieldOfView = "auto";
      if (typeof viewer.jumpCameraToGoal === "function") {
        viewer.jumpCameraToGoal();
      }
      showBubble("视角已回正！");
    });
  }

  if (btnShare) {
    btnShare.addEventListener("click", async () => {
      const url = window.location.href;
      try {
        await navigator.clipboard.writeText(url);
        btnShare.textContent = "已复制链接，快发给群友！";
      } catch (_err) {
        btnShare.textContent = url;
      }
      setTimeout(() => {
        btnShare.textContent = "复制当前手办链接";
      }, 2200);
    });
  }

  const params = new URLSearchParams(window.location.search);
  const initialSlug = params.get("model");
  selectFigurine(initialSlug && FIGURINES[initialSlug] ? initialSlug : "nai_drumstick", {
    syncUrl: false,
    announce: false,
  });
})();
