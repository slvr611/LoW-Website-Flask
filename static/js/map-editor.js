"use strict";

// Map editor rebuilt for shared geometry model: vertices, edges, provinces.

document.addEventListener("DOMContentLoaded", () => {
  const canvas = document.getElementById("map-canvas");
  const ctx = canvas.getContext("2d");

  const imageInput = document.getElementById("map-image-input");
  const modeButtons = document.querySelectorAll(".mode-btn");
  const snapInput = document.getElementById("snap-distance");

  const zoomInBtn = document.getElementById("zoom-in");
  const zoomOutBtn = document.getElementById("zoom-out");
  const resetViewBtn = document.getElementById("reset-view");

  const deleteVertexBtn = document.getElementById("delete-vertex");

  const startEdgeBtn = document.getElementById("start-edge");
  const finishEdgeBtn = document.getElementById("finish-edge");
  const cancelEdgeBtn = document.getElementById("cancel-edge");
  const deleteEdgeBtn = document.getElementById("delete-edge");

  const provinceNameInput = document.getElementById("province-name");
  const startProvinceBtn = document.getElementById("start-province");
  const finishProvinceBtn = document.getElementById("finish-province");
  const cancelProvinceBtn = document.getElementById("cancel-province");
  const deleteProvinceBtn = document.getElementById("delete-province");
  const renameProvinceBtn = document.getElementById("rename-province");

  const exportJsonBtn = document.getElementById("export-json");
  const exportOutput = document.getElementById("export-output");
  const saveMapBtn = document.getElementById("save-map");
  const loadMapBtn = document.getElementById("load-map");
  const validationList = document.getElementById("validation-list");
  const overlayStatus = document.getElementById("overlay-status");
  const hint = document.getElementById("map-hint");

  const palette = ["#4dabf7", "#ffd166", "#ff6b6b", "#1dd3b0", "#c084fc", "#ff9f1c", "#8bd3dd", "#c1ff72"];
  const DEFAULT_BACKGROUND_PATH = window.DEFAULT_MAP_BACKGROUND || "/static/images/Map_Background.png";

  const state = {
    mode: "vertex",
    image: {
      object: new Image(),
      loaded: false,
    },
    vertices: new Map(),
    edges: new Map(),
    provinces: new Map(),
    counters: { v: 1, e: 1, p: 1 },
    selection: { vertexId: null, edgeId: null, provinceId: null },
    drafts: {
      edge: [],
      province: new Set(),
    },
    view: { scale: 1, offset: { x: 0, y: 0 } },
    snapPx: 12,
    pan: { active: false, last: { x: 0, y: 0 }, spaceHeld: false },
    hover: { vertexId: null, edgeId: null },
    statusText: "",
  };

  const SNAP_MIN = 2;
  const SNAP_MAX = 40;
  const SCALE_MIN = 0.25;
  const SCALE_MAX = 8;

  function setMode(mode) {
    state.mode = mode;
    state.drafts.edge = [];
    state.drafts.province.clear();
    state.selection = { vertexId: null, edgeId: null, provinceId: null };
    modeButtons.forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mode === mode);
    });
    setStatus(`Mode: ${mode}`);
    draw();
  }

  function setStatus(text) {
    state.statusText = text;
    overlayStatus.textContent = `${text} | V:${state.vertices.size} E:${state.edges.size} P:${state.provinces.size}`;
  }

  function clamp(val, min, max) {
    return Math.min(Math.max(val, min), max);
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
      x: clamp((px.x - rect.offsetX - state.view.offset.x) / (rect.width * state.view.scale), 0, 1),
      y: clamp((px.y - rect.offsetY - state.view.offset.y) / (rect.height * state.view.scale), 0, 1),
    };
  }

  function zoomAt(focusPx, factor) {
    const rect = computeImageRect();
    const preWorld = screenToWorld(focusPx);
    const newScale = clamp(state.view.scale * factor, SCALE_MIN, SCALE_MAX);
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

  function newId(prefix) {
    if (prefix === "v") return `v${state.counters.v++}`;
    if (prefix === "e") return `e${state.counters.e++}`;
    if (prefix === "p") return `p${state.counters.p++}`;
    return `${prefix}-${Date.now()}`;
  }

  function closestPointOnSegment(p, a, b) {
    const ax = a.x;
    const ay = a.y;
    const bx = b.x;
    const by = b.y;
    const dx = bx - ax;
    const dy = by - ay;
    const lenSq = dx * dx + dy * dy;
    if (lenSq === 0) return { x: ax, y: ay, t: 0 };
    let t = ((p.x - ax) * dx + (p.y - ay) * dy) / lenSq;
    t = clamp(t, 0, 1);
    return { x: ax + t * dx, y: ay + t * dy, t };
  }

  function findNearestVertex(worldPoint, excludeId = null) {
    let best = null;
    const targetScreen = worldToScreen(worldPoint);
    for (const [id, v] of state.vertices.entries()) {
      if (id === excludeId) continue;
      const screen = worldToScreen(v);
      const distPx = Math.hypot(screen.x - targetScreen.x, screen.y - targetScreen.y);
      if (distPx <= state.snapPx && (!best || distPx < best.distPx)) {
        best = { id, distPx };
      }
    }
    return best;
  }

  function findEdgeSnap(worldPoint) {
    let best = null;
    for (const [edgeId, edge] of state.edges.entries()) {
      const verts = edge.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
      for (let i = 0; i < verts.length - 1; i += 1) {
        const a = verts[i];
        const b = verts[i + 1];
        const p = closestPointOnSegment(worldPoint, a, b);
        const pScreen = worldToScreen(p);
        const target = worldToScreen(worldPoint);
        const distPx = Math.hypot(pScreen.x - target.x, pScreen.y - target.y);
        if (distPx <= state.snapPx && (!best || distPx < best.distPx)) {
          best = { edgeId, insertIndex: i, point: p, distPx };
        }
      }
    }
    return best;
  }

  function createVertex(worldPoint) {
    const snapped = findNearestVertex(worldPoint);
    if (snapped) {
      return snapped.id;
    }

    const edgeSnap = findEdgeSnap(worldPoint);
    const point = edgeSnap ? edgeSnap.point : worldPoint;

    const id = newId("v");
    state.vertices.set(id, { id, x: point.x, y: point.y });

    if (edgeSnap) {
      insertVertexIntoEdge(edgeSnap.edgeId, id, edgeSnap.insertIndex + 1);
    }
    return id;
  }

  function insertVertexIntoEdge(edgeId, vertexId, insertAt) {
    const edge = state.edges.get(edgeId);
    if (!edge) return;
    const list = edge.vertexIds.slice();
    list.splice(insertAt, 0, vertexId);
    edge.vertexIds = list;
  }

  function mergeVertices(sourceId, targetId) {
    if (sourceId === targetId) return;
    if (!state.vertices.has(sourceId) || !state.vertices.has(targetId)) return;
    for (const edge of state.edges.values()) {
      edge.vertexIds = edge.vertexIds.map((vid) => (vid === sourceId ? targetId : vid));
    }
    state.vertices.delete(sourceId);
  }

  function distance(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
  }

  function segmentIntersection(a, b, c, d, eps = 1e-6) {
    const denom = (b.x - a.x) * (d.y - c.y) - (b.y - a.y) * (d.x - c.x);
    if (Math.abs(denom) < eps) return null; // Parallel or nearly so.
    const t = ((c.x - a.x) * (d.y - c.y) - (c.y - a.y) * (d.x - c.x)) / denom;
    const u = ((c.x - a.x) * (b.y - a.y) - (c.y - a.y) * (b.x - a.x)) / denom;
    if (t < -eps || t > 1 + eps || u < -eps || u > 1 + eps) return null;
    return {
      point: { x: a.x + t * (b.x - a.x), y: a.y + t * (b.y - a.y) },
      tOnAB: t,
      tOnCD: u,
    };
  }

  function ensureVertexAtPoint(pt) {
    const TOL = 1e-4;
    for (const [id, v] of state.vertices.entries()) {
      if (distance(pt, v) <= TOL) return id;
    }
    const id = newId("v");
    state.vertices.set(id, { id, x: pt.x, y: pt.y });
    return id;
  }

  function splitEdgeWithIntersections(edgeId, intersections) {
    if (!intersections.length) return [edgeId];
    const edge = state.edges.get(edgeId);
    if (!edge) return [edgeId];

    const insertedSet = new Set(intersections.map((i) => i.vertexId));
    const expanded = [];
    for (let i = 0; i < edge.vertexIds.length - 1; i += 1) {
      expanded.push(edge.vertexIds[i]);
      const hits = intersections.filter((h) => h.segmentIndex === i).sort((a, b) => a.t - b.t);
      hits.forEach((h) => expanded.push(h.vertexId));
    }
    expanded.push(edge.vertexIds[edge.vertexIds.length - 1]);

    const newEdgeIds = [];
    let buffer = [expanded[0]];
    for (let i = 1; i < expanded.length; i += 1) {
      buffer.push(expanded[i]);
      const isSplitPoint = insertedSet.has(expanded[i]) || i === expanded.length - 1;
      if (isSplitPoint && buffer.length >= 2) {
        const newIdVal = newId("e");
        state.edges.set(newIdVal, { id: newIdVal, vertexIds: buffer.slice() });
        newEdgeIds.push(newIdVal);
        buffer = [expanded[i]];
      }
    }

    for (const province of state.provinces.values()) {
      let changed = false;
      const updated = [];
      province.edgeIds.forEach((eid) => {
        if (eid === edgeId) {
          updated.push(...newEdgeIds);
          changed = true;
        } else {
          updated.push(eid);
        }
      });
      if (changed) province.edgeIds = updated;
    }

    state.edges.delete(edgeId);
    return newEdgeIds;
  }

  function applyIntersectionsToNewEdge(draftVertexIds, intersectionsPerSegment) {
    const result = [];
    for (let i = 0; i < draftVertexIds.length - 1; i += 1) {
      result.push(draftVertexIds[i]);
      const hits = (intersectionsPerSegment[i] || []).sort((a, b) => a.t - b.t);
      hits.forEach((h) => result.push(h.vertexId));
    }
    result.push(draftVertexIds[draftVertexIds.length - 1]);
    return result;
  }

  function computeIntersectionsForDraft(draftVertexIds) {
    const intersectionsByEdge = new Map();
    const intersectionsByDraftSegment = {};
    if (draftVertexIds.length < 2) return { intersectionsByEdge, intersectionsByDraftSegment };

    const edgeEntries = Array.from(state.edges.entries());
    for (let i = 0; i < draftVertexIds.length - 1; i += 1) {
      const aStart = state.vertices.get(draftVertexIds[i]);
      const aEnd = state.vertices.get(draftVertexIds[i + 1]);
      if (!aStart || !aEnd) continue;

      for (const [edgeId, edge] of edgeEntries) {
        for (let j = 0; j < edge.vertexIds.length - 1; j += 1) {
          const bStart = state.vertices.get(edge.vertexIds[j]);
          const bEnd = state.vertices.get(edge.vertexIds[j + 1]);
          if (!bStart || !bEnd) continue;

          const hit = segmentIntersection(aStart, aEnd, bStart, bEnd);
          if (!hit) continue;

          const snapVertexId = (pt) => {
            const eps = 1e-5;
            const endpoints = [
              { id: draftVertexIds[i], pt: aStart },
              { id: draftVertexIds[i + 1], pt: aEnd },
              { id: edge.vertexIds[j], pt: bStart },
              { id: edge.vertexIds[j + 1], pt: bEnd },
            ];
            for (const end of endpoints) {
              if (distance(end.pt, pt) <= eps) return end.id;
            }
            return null;
          };

          const snappedId = snapVertexId(hit.point);
          const vid = snappedId || ensureVertexAtPoint(hit.point);

          if (!intersectionsByEdge.has(edgeId)) intersectionsByEdge.set(edgeId, []);
          intersectionsByEdge.get(edgeId).push({ segmentIndex: j, t: hit.tOnCD, vertexId: vid });

          if (!intersectionsByDraftSegment[i]) intersectionsByDraftSegment[i] = [];
          intersectionsByDraftSegment[i].push({ t: hit.tOnAB, vertexId: vid });
        }
      }
    }
    return { intersectionsByEdge, intersectionsByDraftSegment };
  }

  function startEdgeDraft() {
    state.drafts.edge = [];
    setStatus("Edge draft started. Click vertices to add.");
  }

  function addVertexToEdgeDraft(vertexId) {
    const draft = state.drafts.edge;
    if (draft.length === 0) {
      draft.push(vertexId);
      setStatus("Edge draft: first vertex set.");
      draw();
      return;
    }
    const last = draft[draft.length - 1];
    if (last === vertexId) return;
    draft.push(vertexId);
    draw();
  }

  function finishEdgeDraft() {
    const draft = state.drafts.edge;
    if (draft.length < 2) {
      setStatus("Edge needs at least 2 vertices.");
      return;
    }
    const allSame = draft.every((vid) => vid === draft[0]);
    if (allSame) {
      setStatus("Edge cannot be zero-length.");
      return;
    }
    const { intersectionsByEdge, intersectionsByDraftSegment } = computeIntersectionsForDraft(draft);
    // Split any existing edges that were intersected.
    for (const [edgeId, hits] of intersectionsByEdge.entries()) {
      splitEdgeWithIntersections(edgeId, hits);
    }

    // Build the new edge path with intersection vertices inserted.
    const adjustedDraft = applyIntersectionsToNewEdge(draft, intersectionsByDraftSegment);
    const id = newId("e");
    state.edges.set(id, { id, vertexIds: adjustedDraft.slice() });
    state.selection = { vertexId: null, edgeId: id, provinceId: null };
    state.drafts.edge = [];
    setStatus(`Edge ${id} created.`);
    draw();
  }

  function cancelEdgeDraft() {
    state.drafts.edge = [];
    setStatus("Edge draft cancelled.");
    draw();
  }

  function deleteSelectedEdge() {
    if (!state.selection.edgeId) return;
    const id = state.selection.edgeId;
    state.edges.delete(id);
    for (const province of state.provinces.values()) {
      province.edgeIds = province.edgeIds.filter((eid) => eid !== id);
    }
    state.selection.edgeId = null;
    setStatus(`Edge ${id} deleted.`);
    draw();
  }

  function startProvinceDraft() {
    state.drafts.province.clear();
    state.selection.provinceId = null;
    provinceNameInput.value = "";
    setStatus("Province draft started. Click edges to add/remove.");
  }

  function toggleEdgeInProvinceDraft(edgeId) {
    if (state.drafts.province.has(edgeId)) {
      state.drafts.province.delete(edgeId);
    } else {
      state.drafts.province.add(edgeId);
    }
    draw();
  }

  function finishProvinceDraft() {
    const edgeIds = Array.from(state.drafts.province);
    if (!edgeIds.length) {
      setStatus("Province needs at least one edge.");
      return;
    }
    const loop = buildProvinceLoop(edgeIds);
    if (!loop.closed) {
      setStatus(`Province invalid: ${loop.reason || "open loop"}.`);
      return;
    }
    if (loop.selfIntersect) {
      setStatus("Province invalid: self-intersecting loop.");
      return;
    }
    const name = provinceNameInput.value.trim() || `Province ${state.provinces.size + 1}`;
    const id = newId("p");
    state.provinces.set(id, { id, name, edgeIds });
    state.selection = { vertexId: null, edgeId: null, provinceId: id };
    state.drafts.province.clear();
    provinceNameInput.value = name;
    setStatus(`Province ${id} created.`);
    draw();
  }

  function renameSelectedProvince() {
    const pid = state.selection.provinceId;
    if (!pid) {
      setStatus("Select a province to rename.");
      return;
    }
    const province = state.provinces.get(pid);
    if (!province) return;
    const newName = provinceNameInput.value.trim();
    if (!newName) {
      setStatus("Enter a new name for the province.");
      return;
    }
    province.name = newName;
    setStatus(`Renamed province ${pid} to "${newName}".`);
    draw();
  }

  function deleteSelectedProvince() {
    if (!state.selection.provinceId) return;
    const id = state.selection.provinceId;
    state.provinces.delete(id);
    state.selection.provinceId = null;
    provinceNameInput.value = "";
    setStatus(`Province ${id} deleted.`);
    draw();
  }

  function deleteSelectedVertex() {
    const vid = state.selection.vertexId;
    if (!vid) return;
    state.vertices.delete(vid);
    for (const edge of state.edges.values()) {
      edge.vertexIds = edge.vertexIds.filter((id) => id !== vid);
    }
    for (const province of state.provinces.values()) {
      province.edgeIds = province.edgeIds.filter((eid) => {
        const edge = state.edges.get(eid);
        return edge && edge.vertexIds.length >= 2;
      });
    }
    state.selection.vertexId = null;
    setStatus(`Vertex ${vid} deleted.`);
    draw();
  }

  function pointHitsVertex(pxPoint) {
    for (const [id, v] of state.vertices.entries()) {
      const s = worldToScreen(v);
      const dist = Math.hypot(pxPoint.x - s.x, pxPoint.y - s.y);
      if (dist <= state.snapPx) return id;
    }
    return null;
  }

  function pointHitsEdge(pxPoint) {
    let best = null;
    for (const [id, edge] of state.edges.entries()) {
      const verts = edge.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
      for (let i = 0; i < verts.length - 1; i += 1) {
        const a = worldToScreen(verts[i]);
        const b = worldToScreen(verts[i + 1]);
        const p = closestPointOnSegment(pxPoint, a, b);
        const dist = Math.hypot(pxPoint.x - p.x, pxPoint.y - p.y);
        if (dist <= state.snapPx && (!best || dist < best.dist)) {
          best = { id, dist, segmentIndex: i, t: p.t, worldPoint: screenToWorld(p) };
        }
      }
    }
    return best;
  }

  function buildProvinceLoop(edgeIds) {
    const edges = edgeIds
      .map((id) => state.edges.get(id))
      .filter(Boolean)
      .map((edge) => edge.vertexIds);
    if (edges.length !== edgeIds.length) {
      return { closed: false, reason: "Missing edges", points: [] };
    }
    if (!edges.length) return { closed: false, reason: "No edges", points: [] };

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

    if (path.length < 3) return { closed: false, reason: "Too few vertices", points: [] };
    const isClosed = path[0] === path[path.length - 1];
    if (!isClosed) return { closed: false, reason: "Open loop", points: [] };

    const uniquePath = path.slice(0, -1);
    const points = uniquePath.map((vid) => state.vertices.get(vid)).filter(Boolean);
    const selfIntersect = polygonSelfIntersects(points);

    return { closed: true, points, selfIntersect };
  }

  function polygonSelfIntersects(points) {
    if (points.length < 4) return false;
    for (let i = 0; i < points.length; i += 1) {
      const a1 = points[i];
      const a2 = points[(i + 1) % points.length];
      for (let j = i + 1; j < points.length; j += 1) {
        const b1 = points[j];
        const b2 = points[(j + 1) % points.length];
        if (Math.abs(i - j) <= 1 || (i === 0 && j === points.length - 1)) continue;
        if (segmentsIntersect(a1, a2, b1, b2)) return true;
      }
    }
    return false;
  }

  function segmentsIntersect(p1, p2, p3, p4) {
    const d = (p2.x - p1.x) * (p4.y - p3.y) - (p2.y - p1.y) * (p4.x - p3.x);
    if (d === 0) return false;
    const ua = ((p3.x - p1.x) * (p4.y - p3.y) - (p3.y - p1.y) * (p4.x - p3.x)) / d;
    const ub = ((p3.x - p1.x) * (p2.y - p1.y) - (p3.y - p1.y) * (p2.x - p1.x)) / d;
    return ua > 0 && ua < 1 && ub > 0 && ub < 1;
  }

  function computeValidation() {
    const messages = [];
    const vertexUsage = new Map();
    const edgeUsage = new Map();

    for (const edge of state.edges.values()) {
      if (edge.vertexIds.length < 2) {
        messages.push({ type: "error", code: "edge-invalid", text: `Edge ${edge.id} has fewer than 2 vertices.` });
      }
      const verts = edge.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
      const allSame = verts.length && verts.every((v) => v.x === verts[0].x && v.y === verts[0].y);
      if (allSame) {
        messages.push({ type: "error", code: "edge-zero", text: `Edge ${edge.id} has zero length.` });
      }
      edge.vertexIds.forEach((vid) => vertexUsage.set(vid, (vertexUsage.get(vid) || 0) + 1));
    }

    for (const [vid] of state.vertices.entries()) {
      if (!vertexUsage.has(vid)) {
        messages.push({ type: "warning", code: "orphan-vertex", text: `Vertex ${vid} is not used by any edge.` });
      }
    }

    for (const province of state.provinces.values()) {
      province.edgeIds.forEach((eid) => edgeUsage.set(eid, (edgeUsage.get(eid) || 0) + 1));
      const loop = buildProvinceLoop(province.edgeIds);
      if (!loop.closed) {
        messages.push({ type: "error", code: "province-open", text: `Province ${province.id} is open (${loop.reason || "invalid loop"}).` });
      } else if (loop.selfIntersect) {
        messages.push({ type: "error", code: "province-self", text: `Province ${province.id} self-intersects.` });
      }
    }

    for (const [eid] of state.edges.entries()) {
      if (!edgeUsage.has(eid)) {
        messages.push({ type: "warning", code: "unused-edge", text: `Edge ${eid} is not used by any province.` });
      }
    }

    const degrees = new Map();
    for (const edge of state.edges.values()) {
      const uniqueVerts = Array.from(new Set(edge.vertexIds));
      uniqueVerts.forEach((vid) => degrees.set(vid, (degrees.get(vid) || 0) + 1));
    }
    for (const [vid, deg] of degrees.entries()) {
      if (deg <= 1) {
        messages.push({ type: "warning", code: "dangling", text: `Dangling geometry near vertex ${vid}.` });
      }
    }

    return messages;
  }

  function drawBackground() {
    ctx.fillStyle = "#111";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    if (!state.image.loaded) return;
    const rect = computeImageRect();
    const destWidth = rect.width * state.view.scale;
    const destHeight = rect.height * state.view.scale;
    const dx = rect.offsetX + state.view.offset.x;
    const dy = rect.offsetY + state.view.offset.y;
    ctx.drawImage(state.image.object, dx, dy, destWidth, destHeight);
  }

  function drawEdges(validation) {
    const unusedEdgeIds = new Set(
      validation.filter((m) => m.code === "unused-edge").map((m) => {
        const parts = m.text.split(" ");
        return parts[1];
      })
    );
    const invalidEdges = new Set(
      validation.filter((m) => m.code === "edge-invalid" || m.code === "edge-zero").map((m) => {
        const parts = m.text.split(" ");
        return parts[1];
      })
    );

    const sharedEdges = new Set();
    const edgeCounts = new Map();
    for (const province of state.provinces.values()) {
      province.edgeIds.forEach((eid) => edgeCounts.set(eid, (edgeCounts.get(eid) || 0) + 1));
    }
    for (const [eid, count] of edgeCounts.entries()) {
      if (count > 1) sharedEdges.add(eid);
    }

    for (const edge of state.edges.values()) {
      const verts = edge.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
      if (verts.length < 2) continue;
      ctx.beginPath();
      verts.forEach((v, idx) => {
        const s = worldToScreen(v);
        if (idx === 0) ctx.moveTo(s.x, s.y);
        else ctx.lineTo(s.x, s.y);
      });

      const isSelected = state.selection.edgeId === edge.id;
      const isDraft = state.drafts.province.has(edge.id);
      if (invalidEdges.has(edge.id)) {
        ctx.setLineDash([6, 4]);
        ctx.lineWidth = 2;
        ctx.strokeStyle = "#e74c3c";
      } else if (isSelected) {
        ctx.setLineDash([]);
        ctx.lineWidth = 3;
        ctx.strokeStyle = "#00c2ff";
      } else if (isDraft) {
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 2;
        ctx.strokeStyle = "#00c2ff";
      } else if (sharedEdges.has(edge.id)) {
        ctx.setLineDash([]);
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = "#ffd166";
      } else if (unusedEdgeIds.has(edge.id)) {
        ctx.setLineDash([3, 3]);
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = "#888";
      } else {
        ctx.setLineDash([]);
        ctx.lineWidth = 2;
        ctx.strokeStyle = "#4dabf7";
      }
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  function drawProvinces(validation) {
    const invalidProvinceIds = new Set(
      validation.filter((m) => m.code === "province-open" || m.code === "province-self").map((m) => {
        const parts = m.text.split(" ");
        return parts[1];
      })
    );
    for (const province of state.provinces.values()) {
      const loop = buildProvinceLoop(province.edgeIds);
      if (!loop.points.length) continue;
      const pts = loop.points.map((p) => worldToScreen(p));
      ctx.beginPath();
      pts.forEach((p, idx) => {
        if (idx === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      });
      ctx.closePath();
      const selected = state.selection.provinceId === province.id;
      if (invalidProvinceIds.has(province.id)) {
        ctx.fillStyle = "rgba(231, 76, 60, 0.2)";
        ctx.strokeStyle = "#e74c3c";
        ctx.lineWidth = selected ? 3 : 2;
      } else {
        ctx.fillStyle = "rgba(255, 255, 255, 0.08)";
        ctx.strokeStyle = selected ? "#00c2ff" : "rgba(255,255,255,0.25)";
        ctx.lineWidth = selected ? 3 : 1.5;
      }
      ctx.fill();
      ctx.stroke();

      const centroid = polygonCentroid(loop.points);
      const c = worldToScreen(centroid);
      ctx.fillStyle = "#f8f8f8";
      ctx.font = "14px Arial";
      ctx.textBaseline = "middle";
      ctx.fillText(province.name || province.id, c.x + 6, c.y);
    }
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

  function drawVertices(validation) {
    const orphanIds = new Set(
      validation.filter((m) => m.code === "orphan-vertex").map((m) => {
        const parts = m.text.split(" ");
        return parts[1];
      })
    );
    for (const [id, v] of state.vertices.entries()) {
      const s = worldToScreen(v);
      const selected = state.selection.vertexId === id;
      ctx.beginPath();
      ctx.arc(s.x, s.y, 5, 0, Math.PI * 2);
      if (selected) {
        ctx.fillStyle = "#00c2ff";
      } else if (orphanIds.has(id)) {
        ctx.fillStyle = "#e67e22";
      } else {
        ctx.fillStyle = "#d9e2ec";
      }
      ctx.strokeStyle = "#111";
      ctx.lineWidth = 1;
      ctx.fill();
      ctx.stroke();
    }
  }

  function drawDrafts() {
    if (state.drafts.edge.length > 0) {
      ctx.beginPath();
      state.drafts.edge.forEach((vid, idx) => {
        const v = state.vertices.get(vid);
        if (!v) return;
        const s = worldToScreen(v);
        if (idx === 0) ctx.moveTo(s.x, s.y);
        else ctx.lineTo(s.x, s.y);
      });
      ctx.setLineDash([6, 4]);
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#00c2ff";
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  function draw() {
    resizeCanvasIfNeeded();
    const validation = computeValidation();
    drawBackground();
    drawProvinces(validation);
    drawEdges(validation);
    drawDrafts();
    drawVertices(validation);
    renderValidation(validation);
    hint.style.display = state.image.loaded ? "none" : "block";
  }

  function renderValidation(list) {
    validationList.innerHTML = "";
    if (!list.length) {
      const li = document.createElement("li");
      li.textContent = "No issues detected.";
      validationList.appendChild(li);
      return;
    }
    list.forEach((item) => {
      const li = document.createElement("li");
      li.classList.add(item.type === "error" ? "error" : "warning");
      li.textContent = item.text;
      validationList.appendChild(li);
    });
  }

  function serializeState() {
    return {
      image: state.image.loaded ? { width: state.image.object.naturalWidth, height: state.image.object.naturalHeight } : null,
      vertices: Array.from(state.vertices.values()).map((v) => ({ id: v.id, x: v.x, y: v.y })),
      edges: Array.from(state.edges.values()).map((e) => ({ id: e.id, vertexIds: e.vertexIds })),
      provinces: Array.from(state.provinces.values()).map((p) => ({ id: p.id, name: p.name, edgeIds: p.edgeIds })),
    };
  }

  function resetCountersFromState() {
    const nextFor = (map, prefix) => {
      let maxVal = 0;
      for (const id of map.keys()) {
        if (id.startsWith(prefix)) {
          const num = parseInt(id.slice(prefix.length), 10);
          if (!Number.isNaN(num)) {
            maxVal = Math.max(maxVal, num);
          }
        }
      }
      return maxVal + 1;
    };
    state.counters.v = nextFor(state.vertices, "v");
    state.counters.e = nextFor(state.edges, "e");
    state.counters.p = nextFor(state.provinces, "p");
  }

  function applyLoadedData(data) {
    state.vertices = new Map();
    state.edges = new Map();
    state.provinces = new Map();

    const incomingVertices = Array.isArray(data?.vertices) ? data.vertices : [];
    incomingVertices.forEach((v) => {
      if (!v || typeof v.id !== "string") return;
      const x = Number(v.x);
      const y = Number(v.y);
      if (Number.isNaN(x) || Number.isNaN(y)) return;
      state.vertices.set(v.id, { id: v.id, x, y });
    });

    const incomingEdges = Array.isArray(data?.edges) ? data.edges : [];
    incomingEdges.forEach((e) => {
      if (!e || typeof e.id !== "string" || !Array.isArray(e.vertexIds)) return;
      const filtered = e.vertexIds.filter((vid) => state.vertices.has(vid));
      if (filtered.length < 2) return;
      state.edges.set(e.id, { id: e.id, vertexIds: filtered });
    });

    const incomingProvinces = Array.isArray(data?.provinces) ? data.provinces : [];
    incomingProvinces.forEach((p) => {
      if (!p || typeof p.id !== "string" || !Array.isArray(p.edgeIds)) return;
      const filtered = p.edgeIds.filter((eid) => state.edges.has(eid));
      if (!filtered.length) return;
      state.provinces.set(p.id, { id: p.id, name: p.name || p.id, edgeIds: filtered });
    });

    state.selection = { vertexId: null, edgeId: null, provinceId: null };
    state.drafts.edge = [];
    state.drafts.province.clear();
    resetCountersFromState();
    draw();
  }

  async function saveToDatabase() {
    try {
      setStatus("Saving map to database...");
      const res = await fetch("/api/map-data", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(serializeState()),
      });
      if (!res.ok) {
        throw new Error(`Save failed (${res.status})`);
      }
      setStatus("Map saved to database.");
    } catch (err) {
      console.error(err);
      setStatus(`Save failed: ${err.message}`);
    }
  }

  async function loadFromDatabase() {
    try {
      setStatus("Loading map from database...");
      const res = await fetch("/api/map-data");
      if (!res.ok) {
        throw new Error(`Load failed (${res.status})`);
      }
      const data = await res.json();
      applyLoadedData(data);
      const total = state.vertices.size + state.edges.size + state.provinces.size;
      setStatus(total ? "Loaded map from database." : "No saved map found; starting blank.");
    } catch (err) {
      console.error(err);
      setStatus(`Load failed: ${err.message}`);
    }
  }

  function exportJson() {
    exportOutput.value = JSON.stringify(serializeState(), null, 2);
    exportOutput.focus();
    exportOutput.select();
  }

  let draggingVertexId = null;

  canvas.addEventListener("mousedown", (evt) => {
    const pos = { x: evt.clientX - canvas.getBoundingClientRect().left, y: evt.clientY - canvas.getBoundingClientRect().top };
    if (evt.button === 1 || evt.button === 2 || state.pan.spaceHeld) {
      state.pan.active = true;
      state.pan.last = pos;
      return;
    }

    if (state.mode === "vertex") {
      const hitVertex = pointHitsVertex(pos);
      if (hitVertex) {
        state.selection = { vertexId: hitVertex, edgeId: null, provinceId: null };
        draggingVertexId = hitVertex;
        setStatus(`Selected vertex ${hitVertex}`);
      }
    } else if (state.mode === "edge") {
      const hitVertex = pointHitsVertex(pos);
      if (hitVertex) {
        addVertexToEdgeDraft(hitVertex);
      } else if (evt.shiftKey) {
        const hitEdge = pointHitsEdge(pos);
        if (hitEdge) {
          const newVid = createVertex(hitEdge.worldPoint);
          insertVertexIntoEdge(hitEdge.id, newVid, hitEdge.segmentIndex + 1);
          state.selection = { vertexId: newVid, edgeId: hitEdge.id, provinceId: null };
          setStatus(`Inserted vertex into ${hitEdge.id}`);
        }
      } else {
        const hitEdge = pointHitsEdge(pos);
        if (hitEdge) {
          state.selection = { vertexId: null, edgeId: hitEdge.id, provinceId: null };
          setStatus(`Selected edge ${hitEdge.id}`);
        }
      }
    } else if (state.mode === "province") {
      const hitEdge = pointHitsEdge(pos);
      if (hitEdge) {
        toggleEdgeInProvinceDraft(hitEdge.id);
      } else {
        const world = screenToWorld(pos);
        const province = findProvinceAt(world);
        if (province) {
          state.selection = { vertexId: null, edgeId: null, provinceId: province.id };
          provinceNameInput.value = province.name || province.id;
          setStatus(`Selected province ${province.id}`);
        } else {
          state.selection = { vertexId: null, edgeId: null, provinceId: null };
        }
        draw();
      }
    }
    draw();
  });

  canvas.addEventListener("mousemove", (evt) => {
    const pos = { x: evt.clientX - canvas.getBoundingClientRect().left, y: evt.clientY - canvas.getBoundingClientRect().top };
    if (state.pan.active) {
      const dx = pos.x - state.pan.last.x;
      const dy = pos.y - state.pan.last.y;
      state.pan.last = pos;
      panBy(dx, dy);
      return;
    }
    if (draggingVertexId) {
      const world = screenToWorld(pos);
      const v = state.vertices.get(draggingVertexId);
      if (v) {
        v.x = world.x;
        v.y = world.y;
        draw();
      }
    }
  });

  canvas.addEventListener("mouseup", () => {
    if (state.pan.active) {
      state.pan.active = false;
      return;
    }
    if (draggingVertexId) {
      const currentId = draggingVertexId;
      draggingVertexId = null;
      const v = state.vertices.get(currentId);
      if (!v) return;
      const nearby = findNearestVertex(v, currentId);
      if (nearby) {
        mergeVertices(currentId, nearby.id);
        state.selection.vertexId = nearby.id;
        setStatus(`Merged into ${nearby.id}`);
      }
      draw();
    }
  });

  canvas.addEventListener("click", (evt) => {
    const pos = { x: evt.clientX - canvas.getBoundingClientRect().left, y: evt.clientY - canvas.getBoundingClientRect().top };
    if (state.mode === "vertex" && evt.button === 0 && !draggingVertexId && !state.pan.active) {
      const hitVertex = pointHitsVertex(pos);
      if (hitVertex) {
        state.selection = { vertexId: hitVertex, edgeId: null, provinceId: null };
        setStatus(`Selected vertex ${hitVertex}`);
        draw();
        return;
      }
      const world = screenToWorld(pos);
      const newIdVal = createVertex(world);
      state.selection = { vertexId: newIdVal, edgeId: null, provinceId: null };
      setStatus(`Created vertex ${newIdVal}`);
      draw();
    }
  });

  canvas.addEventListener("dblclick", () => {
    if (state.mode === "edge") {
      finishEdgeDraft();
    }
  });

  canvas.addEventListener("contextmenu", (evt) => {
    evt.preventDefault();
  });

  canvas.addEventListener("wheel", (evt) => {
    evt.preventDefault();
    const factor = evt.deltaY < 0 ? 1.1 : 0.9;
    const pos = { x: evt.clientX - canvas.getBoundingClientRect().left, y: evt.clientY - canvas.getBoundingClientRect().top };
    zoomAt(pos, factor);
  });

  document.addEventListener("keydown", (evt) => {
    const isTyping = ["INPUT", "TEXTAREA"].includes(evt.target.tagName);
    if (evt.code === "Space") state.pan.spaceHeld = true;
    if (evt.key === "Escape") {
      state.drafts.edge = [];
      state.drafts.province.clear();
      state.selection = { vertexId: null, edgeId: null, provinceId: null };
      draw();
    }
    if (evt.key === "Enter" && !isTyping) {
      if (state.mode === "edge") finishEdgeDraft();
      if (state.mode === "province") finishProvinceDraft();
    }
    if ((evt.key === "Delete" || evt.key === "Backspace") && !isTyping) {
      evt.preventDefault();
      if (state.mode === "vertex") deleteSelectedVertex();
      else if (state.mode === "edge") deleteSelectedEdge();
      else if (state.mode === "province") deleteSelectedProvince();
    }
  });

  document.addEventListener("keyup", (evt) => {
    if (evt.code === "Space") state.pan.spaceHeld = false;
  });

  function findProvinceAt(worldPoint) {
    for (const province of Array.from(state.provinces.values()).reverse()) {
      const loop = buildProvinceLoop(province.edgeIds);
      if (!loop.points.length || !loop.closed) continue;
      if (pointInPolygon(worldPoint, loop.points)) return province;
    }
    return null;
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

  modeButtons.forEach((btn) =>
    btn.addEventListener("click", () => {
      setMode(btn.dataset.mode);
    })
  );

  snapInput.addEventListener("change", () => {
    const val = parseInt(snapInput.value, 10);
    state.snapPx = clamp(val, SNAP_MIN, SNAP_MAX);
    snapInput.value = state.snapPx;
    draw();
  });

  zoomInBtn.addEventListener("click", () => zoomAt({ x: canvas.width / 2, y: canvas.height / 2 }, 1.2));
  zoomOutBtn.addEventListener("click", () => zoomAt({ x: canvas.width / 2, y: canvas.height / 2 }, 0.8));
  resetViewBtn.addEventListener("click", () => {
    state.view.scale = 1;
    state.view.offset = { x: 0, y: 0 };
    resizeCanvasIfNeeded();
    draw();
  });

  deleteVertexBtn.addEventListener("click", deleteSelectedVertex);
  startEdgeBtn.addEventListener("click", startEdgeDraft);
  finishEdgeBtn.addEventListener("click", finishEdgeDraft);
  cancelEdgeBtn.addEventListener("click", cancelEdgeDraft);
  deleteEdgeBtn.addEventListener("click", deleteSelectedEdge);

  startProvinceBtn.addEventListener("click", startProvinceDraft);
  finishProvinceBtn.addEventListener("click", finishProvinceDraft);
  cancelProvinceBtn.addEventListener("click", () => {
    state.drafts.province.clear();
    draw();
  });
  deleteProvinceBtn.addEventListener("click", deleteSelectedProvince);
  renameProvinceBtn.addEventListener("click", renameSelectedProvince);

  exportJsonBtn.addEventListener("click", exportJson);
  saveMapBtn.addEventListener("click", saveToDatabase);
  loadMapBtn.addEventListener("click", loadFromDatabase);

  imageInput.addEventListener("change", (evt) => {
    const file = evt.target.files?.[0];
    if (!file) return;
    const url = URL.createObjectURL(file);
    state.image.object.onload = () => {
      state.image.loaded = true;
      URL.revokeObjectURL(url);
      draw();
    };
    state.image.object.onerror = () => {
      state.image.loaded = false;
      URL.revokeObjectURL(url);
      hint.textContent = "Could not load that file. Please try another image.";
      draw();
    };
    state.image.object.src = url;
  });

  window.addEventListener("resize", draw);

  function loadBackground(src) {
    return new Promise((resolve) => {
      const img = state.image.object;
      img.onload = () => {
        state.image.loaded = true;
        resolve(true);
        draw();
      };
      img.onerror = () => {
        state.image.loaded = false;
        resolve(false);
        draw();
      };
      img.src = src;
    });
  }

  async function loadDefaultBackground() {
    await loadBackground(DEFAULT_BACKGROUND_PATH);
  }

  setMode("vertex");
  setStatus("Mode: vertex");
  resizeCanvasIfNeeded();
  draw();
  loadDefaultBackground().then(loadFromDatabase);
});
