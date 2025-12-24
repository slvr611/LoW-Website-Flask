"use strict";

document.addEventListener("DOMContentLoaded", () => {
  const canvas = document.getElementById("province-map-snippet");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const provinceId = canvas.dataset.provinceId;
  const backgroundPath = window.DEFAULT_MAP_BACKGROUND || "/static/images/Map_Background.png";

  const state = {
    image: { object: new Image(), loaded: false },
    vertices: new Map(),
    edges: new Map(),
    provinces: new Map(),
  };

  function clamp(val, min, max) {
    return Math.min(Math.max(val, min), max);
  }

  function worldToScreen(point, focus) {
    const width = focus.maxX - focus.minX;
    const height = focus.maxY - focus.minY;
    const scale = Math.min(canvas.width / width, canvas.height / height);
    const offsetX = (canvas.width - width * scale) / 2;
    const offsetY = (canvas.height - height * scale) / 2;
    return {
      x: offsetX + (point.x - focus.minX) * scale,
      y: offsetY + (point.y - focus.minY) * scale,
    };
  }

  function buildProvinceLoop(edgeIds) {
    const edges = edgeIds
      .map((id) => state.edges.get(id))
      .filter(Boolean)
      .map((edge) => edge.vertexIds);
    if (!edges.length) return { closed: false, points: [] };

    const remaining = edgeIds.map((id, idx) => ({ id, verts: edges[idx] }));
    const used = new Set();
    let path = remaining[0].verts.slice();
    used.add(remaining[0].id);

    let iterations = 0;
    while (used.size < remaining.length && iterations < remaining.length * 3) {
      iterations += 1;
      let progress = false;
      for (const item of remaining) {
        if (used.has(item.id)) continue;
        const verts = item.verts;
        const first = verts[0];
        const last = verts[verts.length - 1];
        const pathStart = path[0];
        const pathEnd = path[path.length - 1];

        if (first === pathEnd) {
          path = path.concat(verts.slice(1));
          used.add(item.id);
          progress = true;
          break;
        }
        if (last === pathEnd) {
          path = path.concat(verts.slice(0, -1).reverse());
          used.add(item.id);
          progress = true;
          break;
        }
        if (last === pathStart) {
          path = verts.slice(0, -1).concat(path);
          used.add(item.id);
          progress = true;
          break;
        }
        if (first === pathStart) {
          path = verts.slice(1).reverse().concat(path);
          used.add(item.id);
          progress = true;
          break;
        }
      }
      if (!progress) break;
    }

    if (path.length < 3 || path[0] !== path[path.length - 1]) return { closed: false, points: [] };
    const uniquePath = path.slice(0, -1);
    const points = uniquePath.map((vid) => state.vertices.get(vid)).filter(Boolean);
    return { closed: true, points };
  }

  function provinceBounds(provinceIds) {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    provinceIds.forEach((pid) => {
      const province = state.provinces.get(pid);
      if (!province) return;
      const loop = buildProvinceLoop(province.edgeIds);
      loop.points.forEach((pt) => {
        minX = Math.min(minX, pt.x);
        minY = Math.min(minY, pt.y);
        maxX = Math.max(maxX, pt.x);
        maxY = Math.max(maxY, pt.y);
      });
    });
    if (!Number.isFinite(minX)) {
      return { minX: 0, minY: 0, maxX: 1, maxY: 1 };
    }
    return { minX, minY, maxX, maxY };
  }

  function expandBounds(bounds, padding) {
    const width = bounds.maxX - bounds.minX;
    const height = bounds.maxY - bounds.minY;
    const padX = width * padding;
    const padY = height * padding;
    return {
      minX: Math.max(0, bounds.minX - padX),
      minY: Math.max(0, bounds.minY - padY),
      maxX: Math.min(1, bounds.maxX + padX),
      maxY: Math.min(1, bounds.maxY + padY),
    };
  }

  function squareBounds(bounds) {
    const width = bounds.maxX - bounds.minX;
    const height = bounds.maxY - bounds.minY;
    const size = Math.max(width, height);
    const centerX = (bounds.minX + bounds.maxX) / 2;
    const centerY = (bounds.minY + bounds.maxY) / 2;
    const half = size / 2;
    return {
      minX: clamp(centerX - half, 0, 1),
      minY: clamp(centerY - half, 0, 1),
      maxX: clamp(centerX + half, 0, 1),
      maxY: clamp(centerY + half, 0, 1),
    };
  }

  function drawBackground(focus) {
    ctx.fillStyle = "#121212";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    if (!state.image.loaded) return;
    const img = state.image.object;
    const sx = focus.minX * img.naturalWidth;
    const sy = focus.minY * img.naturalHeight;
    const sw = (focus.maxX - focus.minX) * img.naturalWidth;
    const sh = (focus.maxY - focus.minY) * img.naturalHeight;
    const width = focus.maxX - focus.minX;
    const height = focus.maxY - focus.minY;
    const scale = Math.min(canvas.width / width, canvas.height / height);
    const dw = width * scale;
    const dh = height * scale;
    const dx = (canvas.width - dw) / 2;
    const dy = (canvas.height - dh) / 2;
    ctx.drawImage(img, sx, sy, sw, sh, dx, dy, dw, dh);
  }

  function drawProvinceLoop(loop, focus, fill, stroke, lineWidth) {
    if (!loop.closed || !loop.points.length) return;
    ctx.beginPath();
    loop.points.forEach((pt, idx) => {
      const s = worldToScreen(pt, focus);
      if (idx === 0) ctx.moveTo(s.x, s.y);
      else ctx.lineTo(s.x, s.y);
    });
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.fill();
    ctx.stroke();
  }

  function drawMapSnippet() {
    const target = state.provinces.get(provinceId);
    if (!target) return;
    const baseBounds = expandBounds(provinceBounds([provinceId]), 0.18);
    const bounds = squareBounds(baseBounds);
    drawBackground(bounds);
    const targetLoop = buildProvinceLoop(target.edgeIds);
    drawProvinceLoop(targetLoop, bounds, "rgba(79, 179, 247, 0.35)", "rgba(255,255,255,0.85)", 1.3);
  }

  function applyLoadedData(data) {
    state.vertices = new Map();
    state.edges = new Map();
    state.provinces = new Map();

    (Array.isArray(data?.vertices) ? data.vertices : []).forEach((v) => {
      if (!v || typeof v.id !== "string") return;
      const x = Number(v.x);
      const y = Number(v.y);
      if (Number.isNaN(x) || Number.isNaN(y)) return;
      state.vertices.set(v.id, { id: v.id, x, y });
    });

    (Array.isArray(data?.edges) ? data.edges : []).forEach((e) => {
      if (!e || typeof e.id !== "string" || !Array.isArray(e.vertexIds)) return;
      const filtered = e.vertexIds.filter((vid) => state.vertices.has(vid));
      if (filtered.length < 2) return;
      state.edges.set(e.id, { id: e.id, vertexIds: filtered });
    });

    (Array.isArray(data?.provinces) ? data.provinces : []).forEach((p) => {
      if (!p || typeof p.id !== "string" || !Array.isArray(p.edgeIds)) return;
      const filtered = p.edgeIds.filter((eid) => state.edges.has(eid));
      if (!filtered.length) return;
      state.provinces.set(p.id, { id: p.id, name: p.name || p.id, edgeIds: filtered });
    });

    drawMapSnippet();
  }

  async function loadMapData() {
    try {
      const res = await fetch("/api/map-data");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      applyLoadedData(data);
    } catch (err) {
      console.error("Failed to load map data", err);
    }
  }

  function loadBackground() {
    return new Promise((resolve) => {
      state.image.object.onload = () => {
        state.image.loaded = true;
        resolve(true);
        drawMapSnippet();
      };
      state.image.object.onerror = () => {
        state.image.loaded = false;
        resolve(false);
        drawMapSnippet();
      };
      state.image.object.src = backgroundPath;
    });
  }

  loadBackground().then(loadMapData);
});
