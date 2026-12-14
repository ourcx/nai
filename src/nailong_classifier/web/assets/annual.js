(() => {
  const loadingEl = document.getElementById("loading-state");
  const errorEl = document.getElementById("error-state");
  const errorMsgEl = document.getElementById("error-message");
  const deckEl = document.getElementById("deck");
  const topHudEl = document.getElementById("top-hud");
  const storyBarsEl = document.getElementById("story-bars");
  const hudYearEl = document.getElementById("hud-year");
  const hudUserEl = document.getElementById("hud-user");
  const swipeHintEl = document.getElementById("swipe-hint");
  const bgmBtn = document.getElementById("bgm-toggle");
  const toastEl = document.getElementById("toast");

  const modalEl = document.getElementById("poster-modal");
  const posterImgEl = document.getElementById("poster-preview-img");
  const posterDownloadEl = document.getElementById("poster-download-btn");
  const posterCloseBtn = document.getElementById("poster-close-btn");

  const esc = (v) =>
    String(v ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");

  const stripEmoji = (v) =>
    String(v ?? "")
      .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\uFE0F]/gu, "")
      .trim();

  const BASE_PREFIX = window.location.pathname.replace(/\/annual\/\d{4}.*$/, "");

  const mascotUrl = (isNaiwa, v = 1) => {
    const base = isNaiwa ? "naiwa-avatar" : "nailong-avatar";
    return v <= 1 ? `${BASE_PREFIX}/static/${base}.png` : `${BASE_PREFIX}/static/${base}-${v}.png`;
  };

  let toastTimer = null;
  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.add("hidden"), 2200);
  }

  /* ====== 1. 一幕一世界 Canvas 景深特效引擎（8 种截然不同的 2024 旷野特效） ====== */
  const worldFx = (() => {
    const canvas = document.getElementById("world-canvas");
    if (!canvas) return { setScene() {}, flyThrough() {}, burst() {} };
    const ctx = canvas.getContext("2d");
    let w = 0;
    let h = 0;
    let scene = "cover";
    let sceneFade = 1;
    let warpSpeed = 0;
    let warpFlash = 0;
    const warpItems = [];

    const FLOWER_COLORS = [
      { petal: "#f8b4f8", core: "#ff8528" },
      { petal: "#9188ff", core: "#ffb838" },
      { petal: "#ffffff", core: "#ff9e2c" },
      { petal: "#ffc2ec", core: "#ff6b35" },
      { petal: "#ff8c42", core: "#fff3b0" },
    ];

    const flowers = [];
    const clouds = [];
    const planes = [];
    const bubbles = [];
    const leaves = [];
    const dandelions = [];
    const grass = [];
    const stars = [];
    const meteors = [];
    const fireflies = [];
    const confetti = [];

    function resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = w * dpr;
      canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      grass.length = 0;
      for (let i = 0; i < 48; i += 1) {
        grass.push({
          x: (i / 47) * (w + 20) - 10,
          h: 26 + Math.random() * 42,
          phase: Math.random() * Math.PI * 2,
          lean: 7 + Math.random() * 11,
        });
      }
    }
    resize();
    window.addEventListener("resize", resize);

    for (let i = 0; i < 32; i += 1) {
      const pal = FLOWER_COLORS[i % FLOWER_COLORS.length];
      flowers.push({
        x: (Math.random() - 0.5) * 2.2,
        y: -0.1 + Math.random() * 1.45,
        z: 0.25 + Math.random() * 1.6,
        rot: Math.random() * Math.PI * 2,
        vrot: (Math.random() - 0.5) * 0.008,
        petal: pal.petal,
        core: pal.core,
        phase: Math.random() * Math.PI * 2,
      });
    }
    for (let i = 0; i < 6; i += 1) {
      clouds.push({
        x: Math.random() * w,
        y: 65 + i * 90,
        s: 0.7 + Math.random() * 0.8,
        v: 0.2 + Math.random() * 0.24,
      });
    }
    for (let i = 0; i < 3; i += 1) {
      planes.push({
        x: -60 - i * 160,
        y: 150 + i * 140,
        vx: 1.4 + i * 0.35,
        vy: -0.45 - i * 0.1,
        trail: [],
      });
    }
    for (let i = 0; i < 28; i += 1) {
      bubbles.push({
        x: Math.random() * w,
        y: Math.random() * h,
        r: 8 + Math.random() * 26,
        vy: 0.45 + Math.random() * 0.9,
        phase: Math.random() * Math.PI * 2,
        warm: i % 2 === 0,
      });
    }
    for (let i = 0; i < 30; i += 1) {
      leaves.push({
        x: Math.random() * w,
        y: Math.random() * h,
        size: 10 + Math.random() * 14,
        vx: 0.6 + Math.random() * 1.0,
        vy: 0.7 + Math.random() * 0.9,
        rot: Math.random() * Math.PI * 2,
        vrot: (Math.random() - 0.5) * 0.04,
        kind: i % 3 === 0 ? "sakura" : "ginkgo",
      });
    }
    for (let i = 0; i < 22; i += 1) {
      dandelions.push({
        x: Math.random() * w,
        y: Math.random() * h,
        s: 0.7 + Math.random() * 0.7,
        vx: 0.35 + Math.random() * 0.45,
        vy: -0.25 - Math.random() * 0.35,
        phase: Math.random() * Math.PI * 2,
      });
    }
    for (let i = 0; i < 56; i += 1) {
      stars.push({
        x: Math.random() * w,
        y: Math.random() * h * 0.78,
        r: 0.8 + Math.random() * 1.9,
        phase: Math.random() * Math.PI * 2,
      });
    }
    for (let i = 0; i < 26; i += 1) {
      fireflies.push({
        x: Math.random() * w,
        y: Math.random() * h,
        r: 2 + Math.random() * 3.5,
        ang: Math.random() * Math.PI * 2,
        speed: 0.35 + Math.random() * 0.55,
        phase: Math.random() * Math.PI * 2,
      });
    }

    function drawPuffyFlower(cx, cy, radius, rot, petalColor, coreColor, alpha) {
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.translate(cx, cy);
      ctx.rotate(rot);
      ctx.fillStyle = petalColor;
      for (let i = 0; i < 5; i += 1) {
        const a = (i / 5) * Math.PI * 2;
        ctx.beginPath();
        ctx.arc(Math.cos(a) * radius * 0.52, Math.sin(a) * radius * 0.52, radius * 0.46, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = coreColor;
      ctx.beginPath();
      ctx.ellipse(0, 0, radius * 0.26, radius * 0.2, 0.3, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    function drawCloud(c, alpha = 0.52) {
      ctx.save();
      ctx.translate(c.x, c.y);
      ctx.scale(c.s, c.s);
      ctx.fillStyle = `rgba(255,255,255,${alpha})`;
      ctx.beginPath();
      ctx.arc(0, 0, 26, 0, Math.PI * 2);
      ctx.arc(28, -10, 34, 0, Math.PI * 2);
      ctx.arc(60, 0, 24, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    function drawPaperPlane(p) {
      if (p.trail.length > 2) {
        ctx.save();
        ctx.strokeStyle = "rgba(255,255,255,0.52)";
        ctx.lineWidth = 1.6;
        ctx.setLineDash([5, 6]);
        ctx.beginPath();
        ctx.moveTo(p.trail[0].x, p.trail[0].y);
        for (let i = 1; i < p.trail.length; i += 1) {
          ctx.lineTo(p.trail[i].x, p.trail[i].y);
        }
        ctx.stroke();
        ctx.restore();
      }
      const ang = Math.atan2(p.vy, p.vx);
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(ang);
      ctx.fillStyle = "rgba(255,255,255,0.92)";
      ctx.beginPath();
      ctx.moveTo(18, 0);
      ctx.lineTo(-14, -10);
      ctx.lineTo(-8, 0);
      ctx.lineTo(-14, 10);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    function drawDandelion(d, now) {
      ctx.save();
      ctx.translate(d.x, d.y);
      ctx.rotate(Math.sin(now * 0.002 + d.phase) * 0.35);
      ctx.scale(d.s, d.s);
      ctx.strokeStyle = "rgba(255,255,255,0.72)";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(0, 14);
      ctx.stroke();
      for (let i = -3; i <= 3; i += 1) {
        const a = (i / 3) * 0.9 - Math.PI / 2;
        ctx.beginPath();
        ctx.moveTo(0, 0);
        ctx.lineTo(Math.cos(a) * 10, Math.sin(a) * 10);
        ctx.stroke();
      }
      ctx.fillStyle = "rgba(255,255,255,0.9)";
      ctx.beginPath();
      ctx.arc(0, 14, 2, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    function drawLeaf(lf) {
      ctx.save();
      ctx.translate(lf.x, lf.y);
      ctx.rotate(lf.rot);
      if (lf.kind === "ginkgo") {
        // 手绘金色银杏扇叶
        ctx.fillStyle = "rgba(255,204,64,0.82)";
        ctx.beginPath();
        ctx.moveTo(0, lf.size * 0.6);
        ctx.arc(0, 0, lf.size, -Math.PI * 0.85, -Math.PI * 0.15);
        ctx.closePath();
        ctx.fill();
      } else {
        // 粉樱花瓣
        ctx.fillStyle = "rgba(255,182,213,0.85)";
        ctx.beginPath();
        ctx.ellipse(0, 0, lf.size * 0.65, lf.size * 0.38, 0.4, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    function flyThrough(hintScene) {
      warpSpeed = 0.068;
      warpFlash = 0.42;
      const kind = hintScene || scene;
      for (let i = 0; i < 24; i += 1) {
        const pal = FLOWER_COLORS[i % FLOWER_COLORS.length];
        warpItems.push({
          kind,
          ang: Math.random() * Math.PI * 2,
          spread: 0.25 + Math.random() * 0.95,
          z: 1.55 + Math.random() * 1.1,
          vz: 0.055 + Math.random() * 0.045,
          rot: Math.random() * Math.PI * 2,
          vrot: (Math.random() - 0.5) * 0.14,
          petal: pal.petal,
          core: pal.core,
          warm: i % 2 === 0,
        });
      }
    }

    function drawWarpLayer() {
      const cx = w * 0.5;
      const cy = h * 0.48;

      // 径向穿梭速度光丝 + 穿镜柔光
      if (warpFlash > 0.01) {
        ctx.save();
        const g = ctx.createRadialGradient(cx, cy, 10, cx, cy, Math.max(w, h) * 0.65);
        g.addColorStop(0, `rgba(255,255,255,${(warpFlash * 0.55).toFixed(3)})`);
        g.addColorStop(1, "rgba(255,255,255,0)");
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);

        ctx.strokeStyle = `rgba(255,255,255,${(warpFlash * 0.62).toFixed(3)})`;
        ctx.lineWidth = 1.6;
        for (let i = 0; i < 20; i += 1) {
          const a = (i / 20) * Math.PI * 2 + warpFlash;
          const r1 = 42 + (1 - warpFlash) * 90;
          const r2 = r1 + 90 + warpFlash * 120;
          ctx.beginPath();
          ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
          ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
          ctx.stroke();
        }
        ctx.restore();
        warpFlash *= 0.9;
      }

      // 3D 放大冲屏穿梭物件
      for (let i = warpItems.length - 1; i >= 0; i -= 1) {
        const it = warpItems[i];
        it.z -= it.vz;
        it.rot += it.vrot;
        if (it.z <= 0.12) {
          warpItems.splice(i, 1);
          continue;
        }
        const persp = 1 / it.z;
        const dist = it.spread * Math.min(w, h) * 0.42 * persp;
        const sx = cx + Math.cos(it.ang) * dist;
        const sy = cy + Math.sin(it.ang) * dist;
        const size = Math.min(88, 18 * persp);
        const alpha = Math.min(0.92, it.z < 0.35 ? it.z / 0.35 : (2.6 - it.z) * 0.85);

        if (it.kind === "cover" || it.kind === "lilac") {
          drawPuffyFlower(sx, sy, size, it.rot, it.petal, it.core, alpha);
        } else if (it.kind === "clouds") {
          drawCloud({ x: sx - size * 0.6, y: sy, s: size / 32 }, alpha * 0.72);
        } else if (it.kind === "bubbles") {
          ctx.save();
          ctx.globalAlpha = alpha;
          ctx.beginPath();
          ctx.arc(sx, sy, size * 0.75, 0, Math.PI * 2);
          ctx.fillStyle = it.warm ? "rgba(255,190,82,0.35)" : "rgba(52,211,153,0.35)";
          ctx.fill();
          ctx.strokeStyle = "rgba(255,255,255,0.8)";
          ctx.lineWidth = 1.6;
          ctx.stroke();
          ctx.restore();
        } else if (it.kind === "leaves") {
          ctx.save();
          ctx.globalAlpha = alpha;
          drawLeaf({ x: sx, y: sy, size: size * 0.85, rot: it.rot, kind: it.warm ? "ginkgo" : "sakura" });
          ctx.restore();
        } else if (it.kind === "meadow") {
          ctx.save();
          ctx.globalAlpha = alpha;
          drawDandelion({ x: sx, y: sy, s: size / 18, phase: it.rot }, performance.now());
          ctx.restore();
        } else {
          // 星空 / 萤火虫 / 终章：发光四角星芒穿梭
          ctx.save();
          ctx.globalAlpha = alpha;
          ctx.translate(sx, sy);
          ctx.rotate(it.rot);
          ctx.fillStyle = it.warm ? "#ffe072" : "#ffffff";
          ctx.beginPath();
          ctx.moveTo(0, -size * 0.7);
          ctx.quadraticCurveTo(0, 0, size * 0.7, 0);
          ctx.quadraticCurveTo(0, 0, 0, size * 0.7);
          ctx.quadraticCurveTo(0, 0, -size * 0.7, 0);
          ctx.quadraticCurveTo(0, 0, 0, -size * 0.7);
          ctx.fill();
          ctx.restore();
        }
      }
    }

    function burst() {
      const cols = ["#ffe066", "#ff6b6b", "#5ef2b6", "#ffffff", "#fda4af"];
      for (let i = 0; i < 64; i += 1) {
        const a = Math.random() * Math.PI * 2;
        const sp = 2.4 + Math.random() * 5.2;
        confetti.push({
          x: w * 0.5,
          y: h * 0.36,
          vx: Math.cos(a) * sp,
          vy: Math.sin(a) * sp - 2.4,
          size: 4 + Math.random() * 5,
          color: cols[i % cols.length],
          rot: Math.random() * Math.PI,
          vrot: (Math.random() - 0.5) * 0.2,
          life: 1,
        });
      }
    }

    function loop(now) {
      ctx.clearRect(0, 0, w, h);
      warpSpeed *= 0.93;
      if (warpSpeed < 0.001) warpSpeed = 0;
      sceneFade = Math.min(1, sceneFade + 0.045);
      ctx.save();
      ctx.globalAlpha = sceneFade;

      if (scene === "cover" || scene === "lilac") {
        // 场景 A：3D 景深胖五瓣花海 + 柔白云朵
        for (const c of clouds) {
          c.x += c.v + warpSpeed * 28;
          if (c.x > w + 120) c.x = -120;
          drawCloud(c, 0.48);
        }
        flowers.sort((a, b) => b.z - a.z);
        const cx = w * 0.5;
        const horizonY = scene === "cover" ? h * 0.58 : h * 0.7;
        for (const f of flowers) {
          f.rot += f.vrot + warpSpeed * 0.55;
          f.z -= 0.0015 + warpSpeed;
          if (f.z <= 0.14) {
            f.z = 1.75;
            f.x = (Math.random() - 0.5) * 2.2;
            f.y = -0.15 + Math.random() * 1.5;
          }
          const persp = 1 / f.z;
          const sx = cx + f.x * w * 0.44 * persp;
          const sy = horizonY + (f.y - 0.35) * h * 0.36 * persp + Math.sin(now * 0.0015 + f.phase) * 5;
          const radius = Math.min(70, Math.max(8, 22 * persp));
          const baseAlpha = scene === "cover" ? 0.92 : 0.52;
          const fade = f.z < 0.3 ? f.z / 0.3 : f.z > 1.55 ? (1.8 - f.z) / 0.25 : 1;
          drawPuffyFlower(sx, sy, radius, f.rot, f.petal, f.core, Math.max(0, baseAlpha * fade));
        }
      } else if (scene === "clouds") {
        // 场景 B：晴空云海 + 纸飞机带虚线航迹斜穿屏幕
        for (const c of clouds) {
          c.x += c.v * 1.4 + warpSpeed * 40;
          if (c.x > w + 130) c.x = -130;
          drawCloud(c, 0.62);
        }
        for (const p of planes) {
          p.x += p.vx + warpSpeed * 55;
          p.y += p.vy + Math.sin(now * 0.003 + p.x * 0.01) * 0.45;
          p.trail.push({ x: p.x, y: p.y });
          if (p.trail.length > 26) p.trail.shift();
          if (p.x > w + 80 || p.y < -60) {
            p.x = -50;
            p.y = h * (0.45 + Math.random() * 0.4);
            p.trail = [];
          }
          drawPaperPlane(p);
        }
      } else if (scene === "bubbles") {
        // 场景 C：奶油金 & 翡翠绿立体高光气泡上升
        for (const b of bubbles) {
          b.y -= b.vy + warpSpeed * 45;
          b.x += Math.sin(now * 0.0018 + b.phase) * 0.45;
          if (b.y < -b.r * 2) {
            b.y = h + b.r * 2;
            b.x = Math.random() * w;
          }
          ctx.save();
          ctx.beginPath();
          ctx.arc(b.x, b.y, b.r, 0, Math.PI * 2);
          ctx.fillStyle = b.warm ? "rgba(255,180,68,0.22)" : "rgba(52,211,153,0.22)";
          ctx.fill();
          ctx.strokeStyle = "rgba(255,255,255,0.58)";
          ctx.lineWidth = 1.4;
          ctx.stroke();
          ctx.beginPath();
          ctx.arc(b.x - b.r * 0.3, b.y - b.r * 0.3, b.r * 0.22, 0, Math.PI * 2);
          ctx.fillStyle = "rgba(255,255,255,0.75)";
          ctx.fill();
          ctx.restore();
        }
      } else if (scene === "leaves") {
        // 场景 D：秋日银杏扇叶 + 粉樱花瓣旋转飘落
        const wind = Math.sin(now * 0.0012) * 0.6;
        for (const lf of leaves) {
          lf.x += lf.vx + wind + warpSpeed * 40;
          lf.y += lf.vy + warpSpeed * 22;
          lf.rot += lf.vrot;
          if (lf.y > h + 24 || lf.x > w + 24) {
            lf.y = -20;
            lf.x = Math.random() * w * 0.9;
          }
          drawLeaf(lf);
        }
      } else if (scene === "night") {
        // 场景 E：深蓝夜空同心星轨 + 弯月 + 流星雨
        const cx = w * 0.78;
        const cy = h * 0.22;
        ctx.save();
        ctx.strokeStyle = "rgba(255,255,255,0.08)";
        ctx.lineWidth = 1;
        for (let r = 60; r <= 240; r += 45) {
          const rot = now * 0.00018 * (r % 90 === 0 ? 1 : -1);
          ctx.beginPath();
          ctx.arc(cx, cy, r, rot, rot + Math.PI * 1.25);
          ctx.stroke();
        }
        // 柔和弯月
        ctx.fillStyle = "rgba(255,238,175,0.9)";
        ctx.beginPath();
        ctx.arc(cx, cy, 22, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#0e1538";
        ctx.beginPath();
        ctx.arc(cx + 8, cy - 5, 20, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();

        for (const s of stars) {
          const a = 0.25 + 0.65 * (0.5 + 0.5 * Math.sin(now * 0.0025 + s.phase));
          ctx.fillStyle = `rgba(255,248,220,${a.toFixed(3)})`;
          ctx.beginPath();
          ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
          ctx.fill();
        }
        if (Math.random() < 0.025 && meteors.length < 3) {
          meteors.push({
            x: Math.random() * w * 0.9,
            y: Math.random() * h * 0.32,
            vx: 8,
            vy: 3.8,
            life: 1,
          });
        }
        for (let i = meteors.length - 1; i >= 0; i -= 1) {
          const m = meteors[i];
          m.x += m.vx;
          m.y += m.vy;
          m.life -= 0.028;
          if (m.life <= 0) {
            meteors.splice(i, 1);
            continue;
          }
          ctx.strokeStyle = `rgba(255,244,200,${m.life.toFixed(2)})`;
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.moveTo(m.x, m.y);
          ctx.lineTo(m.x - m.vx * 6, m.y - m.vy * 6);
          ctx.stroke();
        }
      } else if (scene === "meadow") {
        // 场景 F：蒲公英随风轻飞 + 底部摇曳青草丝
        for (const d of dandelions) {
          d.x += d.vx + Math.sin(now * 0.0014 + d.phase) * 0.4 + warpSpeed * 38;
          d.y += d.vy;
          if (d.x > w + 20 || d.y < -20) {
            d.x = -12;
            d.y = h * (0.3 + Math.random() * 0.7);
          }
          drawDandelion(d, now);
        }
        const wind = Math.sin(now * 0.002);
        ctx.strokeStyle = "rgba(255,255,255,0.45)";
        ctx.lineWidth = 1.8;
        ctx.lineCap = "round";
        for (const g of grass) {
          const sway = (wind + Math.sin(now * 0.0025 + g.phase) * 0.5) * g.lean;
          ctx.beginPath();
          ctx.moveTo(g.x, h + 4);
          ctx.quadraticCurveTo(g.x + sway * 0.5, h - g.h * 0.55, g.x + sway, h - g.h);
          ctx.stroke();
        }
      } else if (scene === "fireflies") {
        // 场景 G：仲夏暖夜金色萤火虫漫游
        for (const ff of fireflies) {
          ff.ang += (Math.random() - 0.5) * 0.14;
          ff.x += Math.cos(ff.ang) * ff.speed;
          ff.y += Math.sin(ff.ang) * ff.speed - warpSpeed * 28;
          if (ff.x < -10) ff.x = w + 10;
          if (ff.x > w + 10) ff.x = -10;
          if (ff.y < -10) ff.y = h + 10;
          if (ff.y > h + 10) ff.y = -10;
          const glow = 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(now * 0.004 + ff.phase));
          const g = ctx.createRadialGradient(ff.x, ff.y, 0, ff.x, ff.y, ff.r * 5);
          g.addColorStop(0, `rgba(255,232,128,${glow.toFixed(2)})`);
          g.addColorStop(1, "rgba(255,232,128,0)");
          ctx.fillStyle = g;
          ctx.beginPath();
          ctx.arc(ff.x, ff.y, ff.r * 5, 0, Math.PI * 2);
          ctx.fill();
        }
      } else if (scene === "sunset") {
        // 场景 H：终章流动极光丝带 + 盛典彩屑
        ctx.save();
        for (let band = 0; band < 3; band += 1) {
          ctx.beginPath();
          const baseY = h * (0.28 + band * 0.14);
          for (let x = 0; x <= w; x += 12) {
            const y = baseY + Math.sin(x * 0.012 + now * 0.0014 + band * 1.8) * 28;
            if (x === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          }
          ctx.strokeStyle =
            band === 0
              ? "rgba(255,224,102,0.22)"
              : band === 1
                ? "rgba(255,158,200,0.2)"
                : "rgba(146,232,255,0.18)";
          ctx.lineWidth = 28;
          ctx.lineCap = "round";
          ctx.stroke();
        }
        ctx.restore();
      }

      ctx.restore();

      // 3D 放大穿梭过渡层（叠加在场景切换之上）
      drawWarpLayer();

      // 终章礼花彩屑叠加层
      for (let i = confetti.length - 1; i >= 0; i -= 1) {
        const c = confetti[i];
        c.x += c.vx;
        c.y += c.vy;
        c.vy += 0.1;
        c.rot += c.vrot;
        c.life -= 0.013;
        if (c.life <= 0) {
          confetti.splice(i, 1);
          continue;
        }
        ctx.save();
        ctx.globalAlpha = Math.max(0, c.life);
        ctx.translate(c.x, c.y);
        ctx.rotate(c.rot);
        ctx.fillStyle = c.color;
        ctx.fillRect(-c.size / 2, -c.size / 2, c.size, c.size * 0.6);
        ctx.restore();
      }

      requestAnimationFrame(loop);
    }
    requestAnimationFrame(loop);

    return {
      setScene(next) {
        if (next !== scene) {
          const prev = scene;
          scene = next;
          sceneFade = 0.15;
          flyThrough(prev);
        }
      },
      flyThrough,
      burst,
    };
  })();

  /* ====== 2. 治愈系八音盒 BGM ====== */
  const bgm = (() => {
    let ctx = null;
    let timer = null;
    let playing = false;
    let step = 0;
    const notes = [523.25, 659.25, 783.99, 1046.5, 880.0, 783.99, 659.25, 587.33];
    const bass = [261.63, 196.0, 220.0, 174.61];

    function play(freq, dur, peak) {
      if (!ctx) return;
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.exponentialRampToValueAtTime(peak, now + 0.04);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + dur);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + dur + 0.05);
    }

    function start() {
      if (playing) return;
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!ctx) ctx = new AC();
      if (ctx.state === "suspended") ctx.resume();
      playing = true;
      bgmBtn.classList.add("is-playing");
      const loop = () => {
        if (!playing) return;
        play(notes[step % notes.length], 1.2, 0.04);
        if (step % 2 === 0) play(bass[Math.floor(step / 2) % bass.length], 2.1, 0.025);
        step += 1;
        timer = setTimeout(loop, 640);
      };
      loop();
    }

    function stop() {
      playing = false;
      bgmBtn.classList.remove("is-playing");
      clearTimeout(timer);
    }

    return {
      toggle() {
        if (playing) stop();
        else start();
      },
      ensure() {
        if (!playing) start();
      },
      chime() {
        if (playing) play(987.77, 0.28, 0.024);
      },
    };
  })();

  function animateNumbers(slide) {
    slide.querySelectorAll("[data-count]").forEach((el) => {
      const target = Number(el.dataset.count || 0);
      const dec = Number(el.dataset.dec || 0);
      const suffix = el.dataset.suffix || "";
      const start = performance.now();
      const dur = 860;
      function frame(now) {
        const p = Math.min(1, (now - start) / dur);
        const eased = 1 - Math.pow(1 - p, 3);
        el.textContent = `${(target * eased).toFixed(dec)}${suffix}`;
        if (p < 1) requestAnimationFrame(frame);
        else el.textContent = `${target.toFixed(dec)}${suffix}`;
      }
      requestAnimationFrame(frame);
    });
  }

  function buildBareMonths(monthly) {
    const arr = Array.isArray(monthly) ? monthly : new Array(12).fill(0);
    let peakMonth = 1;
    let peakVal = -1;
    arr.forEach((v, i) => {
      if (v > peakVal) {
        peakVal = v;
        peakMonth = i + 1;
      }
    });
    const maxVal = Math.max(1, ...arr);
    const cols = arr
      .map((v, i) => {
        const pct = v > 0 ? Math.max(16, Math.round((v / maxVal) * 100)) : 8;
        return `<div class="bm-col"><div class="bm-bar" data-pct="${pct}"></div><span class="bm-lbl">${i + 1}</span></div>`;
      })
      .join("");
    return { html: `<div class="bare-months">${cols}</div>`, peakMonth, peakVal };
  }

  function buildBareHours(hourly, peakHour) {
    const arr = Array.isArray(hourly) ? hourly : new Array(24).fill(0);
    const maxVal = Math.max(1, ...arr);
    const cols = arr
      .map((v, h) => {
        const pct = v > 0 ? Math.max(16, Math.round((v / maxVal) * 100)) : 8;
        const cls = h === peakHour && v > 0 ? "bh-bar is-peak" : v > 0 ? "bh-bar has-v" : "bh-bar";
        return `<div class="${cls}" data-pct="${pct}"></div>`;
      })
      .join("");
    return `
      <div class="bare-hours">${cols}</div>
      <div class="bare-axis"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>23:00</span></div>
    `;
  }

  function renderPersonalSlides(r) {
    const hero = r.milk_name || r.display_name || "神秘奶友";
    const isNaiwa = (r.naiwa_count || 0) > (r.nailong_count || 0);
    const milkTotal = r.nailong_count + r.naiwa_count;
    const nlPct = milkTotal > 0 ? Math.round((r.nailong_count / milkTotal) * 100) : 50;
    const nwPct = milkTotal > 0 ? 100 - nlPct : 50;
    const firstDate = r.first_seen_at ? r.first_seen_at.slice(0, 10) : `${r.year} 年`;
    const peakHourStr =
      r.peak_hour !== null && r.peak_hour !== undefined
        ? `${String(r.peak_hour).padStart(2, "0")}:00`
        : "深夜时分";
    const mData = buildBareMonths(r.monthly_counts);
    const hl = r.top_discovered_asset || r.rarest_discovered_asset;

    const letterLines = [
      `今年我们一起走过了 ${r.companion_days} 天，你在群里发出了 ${r.total_observations} 张图，其中 ${r.discovered_count} 张由你首发入典。`,
    ];
    if (r.best_partner) {
      letterLines.push(`这一年和你最有缘的奶搭子是「${r.best_partner.partner_name}」，你们配对 ${r.best_partner.pair_count} 次，平均默契 ${r.best_partner.avg_compatibility}%。`);
    }
    if (r.guess_wins > 0 || r.fortune_days > 0) {
      const bits = [];
      if (r.guess_wins > 0) bits.push(`猜图赢了 ${r.guess_wins} 局`);
      if (r.fortune_days > 0) bits.push(`抽了 ${r.fortune_days} 天奶签`);
      letterLines.push(`除了斗图，你还${bits.join("、")}，让群里热闹了好多。`);
    }
    letterLines.push(r.roast_comment.replace(/^「|」$/g, ""));

    const socialLines = [];
    if (r.best_partner) socialLines.push(["年度奶搭子", `${r.best_partner.partner_name} · ${r.best_partner.pair_count}次`]);
    if (r.inviter_name) socialLines.push(["引路奶亲", r.inviter_name]);
    if (r.invited_count > 0) socialLines.push(["年度拉新", `${r.invited_count} 位新人`]);
    socialLines.push(["盲盒猜图", `${r.guess_wins} 场胜利`]);
    socialLines.push(["玄学奶签", `${r.fortune_days} 天`]);
    if (r.drift_sent_count > 0 || r.drift_comment_count > 0) {
      socialLines.push(["奶海漂流瓶", `寄信 ${r.drift_sent_count} · 批注 ${r.drift_comment_count}`]);
    }

    return [
      // 0. 封面（1:1 致敬 2024 网易云真机构图）
      `
      <section class="slide" data-scene="cover">
        <div class="cover-poem rv d1">
          <div class="cover-en">Life is a vast wilderness<br />And so is milk</div>
          <div class="cover-zh">人生是旷野<br />奶家也是</div>
        </div>
        <div class="cover-cast rv d2">
          <img class="cast-char cast-a" src="${mascotUrl(false, 2)}" alt="奶龙" />
          <img class="cast-char cast-b" src="${mascotUrl(true, 3)}" alt="奶蛙" />
          <img class="cast-char cast-c" src="${mascotUrl(isNaiwa, 1)}" alt="主角小人" />
        </div>
        <div class="cover-footer rv d3">
          <div class="cover-mega-title">${esc(r.year)}<br />年度奶家<br />报告</div>
          <div class="cover-action-col">
            <button type="button" class="red-circle-btn js-enter" aria-label="点击开启">→</button>
            <span class="red-circle-label">点击开启</span>
          </div>
        </div>
      </section>
      `,

      // 1. 相伴与初遇（晴空云海 + 纸飞机航迹）
      `
      <section class="slide" data-scene="clouds">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 01</span>
          <p class="story-serif rv d2">自 ${esc(firstDate)} 相遇<br />奶龙已经陪你走过</p>
          <div class="story-huge rv d3" data-count="${r.companion_days}" data-suffix=" 天">0 天</div>
          <p class="story-sub rv d4">
            这一年，你在所有奶龙群里共留下 <strong>${r.total_observations}</strong> 次鉴图瞬间，活跃了 <strong>${r.active_days}</strong> 天。
            ${r.busiest_day ? `<br /><strong>${esc(r.busiest_day)}</strong> 是你最上头的一天，单日发出 <strong>${r.busiest_day_count}</strong> 张图。` : ""}
          </p>
        </div>
        <div class="roam-stage rv d5">
          <img class="roam-char" src="${mascotUrl(isNaiwa, 4)}" alt="漫游小人" />
          <img class="roam-char alt" src="${mascotUrl(!isNaiwa, 5)}" alt="同伴小人" />
        </div>
      </section>
      `,

      // 2. 含奶基因（奶油翡翠气泡上升）
      `
      <section class="slide" data-scene="bubbles">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 02</span>
          <p class="story-serif rv d2">你的旷野里<br />含奶浓度高达</p>
          <div class="story-huge rv d3" data-count="${Number(r.milk_percent).toFixed(1)}" data-dec="1" data-suffix="%">0%</div>
          <p class="story-sub rv d3">经鉴定为 <strong>「${esc(r.faction)}」</strong> · ${esc(stripEmoji(r.faction_badge))}</p>
          <div class="bare-meter rv d4">
            <div class="bare-track">
              <div class="bare-nl" data-pct="${nlPct}"></div>
              <div class="bare-nw" data-pct="${nwPct}"></div>
            </div>
            <div class="bare-legend">
              <span><i class="dot-nl"></i>奶龙 ${r.nailong_count} 张 (${milkTotal ? nlPct : 0}%)</span>
              <span><i class="dot-nw"></i>奶蛙 ${r.naiwa_count} 张 (${milkTotal ? nwPct : 0}%)</span>
            </div>
          </div>
        </div>
        <div class="roam-stage rv d5">
          <img class="roam-char" src="${mascotUrl(isNaiwa, 2)}" alt="奶家小人" />
        </div>
      </section>
      `,

      // 3. 四季浪潮（银杏扇叶与樱花飘落）
      `
      <section class="slide" data-scene="leaves">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 03</span>
          <p class="story-serif rv d2">在十二个月的风里<br /><strong>${mData.peakMonth} 月</strong>是你最热烈的一季</p>
          <p class="story-sub rv d3">
            ${mData.peakVal > 0 ? `那个月你在群里发出了 <strong>${mData.peakVal}</strong> 张图，快乐随风蔓延。` : "你的足迹温柔地散落在四季之中。"}
          </p>
        </div>
        <div class="rv d4">${mData.html}</div>
        <div class="roam-stage rv d5">
          <img class="roam-char alt" src="${mascotUrl(isNaiwa, 6)}" alt="四季小人" />
        </div>
      </section>
      `,

      // 4. 旷野星空（深蓝夜空 + 偶发流星 + 24h 星光柱）
      `
      <section class="slide" data-scene="night">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 04</span>
          <p class="story-serif rv d2">${esc(r.time_persona)}</p>
          <div class="story-huge rv d3">${peakHourStr}</div>
          <p class="story-sub rv d4">星光不问赶路人，在无数个屏幕亮起的时刻，奶龙一直都在。</p>
        </div>
        <div class="rv d4">${buildBareHours(r.hourly_counts, r.peak_hour)}</div>
      </section>
      `,

      // 5. 图鉴开拓者（无框飘浮神图）
      `
      <section class="slide" data-scene="meadow">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 05</span>
          <p class="story-serif rv d2">这一年，你亲手为图鉴<br />首发入典了</p>
          <div class="story-huge rv d3" data-count="${r.discovered_count}" data-suffix=" 张">0 张</div>
        </div>
        ${
          hl
            ? `<div class="floating-meme rv d4 js-stamp-row">
                 <img class="js-safe-img" src="${BASE_PREFIX}/media/${hl.asset_id}/original" alt="年度代表首发" />
                 <span class="floating-meme-cap">年度最出圈首发 · 全库被围观 ${hl.seen_count} 次</span>
               </div>`
            : `<div class="roam-stage rv d4"><img class="roam-char" src="${mascotUrl(isNaiwa, 7)}" alt="小人" /></div>`
        }
      </section>
      `,

      // 6. 奶家羁绊与游乐场（仲夏暖夜萤火虫）
      `
      <section class="slide" data-scene="fireflies">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 06</span>
          <p class="story-serif rv d2">在奶家的旷野里<br />你留下的每一次相遇</p>
          <div class="bare-lines rv d3">
            ${socialLines.map(([k, v]) => `<div class="bare-line"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("")}
          </div>
        </div>
        <div class="roam-stage rv d4">
          <img class="roam-char alt" src="${mascotUrl(false, 3)}" alt="奶龙" />
          <img class="roam-char alt" src="${mascotUrl(true, 4)}" alt="奶蛙" />
        </div>
      </section>
      `,

      // 7. 来自奶龙的亲启信
      `
      <section class="slide" data-scene="lilac">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 07</span>
          <p class="story-serif rv d2">${isNaiwa ? "奶蛙" : "奶龙"}给你留了一封信</p>
        </div>
        <div class="letter-wrap rv d3">
          <div class="letter-trigger js-envelope">
            <p class="story-sub">致 <strong>${esc(hero)}</strong> · 点击右侧红色按钮拆封阅读</p>
            <button type="button" class="red-circle-btn js-open-letter" aria-label="拆开信封">启</button>
          </div>
          <div class="letter-sheet hidden js-letter-paper">
            <h3>亲爱的 ${esc(hero)}：</h3>
            <p>${letterLines.map((l) => esc(l)).join("<br /><br />")}</p>
            <div class="letter-sign">—— ${isNaiwa ? "小奶蛙" : "大奶龙"} · ${esc(r.year)}</div>
          </div>
        </div>
      </section>
      `,

      // 8. 终章无框盛典（流动极光 + 礼花）
      `
      <section class="slide" data-scene="sunset" data-finale="1">
        <div class="finale-top">
          <span class="story-meta rv d1">${esc(r.year)} ANNUAL PERSONA</span>
          <div class="finale-title rv d2">「${esc(r.title)}」</div>
          <p class="story-sub rv d3">${esc(r.title_subtitle)}</p>
          <div class="finale-tags rv d3">${(r.tags || []).map((t) => `<span># ${esc(stripEmoji(t))}</span>`).join("")}</div>
        </div>
        <div class="roam-stage rv d4">
          <img class="roam-char" src="${mascotUrl(isNaiwa, 8)}" alt="终章小人" />
        </div>
        <div class="finale-bar rv d5">
          <div class="finale-links">
            <button type="button" class="text-link-btn js-copy-quote">复制晒图文案 →</button>
            <button type="button" class="text-link-btn js-replay">重新漫游一遍 ↺</button>
          </div>
          <div class="cover-action-col">
            <button type="button" class="red-circle-btn js-open-poster" aria-label="保存纪念卡">存</button>
            <span class="red-circle-label">保存纪念卡</span>
          </div>
        </div>
      </section>
      `,
    ];
  }

  function renderGroupSlides(r) {
    const isNaiwa = (r.naiwa_count || 0) > (r.nailong_count || 0);
    const milkTotal = r.nailong_count + r.naiwa_count;
    const nlPct = milkTotal > 0 ? Math.round((r.nailong_count / milkTotal) * 100) : 50;
    const nwPct = milkTotal > 0 ? 100 - nlPct : 50;
    const mData = buildBareMonths(r.monthly_counts);
    const peakHourStr =
      r.peak_hour !== null && r.peak_hour !== undefined
        ? `${String(r.peak_hour).padStart(2, "0")}:00`
        : "热闹时刻";

    const honorLines = [];
    if (r.top_senders?.length) honorLines.push(["发图王", r.top_senders.slice(0, 3).map((x) => `${x.name}(${x.value})`).join(" / ")]);
    if (r.top_hunters?.length) honorLines.push(["首发猎人", r.top_hunters.slice(0, 3).map((x) => `${x.name}(${x.value})`).join(" / ")]);
    if (r.top_guessers?.length) honorLines.push(["猜图战神", r.top_guessers.slice(0, 3).map((x) => `${x.name}(${x.value}胜)`).join(" / ")]);
    if (r.top_pairs?.length) {
      const cp = r.top_pairs[0];
      honorLines.push(["天选 CP", `${cp.left_name} × ${cp.right_name} (${cp.pair_count}次)`]);
    }
    if (!honorLines.length) honorLines.push(["名人堂", "虚位以待，明年一起冲榜"]);

    return [
      `
      <section class="slide" data-scene="cover">
        <div class="cover-poem rv d1">
          <div class="cover-en">Life is a vast wilderness<br />And so is our group</div>
          <div class="cover-zh">群聊是旷野<br />奶家也是</div>
        </div>
        <div class="cover-cast rv d2">
          <img class="cast-char cast-a" src="${mascotUrl(false, 2)}" alt="奶龙" />
          <img class="cast-char cast-b" src="${mascotUrl(true, 3)}" alt="奶蛙" />
          <img class="cast-char cast-c" src="${mascotUrl(isNaiwa, 1)}" alt="主角" />
        </div>
        <div class="cover-footer rv d3">
          <div class="cover-mega-title">${esc(r.year)}<br />本群奶家<br />报告</div>
          <div class="cover-action-col">
            <button type="button" class="red-circle-btn js-enter" aria-label="点击开启">→</button>
            <span class="red-circle-label">点击开启</span>
          </div>
        </div>
      </section>
      `,
      `
      <section class="slide" data-scene="bubbles">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 01</span>
          <p class="story-serif rv d2">全群 ${r.member_count} 位奶家人<br />共同创造了</p>
          <div class="story-huge rv d3" data-count="${r.total_observations}" data-suffix=" 张">0 张</div>
          <p class="story-sub rv d3">全群含奶浓度 <strong>${Number(r.milk_percent).toFixed(1)}%</strong> · 活跃 <strong>${r.active_days}</strong> 天</p>
          <div class="bare-meter rv d4">
            <div class="bare-track">
              <div class="bare-nl" data-pct="${nlPct}"></div>
              <div class="bare-nw" data-pct="${nwPct}"></div>
            </div>
            <div class="bare-legend">
              <span><i class="dot-nl"></i>奶龙 ${r.nailong_count} 张 (${milkTotal ? nlPct : 0}%)</span>
              <span><i class="dot-nw"></i>奶蛙 ${r.naiwa_count} 张 (${milkTotal ? nwPct : 0}%)</span>
            </div>
          </div>
        </div>
      </section>
      `,
      `
      <section class="slide" data-scene="leaves">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 02</span>
          <p class="story-serif rv d2"><strong>${mData.peakMonth} 月</strong> 是本群最热闹的一季</p>
        </div>
        <div class="rv d3">${mData.html}</div>
        <div class="roam-stage rv d4"><img class="roam-char alt" src="${mascotUrl(isNaiwa, 6)}" alt="小人" /></div>
      </section>
      `,
      `
      <section class="slide" data-scene="night">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 03</span>
          <p class="story-serif rv d2">${r.busiest_day ? `${esc(r.busiest_day.slice(5))} 年度爆奶日` : "全群欢乐不打烊"}</p>
          <div class="story-huge rv d3">${peakHourStr}</div>
          <p class="story-sub rv d3">${r.busiest_day ? `单日刷出 <strong>${r.busiest_day_count}</strong> 张图。` : ""}</p>
        </div>
        <div class="rv d4">${buildBareHours(r.hourly_counts, r.peak_hour)}</div>
      </section>
      `,
      `
      <section class="slide" data-scene="fireflies">
        <div class="story-block">
          <span class="story-meta rv d1">CHAPTER 04</span>
          <p class="story-serif rv d2">本群年度名人堂</p>
          <div class="bare-lines rv d3">
            ${honorLines.map(([k, v]) => `<div class="bare-line"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("")}
          </div>
        </div>
      </section>
      `,
      `
      <section class="slide" data-scene="sunset" data-finale="1">
        <div class="finale-top">
          <span class="story-meta rv d1">${esc(r.year)} GROUP CEREMONY</span>
          <div class="finale-title rv d2">「${esc(r.title)}」</div>
          <p class="story-sub rv d3">${esc(r.roast_comment)}</p>
        </div>
        <div class="roam-stage rv d4">
          <img class="roam-char" src="${mascotUrl(isNaiwa, 8)}" alt="终章小人" />
        </div>
        <div class="finale-bar rv d5">
          <div class="finale-links">
            <button type="button" class="text-link-btn js-copy-quote">复制晒图文案 →</button>
            <button type="button" class="text-link-btn js-replay">重新漫游一遍 ↺</button>
          </div>
          <div class="cover-action-col">
            <button type="button" class="red-circle-btn js-open-poster" aria-label="保存纪念卡">存</button>
            <span class="red-circle-label">保存纪念卡</span>
          </div>
        </div>
      </section>
      `,
    ];
  }

  function setupInteraction(report, scope, posterUrl) {
    const slides = Array.from(deckEl.querySelectorAll(".slide"));
    storyBarsEl.innerHTML = slides
      .map((_, i) => `<div class="story-bar" data-idx="${i}"><div class="story-bar-fill"></div></div>`)
      .join("");
    const bars = Array.from(storyBarsEl.querySelectorAll(".story-bar"));
    topHudEl.classList.remove("hidden");
    swipeHintEl.classList.remove("hidden");

    deckEl.querySelectorAll(".js-safe-img").forEach((img) => {
      img.addEventListener("error", () => {
        const row = img.closest(".js-stamp-row");
        if (row) row.classList.add("hidden");
      });
    });

    let currentIdx = 0;
    function goTo(index) {
      const target = Math.max(0, Math.min(slides.length - 1, index));
      worldFx.flyThrough();
      slides[target].scrollIntoView({ behavior: "smooth" });
    }

    bars.forEach((b) => b.addEventListener("click", () => goTo(Number(b.dataset.idx))));

    const allScenes = ["cover", "clouds", "bubbles", "leaves", "meadow", "fireflies", "lilac", "night", "sunset"];
    function applyScene(sc) {
      allScenes.forEach((s) => document.body.classList.remove(`scene-${s}`));
      document.body.classList.add(`scene-${sc}`);
      worldFx.setScene(sc);
    }

    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          const slide = entry.target;
          const idx = slides.indexOf(slide);
          if (entry.isIntersecting) {
            slide.classList.add("is-active");
            applyScene(slide.dataset.scene || "cover");
            animateNumbers(slide);

            slide.querySelectorAll(".bare-nl[data-pct], .bare-nw[data-pct]").forEach((bar) => {
              bar.style.width = `${Number(bar.dataset.pct || 0)}%`;
            });
            slide.querySelectorAll(".bm-bar[data-pct]").forEach((bar, i) => {
              bar.style.transitionDelay = `${i * 34}ms`;
              bar.style.height = `${Number(bar.dataset.pct || 8)}%`;
            });
            slide.querySelectorAll(".bh-bar[data-pct]").forEach((bar, i) => {
              bar.style.transitionDelay = `${i * 18}ms`;
              bar.style.height = `${Number(bar.dataset.pct || 8)}%`;
            });

            if (slide.dataset.finale === "1") {
              setTimeout(() => worldFx.burst(), 460);
            }
            if (idx >= 0) {
              if (idx !== currentIdx) {
                worldFx.flyThrough();
                bgm.chime();
              }
              currentIdx = idx;
              bars.forEach((b, i) => {
                b.classList.toggle("is-done", i < idx);
                b.classList.toggle("is-active", i === idx);
              });
              swipeHintEl.classList.toggle("hidden", idx === slides.length - 1);
            }
          } else {
            slide.classList.remove("is-active");
            slide.querySelectorAll(".bare-nl, .bare-nw").forEach((b) => {
              b.style.width = "0%";
            });
            slide.querySelectorAll(".bm-bar, .bh-bar").forEach((b) => {
              b.style.transitionDelay = "0ms";
              b.style.height = "8%";
            });
          }
        });
      },
      { root: deckEl, threshold: 0.55 }
    );
    slides.forEach((s) => observer.observe(s));

    deckEl.querySelectorAll(".js-enter").forEach((btn) => {
      btn.addEventListener("click", () => {
        bgm.ensure();
        worldFx.flyThrough();
        goTo(1);
      });
    });

    deckEl.querySelectorAll(".js-open-letter").forEach((btn) => {
      btn.addEventListener("click", () => {
        const wrap = btn.closest(".letter-wrap");
        if (!wrap) return;
        wrap.querySelector(".js-envelope")?.classList.add("hidden");
        wrap.querySelector(".js-letter-paper")?.classList.remove("hidden");
        worldFx.flyThrough();
        bgm.chime();
      });
    });

    deckEl.querySelectorAll(".js-replay").forEach((btn) => {
      btn.addEventListener("click", () => goTo(0));
    });

    deckEl.querySelectorAll(".js-open-poster").forEach((btn) => {
      btn.addEventListener("click", () => {
        posterImgEl.src = posterUrl;
        posterDownloadEl.href = posterUrl;
        modalEl.classList.remove("hidden");
      });
    });

    deckEl.querySelectorAll(".js-copy-quote").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const who = scope === "group" ? "我们群" : (report.milk_name || report.display_name || "我");
        const text = `人生是旷野，奶家也是。${report.year} 奶家年度报告：${who}含奶率 ${Number(report.milk_percent).toFixed(1)}%，年度称号「${report.title}」。`;
        try {
          await navigator.clipboard.writeText(text);
          showToast("晒图文案已复制");
        } catch (_) {
          showToast("复制失败，请截屏分享");
        }
      });
    });

    bgmBtn.addEventListener("click", () => bgm.toggle());
    posterCloseBtn.addEventListener("click", () => modalEl.classList.add("hidden"));
    modalEl.querySelector(".poster-modal-backdrop").addEventListener("click", () => {
      modalEl.classList.add("hidden");
    });

    window.addEventListener("keydown", (event) => {
      if (!modalEl.classList.contains("hidden")) {
        if (event.key === "Escape") modalEl.classList.add("hidden");
        return;
      }
      if (event.key === "ArrowDown" || event.key === "PageDown" || event.key === " ") {
        event.preventDefault();
        goTo(currentIdx + 1);
      } else if (event.key === "ArrowUp" || event.key === "PageUp") {
        event.preventDefault();
        goTo(currentIdx - 1);
      }
    });
  }

  async function init() {
    const match = window.location.pathname.match(/\/annual\/(\d{4})/);
    const year = match ? match[1] : String(new Date().getFullYear());
    const params = new URLSearchParams(window.location.search);
    const token = params.get("t") || "";
    if (!token) {
      errorMsgEl.textContent = "缺少年度报告访问凭证，请在群里发送「@奶龙 年度报告」获取专属链接。";
      loadingEl.classList.add("hidden");
      errorEl.classList.remove("hidden");
      return;
    }

    try {
      const resp = await fetch(`${BASE_PREFIX}/api/annual/${year}?t=${encodeURIComponent(token)}`);
      if (!resp.ok) {
        let detail = "年度报告加载失败，请稍后重试。";
        try {
          const err = await resp.json();
          if (err && err.detail) detail = err.detail;
        } catch (_) {}
        errorMsgEl.textContent = detail;
        loadingEl.classList.add("hidden");
        errorEl.classList.remove("hidden");
        return;
      }
      const data = await resp.json();
      const r = data.report;
      hudYearEl.textContent = String(r.year);
      hudUserEl.textContent =
        data.scope === "group" ? "@本群奶家人" : `@${r.milk_name || r.display_name || "奶友"}`;
      document.title =
        data.scope === "group"
          ? `${r.year} 本群奶家年度报告`
          : `${r.year} 奶家年度报告 · ${r.milk_name || r.display_name}`;

      const slides = data.scope === "group" ? renderGroupSlides(r) : renderPersonalSlides(r);
      deckEl.innerHTML = slides.join("");
      loadingEl.classList.add("hidden");
      deckEl.classList.remove("hidden");
      setupInteraction(r, data.scope, `${BASE_PREFIX}${data.poster_url}`);
    } catch (_) {
      errorMsgEl.textContent = "网络连接异常，请刷新页面重试。";
      loadingEl.classList.add("hidden");
      errorEl.classList.remove("hidden");
    }
  }

  init();
})();
