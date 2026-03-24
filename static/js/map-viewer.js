"use strict";

document.addEventListener("DOMContentLoaded", () => {
  const canvas = document.getElementById("map-viewer-canvas");
  const ctx = canvas.getContext("2d");
  const statusEl = document.getElementById("map-viewer-status");

  const DEFAULT_BACKGROUND_PATH = window.DEFAULT_MAP_BACKGROUND || "/static/images/Map_Background.png";
  const palette = ["#4dabf7", "#ffd166", "#ff6b6b", "#1dd3b0", "#c084fc", "#ff9f1c", "#8bd3dd", "#c1ff72"];

  const state = {
    image: { object: new Image(), loaded: false },
    vertices: new Map(),
    edges: new Map(),
    provinces: new Map(),
    colors: new Map(),
    details: new Map(),
    view: { scale: 1, offset: { x: 0, y: 0 } },
    pan: { active: false, last: { x: 0, y: 0 }, spaceHeld: false },
  };

  const tooltip = document.createElement("div");
  tooltip.className = "context-tooltip-popup";
  tooltip.style.display = "none";
  document.body.appendChild(tooltip);

  let hoverTimer = null;
  let hoverProvinceId = null;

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
      x: rect.offsetX + state.view.offset.x + pt.x * rect.width * state.view.scale,
      y: rect.offsetY + state.view.offset.y + pt.y * rect.height * state.view.scale,
    };
  }

  function screenToWorld(px) {
    const rect = computeImageRect();
    return {
      x: (px.x - rect.offsetX - state.view.offset.x) / (rect.width * state.view.scale),
      y: (px.y - rect.offsetY - state.view.offset.y) / (rect.height * state.view.scale),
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

  function pointInPolygon(point, verts) {
    let inside = false;
    for (let i = 0, j = verts.length - 1; i < verts.length; j = i, i += 1) {
      const xi = verts[i].x;
      const yi = verts[i].y;
      const xj = verts[j].x;
      const yj = verts[j].y;
      const intersect = yi > point.y !== yj > point.y && point.x < ((xj - xi) * (point.y - yi)) / (yj - yi) + xi;
      if (intersect) inside = !inside;
    }
    return inside;
  }

  function polygonArea(points) {
    let area = 0;
    const n = points.length;
    for (let i = 0; i < n; i += 1) {
      const p1 = points[i];
      const p2 = points[(i + 1) % n];
      area += p1.x * p2.y - p2.x * p1.y;
    }
    return area * 0.5;
  }

  function findProvinceAt(worldPoint) {
    let best = null;
    let bestArea = Infinity;
    for (const province of state.provinces.values()) {
      const loop = buildProvinceLoop(province.edgeIds);
      if (!loop.points.length || !loop.closed) continue;
      if (!pointInPolygon(worldPoint, loop.points)) continue;
      const area = Math.abs(polygonArea(loop.points));
      if (area > 0 && area < bestArea) {
        best = province;
        bestArea = area;
      }
    }
    return best;
  }

  function pointToPolygonDist(point, polygon) {
    let inside = false;
    let minDistSq = Infinity;
    for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i, i += 1) {
      const a = polygon[i];
      const b = polygon[j];
      const ax = a.x;
      const ay = a.y;
      const bx = b.x;
      const by = b.y;
      const intersects = ay > point.y !== by > point.y && point.x < ((bx - ax) * (point.y - ay)) / (by - ay) + ax;
      if (intersects) inside = !inside;

      const dx = bx - ax;
      const dy = by - ay;
      const t = clamp(((point.x - ax) * dx + (point.y - ay) * dy) / (dx * dx + dy * dy || 1), 0, 1);
      const projX = ax + t * dx;
      const projY = ay + t * dy;
      const distSq = (point.x - projX) * (point.x - projX) + (point.y - projY) * (point.y - projY);
      if (distSq < minDistSq) minDistSq = distSq;
    }
    const dist = Math.sqrt(minDistSq);
    return inside ? dist : -dist;
  }

  function polygonLabelPoint(points) {
    if (!points.length) return { x: 0, y: 0 };
    let minX = points[0].x;
    let minY = points[0].y;
    let maxX = points[0].x;
    let maxY = points[0].y;
    for (let i = 1; i < points.length; i += 1) {
      const p = points[i];
      minX = Math.min(minX, p.x);
      minY = Math.min(minY, p.y);
      maxX = Math.max(maxX, p.x);
      maxY = Math.max(maxY, p.y);
    }
    const width = maxX - minX;
    const height = maxY - minY;
    if (width === 0 && height === 0) return { x: minX, y: minY };

    const precision = Math.max(1e-4, Math.min(width, height) / 200);
    const cellSize = Math.min(width, height);
    if (cellSize === 0) return polygonCentroid(points);
    let h = cellSize / 2;

    const cellQueue = [];
    const pushCell = (cell) => {
      cellQueue.push(cell);
      let idx = cellQueue.length - 1;
      while (idx > 0) {
        const parent = Math.floor((idx - 1) / 2);
        if (cellQueue[parent].max >= cellQueue[idx].max) break;
        [cellQueue[parent], cellQueue[idx]] = [cellQueue[idx], cellQueue[parent]];
        idx = parent;
      }
    };
    const popCell = () => {
      if (!cellQueue.length) return null;
      const top = cellQueue[0];
      const last = cellQueue.pop();
      if (cellQueue.length) {
        cellQueue[0] = last;
        let idx = 0;
        while (true) {
          const left = idx * 2 + 1;
          const right = idx * 2 + 2;
          let largest = idx;
          if (left < cellQueue.length && cellQueue[left].max > cellQueue[largest].max) largest = left;
          if (right < cellQueue.length && cellQueue[right].max > cellQueue[largest].max) largest = right;
          if (largest === idx) break;
          [cellQueue[idx], cellQueue[largest]] = [cellQueue[largest], cellQueue[idx]];
          idx = largest;
        }
      }
      return top;
    };

    const makeCell = (x, y, half) => {
      const center = { x: x + half, y: y + half };
      const d = pointToPolygonDist(center, points);
      return { x: center.x, y: center.y, h: half, d, max: d + half * Math.SQRT2 };
    };
    const makeCellAt = (x, y, half) => {
      const d = pointToPolygonDist({ x, y }, points);
      return { x, y, h: half, d, max: d + half * Math.SQRT2 };
    };

    for (let x = minX; x < maxX; x += cellSize) {
      for (let y = minY; y < maxY; y += cellSize) {
        pushCell(makeCell(x, y, h));
      }
    }

    const centroid = polygonCentroid(points);
    let bestCell = makeCellAt(centroid.x, centroid.y, 0);
    const bboxCell = makeCellAt(minX + width / 2, minY + height / 2, 0);
    if (bboxCell.d > bestCell.d) bestCell = bboxCell;
    if (bestCell.d < 0) {
      const fallback = points[0];
      bestCell = makeCellAt(fallback.x, fallback.y, 0);
    }

    while (cellQueue.length) {
      const cell = popCell();
      if (!cell) break;
      if (cell.d > bestCell.d) bestCell = cell;
      if (cell.max - bestCell.d <= precision) continue;
      h = cell.h / 2;
      pushCell(makeCell(cell.x - h, cell.y - h, h));
      pushCell(makeCell(cell.x + h, cell.y - h, h));
      pushCell(makeCell(cell.x - h, cell.y + h, h));
      pushCell(makeCell(cell.x + h, cell.y + h, h));
    }

    return { x: bestCell.x, y: bestCell.y };
  }

  function polygonScreenBounds(points) {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    points.forEach((p) => {
      minX = Math.min(minX, p.x);
      minY = Math.min(minY, p.y);
      maxX = Math.max(maxX, p.x);
      maxY = Math.max(maxY, p.y);
    });
    return { minX, minY, maxX, maxY };
  }

  function clamp(val, min, max) {
    return Math.min(Math.max(val, min), max);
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
    ctx.drawImage(
      state.image.object,
      rect.offsetX + state.view.offset.x,
      rect.offsetY + state.view.offset.y,
      rect.width * state.view.scale,
      rect.height * state.view.scale
    );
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
      const color = state.colors.get(province.id) || "rgba(220,220,220,0.25)";
      ctx.fillStyle = color;
      ctx.strokeStyle = "#000";
      ctx.lineWidth = 1.25;
      ctx.fill();
      ctx.stroke();

      const labelPoint = polygonLabelPoint(loop.points);
      const c = worldToScreen(labelPoint);
      const bounds = polygonScreenBounds(pts);
      const label = province.name || province.id;
      const maxWidth = bounds.maxX - bounds.minX;
      const maxHeight = bounds.maxY - bounds.minY;
      const inset = Math.max(0, pointToPolygonDist(c, pts));
      const safeWidth = inset ? Math.min(maxWidth * 0.9, inset * 2 * 0.9) : maxWidth * 0.9;
      const safeHeight = inset ? Math.min(maxHeight * 0.6, inset * 1.6) : maxHeight * 0.6;
      let fontSize = clamp(safeHeight || 0, 8, 24);
      ctx.fillStyle = "#000";
      ctx.font = `${fontSize}px Arial`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      if (fontSize > 8 && safeWidth > 0) {
        const measured = ctx.measureText(label).width;
        if (measured > 0) {
          fontSize = clamp(fontSize * safeWidth / measured, 8, fontSize);
          fontSize = Math.min(fontSize, safeHeight * 1.1);
          ctx.font = `${fontSize}px Arial`;
        }
      }
      ctx.fillText(label, c.x, c.y);
    }
  }

  function drawEdges() {
    ctx.strokeStyle = "#000";
    ctx.lineWidth = 1.25;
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

  function zoomAt(focusPx, factor) {
    const rect = computeImageRect();
    const preWorld = screenToWorld(focusPx);
    const newScale = clamp(state.view.scale * factor, 0.4, 6);
    state.view.scale = newScale;
    state.view.offset.x = focusPx.x - rect.offsetX - preWorld.x * rect.width * state.view.scale;
    state.view.offset.y = focusPx.y - rect.offsetY - preWorld.y * rect.height * state.view.scale;
    draw();
  }

  function panBy(dx, dy) {
    state.view.offset.x += dx;
    state.view.offset.y += dy;
    draw();
  }

  function handleProvinceHover(evt) {
    if (state.pan.active) return;
    const rect = canvas.getBoundingClientRect();
    const pos = { x: evt.clientX - rect.left, y: evt.clientY - rect.top };
    const world = screenToWorld(pos);
    const province = findProvinceAt(world);
    canvas.style.cursor = province ? "pointer" : "default";

    const nextId = province ? province.id : null;
    if (nextId !== hoverProvinceId) {
      hoverProvinceId = nextId;
      if (hoverTimer) {
        clearTimeout(hoverTimer);
        hoverTimer = null;
      }
      tooltip.style.display = "none";
      if (nextId) {
        const details = state.details.get(nextId);
        const terrain = details?.terrain ? ` (${details.terrain})` : "";
        const crest = details?.house_crest_url;
        const temperature = details?.temperature ?? "N/A";
        const isSea = details?.is_sea === true;
        const vegetation = details?.vegetation ?? "N/A";
        const rockiness = details?.rockiness ?? "N/A";
        const richness = details?.richness || {};
        const label = `${province.name || province.id}${terrain}`;
        hoverTimer = setTimeout(() => {
          const wrapper = document.createElement("div");
          wrapper.className = "map-tooltip";
          if (crest) {
            const img = document.createElement("img");
            img.src = crest;
            img.alt = "";
            wrapper.appendChild(img);
          }
          const text = document.createElement("div");
          text.className = "map-tooltip-text";
          const nameLine = document.createElement("div");
          nameLine.textContent = label;
          const statLine = document.createElement("div");
          statLine.textContent = isSea
            ? `Temp ${temperature} · Sea`
            : `Temp ${temperature} · Veg ${vegetation} · Rock ${rockiness}`;
          const richnessLine = document.createElement("div");
          richnessLine.textContent =
            `Rich: F ${richness["Food"] ?? "-"} · W ${richness["Wood"] ?? "-"} · ` +
            `S ${richness["Stone"] ?? "-"} · M ${richness["Mounts"] ?? "-"} · ` +
            `MO ${richness["Metal Ore"] ?? "-"} · PO ${richness["Precious Ore"] ?? "-"} · ` +
            `L ${richness["Luxuries"] ?? "-"}`;
          text.appendChild(nameLine);
          text.appendChild(statLine);
          text.appendChild(richnessLine);
          wrapper.appendChild(text);
          tooltip.replaceChildren(wrapper);
          tooltip.style.display = "block";
          const rect = canvas.getBoundingClientRect();
          const relX = evt.clientX - rect.left;
          const relY = evt.clientY - rect.top;
          tooltip.style.left = `${rect.left + window.scrollX + relX + 12}px`;
          tooltip.style.top = `${rect.top + window.scrollY + relY + 12}px`;
          hoverTimer = null;
        }, 400);
      }
    } else if (tooltip.style.display === "block") {
      const rect = canvas.getBoundingClientRect();
      const relX = evt.clientX - rect.left;
      const relY = evt.clientY - rect.top;
      tooltip.style.left = `${rect.left + window.scrollX + relX + 12}px`;
      tooltip.style.top = `${rect.top + window.scrollY + relY + 12}px`;
    }
  }

  function handleProvinceClick(evt) {
    if (state.pan.active) return;
    const rect = canvas.getBoundingClientRect();
    const pos = { x: evt.clientX - rect.left, y: evt.clientY - rect.top };
    const world = screenToWorld(pos);
    const province = findProvinceAt(world);
    if (province) {
      window.location.href = `/province/${province.id}`;
    }
  }

  function toRgba(hex, alpha) {
    if (!hex || typeof hex !== "string") return null;
    const normalized = hex.replace("#", "");
    if (normalized.length !== 6) return null;
    const r = parseInt(normalized.slice(0, 2), 16);
    const g = parseInt(normalized.slice(2, 4), 16);
    const b = parseInt(normalized.slice(4, 6), 16);
    if ([r, g, b].some(Number.isNaN)) return null;
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function assignProvinceColors() {
    const colorFor = (id) => {
      const details = state.details.get(id);
      const houseColor = details?.house_color;
      const houseName = details?.house;
      if (!houseName || houseName === "Unassigned") {
        return "rgba(220,220,220,0.25)";
      }
      const rgba = toRgba(houseColor, 0.3);
      if (rgba) return rgba;
      let hash = 0;
      for (let i = 0; i < id.length; i += 1) {
        hash = (hash * 31 + id.charCodeAt(i)) >>> 0;
      }
      const base = palette[hash % palette.length];
      return base + "44";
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
      const [mapRes, detailsRes] = await Promise.all([fetch("/api/map-data"), fetch("/api/province-details")]);
      if (!mapRes.ok) throw new Error(`HTTP ${mapRes.status}`);
      const data = await mapRes.json();
      applyLoadedData(data);
      if (detailsRes.ok) {
        const detailsData = await detailsRes.json();
        state.details = new Map();
        (detailsData.items || []).forEach((item) => {
          if (item && item.id) {
            state.details.set(item.id, item);
          }
        });
        for (const [pid, province] of state.provinces.entries()) {
          const details = state.details.get(pid);
          if (details?.name) {
            province.name = details.name;
          }
        }
      }
      assignProvinceColors();
      draw();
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
  canvas.addEventListener("mousemove", handleProvinceHover);
  canvas.addEventListener("click", handleProvinceClick);
  canvas.addEventListener("contextmenu", (evt) => {
    evt.preventDefault();
  });
  canvas.addEventListener("mousedown", (evt) => {
    if (evt.button === 1 || evt.button === 2 || state.pan.spaceHeld) {
      state.pan.active = true;
      state.pan.last = { x: evt.clientX, y: evt.clientY };
      if (hoverTimer) {
        clearTimeout(hoverTimer);
        hoverTimer = null;
      }
      tooltip.style.display = "none";
    }
  });
  canvas.addEventListener("mousemove", (evt) => {
    if (!state.pan.active) return;
    const dx = evt.clientX - state.pan.last.x;
    const dy = evt.clientY - state.pan.last.y;
    state.pan.last = { x: evt.clientX, y: evt.clientY };
    panBy(dx, dy);
  });
  canvas.addEventListener("mouseup", () => {
    state.pan.active = false;
  });
  canvas.addEventListener("wheel", (evt) => {
    evt.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const pos = { x: evt.clientX - rect.left, y: evt.clientY - rect.top };
    const factor = evt.deltaY < 0 ? 1.1 : 0.9;
    zoomAt(pos, factor);
  });
  document.addEventListener("keydown", (evt) => {
    if (evt.code === "Space") state.pan.spaceHeld = true;
  });
  document.addEventListener("keyup", (evt) => {
    if (evt.code === "Space") state.pan.spaceHeld = false;
  });
  canvas.addEventListener("mouseleave", () => {
    state.pan.active = false;
    if (hoverTimer) {
      clearTimeout(hoverTimer);
      hoverTimer = null;
    }
    hoverProvinceId = null;
    tooltip.style.display = "none";
  });

  loadBackground(DEFAULT_BACKGROUND_PATH).then(loadMapData);
});
