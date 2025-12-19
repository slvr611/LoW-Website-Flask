"use strict";

document.addEventListener("DOMContentLoaded", () => {
  const canvas = document.getElementById("map-viewer-canvas");
  const ctx = canvas.getContext("2d");
  const statusEl = document.getElementById("map-viewer-status");

  const DEFAULT_BACKGROUND_PATH = window.DEFAULT_MAP_BACKGROUND || "/static/images/LoW_Map_Background.png";
  const palette = ["#4dabf7", "#ffd166", "#ff6b6b", "#1dd3b0", "#c084fc", "#ff9f1c", "#8bd3dd", "#c1ff72"];

  const state = {
    image: { object: new Image(), loaded: false },
    vertices: new Map(),
    edges: new Map(),
    provinces: new Map(),
    colors: new Map(),
  };

  function setStatus(text) {
    statusEl.textContent = text;
  }

  function resizeCanvasIfNeeded() {
    const wrapper = canvas.parentElement;
    const maxWidth = wrapper.clientWidth || 800;
    const baseRatio = state.image.loaded ? state.image.object.naturalHeight / state.image.object.naturalWidth : 0.6;
    const desiredWidth = maxWidth;
    const desiredHeight = Math.round(maxWidth * baseRatio) || 480;
    if (canvas.width !== desiredWidth || canvas.height !== desiredHeight) {
      canvas.width = desiredWidth;
      canvas.height = desiredHeight;
    }
  }

  function computeImageRect() {
    const canvasRatio = canvas.width / canvas.height;
    const imgRatio = state.image.loaded ? state.image.object.naturalWidth / state.image.object.naturalHeight : 1;

    let width = canvas.width;
    let height = canvas.height;
    if (state.image.loaded) {
      if (imgRatio > canvasRatio) {
        width = canvas.width;
        height = width / imgRatio;
      } else {
        height = canvas.height;
        width = height * imgRatio;
      }
    }
    return {
      width,
      height,
      offsetX: (canvas.width - width) / 2,
      offsetY: (canvas.height - height) / 2,
    };
  }

  function worldToScreen(pt) {
    const rect = computeImageRect();
    return {
      x: rect.offsetX + pt.x * rect.width,
      y: rect.offsetY + pt.y * rect.height,
    };
  }

  function polygonCentroid(points) {
    if (!points.length) return { x: 0, y: 0 };
    let area = 0;
    let cx = 0;
    let cy = 0;
    const n = points.length;
    for (let i = 0; i < n; i += 1) {
      const p1 = points[i];
      const p2 = points[(i + 1) % n];
      const cross = p1.x * p2.y - p2.x * p1.y;
      area += cross;
      cx += (p1.x + p2.x) * cross;
      cy += (p1.y + p2.y) * cross;
    }
    area *= 0.5;
    if (area === 0) return points[0];
    cx /= 6 * area;
    cy /= 6 * area;
    return { x: cx, y: cy };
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

  function drawBackground() {
    ctx.fillStyle = "#111";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    if (!state.image.loaded) return;
    const rect = computeImageRect();
    ctx.drawImage(state.image.object, rect.offsetX, rect.offsetY, rect.width, rect.height);
  }

  function drawProvinces() {
    for (const province of state.provinces.values()) {
      const loop = buildProvinceLoop(province.edgeIds);
      if (!loop.closed || !loop.points.length) continue;
      const pts = loop.points.map((p) => worldToScreen(p));
      ctx.beginPath();
      pts.forEach((p, idx) => {
        if (idx === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      });
      ctx.closePath();
      const color = state.colors.get(province.id) || "rgba(255,255,255,0.2)";
      ctx.fillStyle = color;
      ctx.strokeStyle = "#000";
      ctx.lineWidth = 2;
      ctx.fill();
      ctx.stroke();

      const centroid = polygonCentroid(loop.points);
      const c = worldToScreen(centroid);
      ctx.fillStyle = "#000";
      ctx.font = "16px Arial";
      ctx.textBaseline = "middle";
      ctx.fillText(province.name || province.id, c.x + 6, c.y);
    }
  }

  function drawEdges() {
    ctx.strokeStyle = "#000";
    ctx.lineWidth = 2;
    for (const edge of state.edges.values()) {
      const verts = edge.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
      if (verts.length < 2) continue;
      ctx.beginPath();
      verts.forEach((v, idx) => {
        const s = worldToScreen(v);
        if (idx === 0) ctx.moveTo(s.x, s.y);
        else ctx.lineTo(s.x, s.y);
      });
      ctx.stroke();
    }
  }

  function draw() {
    resizeCanvasIfNeeded();
    drawBackground();
    drawProvinces();
    drawEdges();
  }

  function assignProvinceColors() {
    const colorFor = (id) => {
      let hash = 0;
      for (let i = 0; i < id.length; i += 1) {
        hash = (hash * 31 + id.charCodeAt(i)) >>> 0;
      }
      const base = palette[hash % palette.length];
      return base + "44"; // add alpha
    };
    state.colors.clear();
    for (const province of state.provinces.values()) {
      state.colors.set(province.id, colorFor(province.id));
    }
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

    assignProvinceColors();
    draw();
  }

  async function loadMapData() {
    setStatus("Loading map data…");
    try {
      const res = await fetch("/api/map-data");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      applyLoadedData(data);
      const total = state.vertices.size + state.edges.size + state.provinces.size;
      setStatus(total ? "Map loaded." : "No geometry found.");
    } catch (err) {
      console.error(err);
      setStatus("Failed to load map data.");
    }
  }

  function loadBackground(src) {
    return new Promise((resolve) => {
      state.image.object.onload = () => {
        state.image.loaded = true;
        resolve(true);
        draw();
      };
      state.image.object.onerror = () => {
        state.image.loaded = false;
        resolve(false);
        draw();
      };
      state.image.object.src = src;
    });
  }

  window.addEventListener("resize", draw);

  loadBackground(DEFAULT_BACKGROUND_PATH).then(loadMapData);
});
