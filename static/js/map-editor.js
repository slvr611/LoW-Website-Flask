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
  const mergeEdgeBtn = document.getElementById("merge-edge");
  const cancelMergeBtn = document.getElementById("cancel-merge");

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
    merge: { active: false, sourceEdgeId: null },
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

  const GEOM_EPS = 1e-5;

  function pointsEqual(a, b, eps = GEOM_EPS) {
    return distance(a, b) <= eps;
  }

  function intersectionIsSharedEndpoint(a, b, c, d, point, eps = GEOM_EPS) {
    const onAB = pointsEqual(point, a, eps) || pointsEqual(point, b, eps);
    const onCD = pointsEqual(point, c, eps) || pointsEqual(point, d, eps);
    return onAB && onCD;
  }

  function segmentOverlapRange(a, b, c, d, eps = GEOM_EPS) {
    const abx = b.x - a.x;
    const aby = b.y - a.y;
    const lenSq = abx * abx + aby * aby;
    if (lenSq <= eps) return null;

    const cross1 = abx * (c.y - a.y) - aby * (c.x - a.x);
    const cross2 = abx * (d.y - a.y) - aby * (d.x - a.x);
    if (Math.abs(cross1) > eps || Math.abs(cross2) > eps) return null;

    const tC = ((c.x - a.x) * abx + (c.y - a.y) * aby) / lenSq;
    const tD = ((d.x - a.x) * abx + (d.y - a.y) * aby) / lenSq;
    const tStart = Math.max(0, Math.min(tC, tD));
    const tEnd = Math.min(1, Math.max(tC, tD));
    if (tEnd - tStart <= eps) return null;

    const start = { x: a.x + tStart * abx, y: a.y + tStart * aby };
    const end = { x: a.x + tEnd * abx, y: a.y + tEnd * aby };

    const cdx = d.x - c.x;
    const cdy = d.y - c.y;
    const lenSqCD = cdx * cdx + cdy * cdy;
    if (lenSqCD <= eps) return null;
    const projT = (pt) => ((pt.x - c.x) * cdx + (pt.y - c.y) * cdy) / lenSqCD;

    return {
      start,
      end,
      tStartOnAB: tStart,
      tEndOnAB: tEnd,
      tStartOnCD: projT(start),
      tEndOnCD: projT(end),
    };
  }

  function isPerfectCircle(edge) {
    const verts = edge.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
    if (verts.length < 6) return false;
    if (!pointsEqual(verts[0], verts[verts.length - 1], 1e-4)) return false;
    if (edgeSelfIntersects(edge)) return false;
    const unique = verts.slice(0, -1);
    const centroid = unique.reduce(
      (acc, v) => ({ x: acc.x + v.x / unique.length, y: acc.y + v.y / unique.length }),
      { x: 0, y: 0 }
    );
    const radii = unique.map((v) => distance(v, centroid));
    const mean = radii.reduce((sum, r) => sum + r, 0) / radii.length;
    if (mean <= GEOM_EPS) return false;
    const maxDev = Math.max(...radii.map((r) => Math.abs(r - mean)));
    return maxDev <= mean * 0.01;
  }

  function normalizeEdgeVertexIds(edge) {
    const filtered = edge.vertexIds.filter((vid) => state.vertices.has(vid));
    if (filtered.length < 2) return null;
    const cleaned = [filtered[0]];
    for (let i = 1; i < filtered.length; i += 1) {
      if (filtered[i] !== cleaned[cleaned.length - 1]) cleaned.push(filtered[i]);
    }
    if (cleaned.length < 2) return null;
    const first = state.vertices.get(cleaned[0]);
    const allSame = cleaned.every((vid) => {
      const v = state.vertices.get(vid);
      return v && first && pointsEqual(v, first);
    });
    if (allSame) return null;
    return cleaned;
  }

  function normalizeDraftPath(path) {
    if (!Array.isArray(path) || path.length < 2) return null;
    const cleaned = [path[0]];
    for (let i = 1; i < path.length; i += 1) {
      if (path[i] !== cleaned[cleaned.length - 1]) cleaned.push(path[i]);
    }
    if (cleaned.length < 2) return null;
    const first = state.vertices.get(cleaned[0]);
    const allSame = cleaned.every((vid) => {
      const v = state.vertices.get(vid);
      return v && first && pointsEqual(v, first);
    });
    if (allSame) return null;
    return cleaned;
  }

  function normalizeEdges() {
    const removed = new Set();
    for (const edge of state.edges.values()) {
      const cleaned = normalizeEdgeVertexIds(edge);
      if (!cleaned) {
        removed.add(edge.id);
      } else if (cleaned.length !== edge.vertexIds.length) {
        edge.vertexIds = cleaned;
      }
    }
    for (const edgeId of removed) {
      state.edges.delete(edgeId);
    }
    return removed;
  }

  function mergeNearbyVertices(eps = 1e-4) {
    const ids = Array.from(state.vertices.keys()).sort();
    const reps = new Map(ids.map((id) => [id, id]));

    const find = (id) => {
      let root = reps.get(id);
      while (root !== reps.get(root)) root = reps.get(root);
      let current = id;
      while (current !== root) {
        const parent = reps.get(current);
        reps.set(current, root);
        current = parent;
      }
      return root;
    };

    const union = (a, b) => {
      const ra = find(a);
      const rb = find(b);
      if (ra === rb) return;
      const keep = ra < rb ? ra : rb;
      const drop = ra < rb ? rb : ra;
      reps.set(drop, keep);
    };

    for (let i = 0; i < ids.length; i += 1) {
      const v1 = state.vertices.get(ids[i]);
      if (!v1) continue;
      for (let j = i + 1; j < ids.length; j += 1) {
        const v2 = state.vertices.get(ids[j]);
        if (!v2) continue;
        if (pointsEqual(v1, v2, eps)) union(ids[i], ids[j]);
      }
    }

    const toRemove = new Set();
    for (const id of ids) {
      const root = find(id);
      if (root !== id) toRemove.add(id);
    }
    if (!toRemove.size) return toRemove;

    for (const edge of state.edges.values()) {
      edge.vertexIds = edge.vertexIds.map((vid) => find(vid));
    }
    for (const vid of toRemove) {
      state.vertices.delete(vid);
    }
    return toRemove;
  }

  function queueEdgeInsertion(insertions, edgeId, segmentIndex, t, vertexId) {
    const eps = 1e-6;
    if (t <= eps || t >= 1 - eps) return;
    let bySegment = insertions.get(edgeId);
    if (!bySegment) {
      bySegment = new Map();
      insertions.set(edgeId, bySegment);
    }
    let list = bySegment.get(segmentIndex);
    if (!list) {
      list = [];
      bySegment.set(segmentIndex, list);
    }
    if (!list.some((item) => item.vertexId === vertexId)) {
      list.push({ t, vertexId });
    }
  }

  function applyEdgeInsertions(edgeId, insertions) {
    const edge = state.edges.get(edgeId);
    if (!edge) return;
    const bySegment = insertions.get(edgeId);
    if (!bySegment) return;
    const updated = [];
    for (let i = 0; i < edge.vertexIds.length - 1; i += 1) {
      const startId = edge.vertexIds[i];
      const endId = edge.vertexIds[i + 1];
      updated.push(startId);
      const hits = (bySegment.get(i) || []).slice().sort((a, b) => {
        if (a.t !== b.t) return a.t - b.t;
        return a.vertexId.localeCompare(b.vertexId);
      });
      hits.forEach((hit) => {
        const last = updated[updated.length - 1];
        if (hit.vertexId !== last && hit.vertexId !== endId) {
          updated.push(hit.vertexId);
        }
      });
    }
    updated.push(edge.vertexIds[edge.vertexIds.length - 1]);
    edge.vertexIds = updated;
  }

  function resolveSelfLoops() {
    const edgeIds = Array.from(state.edges.keys()).sort();
    const insertions = new Map();
    edgeIds.forEach((edgeId) => {
      const edge = state.edges.get(edgeId);
      if (!edge) return;
      if (isPerfectCircle(edge)) return;
      const verts = edge.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
      const segCount = verts.length - 1;
      for (let i = 0; i < segCount; i += 1) {
        for (let j = i + 2; j < segCount; j += 1) {
          if (i === 0 && j === segCount - 1 && edge.vertexIds[0] === edge.vertexIds[edge.vertexIds.length - 1]) {
            continue;
          }
          const a1 = verts[i];
          const a2 = verts[i + 1];
          const b1 = verts[j];
          const b2 = verts[j + 1];
          const hit = segmentIntersection(a1, a2, b1, b2);
          if (!hit) continue;
          if (intersectionIsSharedEndpoint(a1, a2, b1, b2, hit.point)) continue;
          const vid = ensureVertexAtPoint(hit.point);
          queueEdgeInsertion(insertions, edgeId, i, hit.tOnAB, vid);
          queueEdgeInsertion(insertions, edgeId, j, hit.tOnCD, vid);
        }
      }
    });
    for (const edgeId of insertions.keys()) {
      applyEdgeInsertions(edgeId, insertions);
    }
  }

  function resolveIntersections() {
    const edgeIds = Array.from(state.edges.keys()).sort();
    const insertions = new Map();
    for (let i = 0; i < edgeIds.length; i += 1) {
      const edgeA = state.edges.get(edgeIds[i]);
      if (!edgeA) continue;
      const vertsA = edgeA.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
      for (let j = i + 1; j < edgeIds.length; j += 1) {
        const edgeB = state.edges.get(edgeIds[j]);
        if (!edgeB) continue;
        const vertsB = edgeB.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
        for (let aIdx = 0; aIdx < vertsA.length - 1; aIdx += 1) {
          const a1 = vertsA[aIdx];
          const a2 = vertsA[aIdx + 1];
          for (let bIdx = 0; bIdx < vertsB.length - 1; bIdx += 1) {
            const b1 = vertsB[bIdx];
            const b2 = vertsB[bIdx + 1];
            const hit = segmentIntersection(a1, a2, b1, b2);
            if (!hit) continue;
            if (intersectionIsSharedEndpoint(a1, a2, b1, b2, hit.point)) continue;
            const vid = ensureVertexAtPoint(hit.point);
            queueEdgeInsertion(insertions, edgeA.id, aIdx, hit.tOnAB, vid);
            queueEdgeInsertion(insertions, edgeB.id, bIdx, hit.tOnCD, vid);
          }
        }
      }
    }
    for (const edgeId of insertions.keys()) {
      applyEdgeInsertions(edgeId, insertions);
    }
  }

  function resolveOverlaps() {
    const edgeIds = Array.from(state.edges.keys()).sort();
    const insertions = new Map();
    for (let i = 0; i < edgeIds.length; i += 1) {
      const edgeA = state.edges.get(edgeIds[i]);
      if (!edgeA) continue;
      const vertsA = edgeA.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
      for (let j = i + 1; j < edgeIds.length; j += 1) {
        const edgeB = state.edges.get(edgeIds[j]);
        if (!edgeB) continue;
        const vertsB = edgeB.vertexIds.map((vid) => state.vertices.get(vid)).filter(Boolean);
        for (let aIdx = 0; aIdx < vertsA.length - 1; aIdx += 1) {
          const a1 = vertsA[aIdx];
          const a2 = vertsA[aIdx + 1];
          for (let bIdx = 0; bIdx < vertsB.length - 1; bIdx += 1) {
            const b1 = vertsB[bIdx];
            const b2 = vertsB[bIdx + 1];
            const overlap = segmentOverlapRange(a1, a2, b1, b2);
            if (!overlap) continue;
            const startId = ensureVertexAtPoint(overlap.start);
            const endId = ensureVertexAtPoint(overlap.end);
            queueEdgeInsertion(insertions, edgeA.id, aIdx, overlap.tStartOnAB, startId);
            queueEdgeInsertion(insertions, edgeA.id, aIdx, overlap.tEndOnAB, endId);
            queueEdgeInsertion(insertions, edgeB.id, bIdx, overlap.tStartOnCD, startId);
            queueEdgeInsertion(insertions, edgeB.id, bIdx, overlap.tEndOnCD, endId);
          }
        }
      }
    }
    for (const edgeId of insertions.keys()) {
      applyEdgeInsertions(edgeId, insertions);
    }
  }

  function dedupeOverlappingSegments() {
    const claimed = new Map();
    const removed = new Set();
    const edgeIds = Array.from(state.edges.keys()).sort();

    const segmentKey = (a, b) => {
      const keyA = a < b ? a : b;
      const keyB = a < b ? b : a;
      return `${keyA}|${keyB}`;
    };

    for (const edgeId of edgeIds) {
      const edge = state.edges.get(edgeId);
      if (!edge) continue;
      const verts = edge.vertexIds;
      if (verts.length < 2) {
        removed.add(edgeId);
        continue;
      }
      const groups = [];
      let current = [];
      for (let i = 0; i < verts.length - 1; i += 1) {
        const a = verts[i];
        const b = verts[i + 1];
        const key = segmentKey(a, b);
        if (claimed.has(key)) {
          if (current.length >= 2) groups.push(current);
          current = [];
          continue;
        }
        claimed.set(key, edgeId);
        if (current.length === 0) current.push(a);
        if (current[current.length - 1] !== b) current.push(b);
      }
      if (current.length >= 2) groups.push(current);

      if (!groups.length) {
        removed.add(edgeId);
      } else {
        const newEdgeIds = [];
        groups.forEach((group, idx) => {
          const id = idx === 0 ? edgeId : newId("e");
          state.edges.set(id, { id, vertexIds: group.slice() });
          newEdgeIds.push(id);
        });
        if (groups.length > 1) {
          for (const province of state.provinces.values()) {
            let changed = false;
            const updatedEdges = [];
            province.edgeIds.forEach((eid) => {
              if (eid === edgeId) {
                updatedEdges.push(...newEdgeIds);
                changed = true;
              } else {
                updatedEdges.push(eid);
              }
            });
            if (changed) province.edgeIds = updatedEdges;
          }
        }
      }
    }

    for (const edgeId of removed) {
      state.edges.delete(edgeId);
    }
    return removed;
  }

  function mergeCollinearEdges(eps = 1e-6) {
    const removed = new Set();
    let merged = true;

    const cross = (a, b, c) => (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
    const dot = (a, b, c) => (b.x - a.x) * (c.x - a.x) + (b.y - a.y) * (c.y - a.y);

    while (merged) {
      merged = false;
      const usage = new Map();
      for (const edge of state.edges.values()) {
        edge.vertexIds.forEach((vid) => {
          if (!usage.has(vid)) usage.set(vid, new Set());
          usage.get(vid).add(edge.id);
        });
      }

      const endpoints = new Map();
      for (const edge of state.edges.values()) {
        if (edge.vertexIds.length < 2) continue;
        const start = edge.vertexIds[0];
        const end = edge.vertexIds[edge.vertexIds.length - 1];
        if (!endpoints.has(start)) endpoints.set(start, []);
        if (!endpoints.has(end)) endpoints.set(end, []);
        endpoints.get(start).push({ edgeId: edge.id, atStart: true });
        endpoints.get(end).push({ edgeId: edge.id, atStart: false });
      }

      const vertexIds = Array.from(endpoints.keys()).sort();
      for (const vid of vertexIds) {
        const list = endpoints.get(vid) || [];
        const usedBy = usage.get(vid);
        if (!usedBy || usedBy.size !== 2) continue;
        if (list.length !== 2) continue;
        const [aInfo, bInfo] = list;
        const edgeA = state.edges.get(aInfo.edgeId);
        const edgeB = state.edges.get(bInfo.edgeId);
        if (!edgeA || !edgeB) continue;

        const aNeighborId = aInfo.atStart ? edgeA.vertexIds[1] : edgeA.vertexIds[edgeA.vertexIds.length - 2];
        const bNeighborId = bInfo.atStart ? edgeB.vertexIds[1] : edgeB.vertexIds[edgeB.vertexIds.length - 2];
        const v = state.vertices.get(vid);
        const aNeighbor = state.vertices.get(aNeighborId);
        const bNeighbor = state.vertices.get(bNeighborId);
        if (!v || !aNeighbor || !bNeighbor) continue;

        const collinear = Math.abs(cross(v, aNeighbor, bNeighbor)) <= eps;
        const opposite = dot(v, aNeighbor, bNeighbor) < 0;
        if (!collinear || !opposite) continue;

        const keepId = aInfo.edgeId < bInfo.edgeId ? aInfo.edgeId : bInfo.edgeId;
        const dropId = keepId === aInfo.edgeId ? bInfo.edgeId : aInfo.edgeId;
        const keepEdge = state.edges.get(keepId);
        const dropEdge = state.edges.get(dropId);
        if (!keepEdge || !dropEdge) continue;

        const orient = (edge, atStart) => (atStart ? edge.vertexIds.slice() : edge.vertexIds.slice().reverse());
        const keepInfo = keepId === aInfo.edgeId ? aInfo : bInfo;
        const dropInfo = dropId === aInfo.edgeId ? aInfo : bInfo;
        const pathA = orient(keepEdge, keepInfo.atStart);
        const pathB = orient(dropEdge, dropInfo.atStart);
        const mergedPath = pathA.concat(pathB.slice(1));

        keepEdge.vertexIds = mergedPath;
        state.edges.delete(dropId);
        removed.add(dropId);

        for (const province of state.provinces.values()) {
          let changed = false;
          const updated = [];
          province.edgeIds.forEach((eid) => {
            if (eid === dropId) {
              if (updated[updated.length - 1] !== keepId) updated.push(keepId);
              changed = true;
            } else {
              updated.push(eid);
            }
          });
          if (changed) province.edgeIds = updated;
        }

        merged = true;
        break;
      }
    }

    return removed;
  }

  function validateAllEdges(options = {}) {
    mergeNearbyVertices();
    const removed = normalizeEdges();
    resolveSelfLoops();
    resolveIntersections();
    resolveOverlaps();
    const overlapRemoved = dedupeOverlappingSegments();
    const mergedRemoved = options.mergeCollinear === false ? new Set() : mergeCollinearEdges();
    const removedAfter = normalizeEdges();
    overlapRemoved.forEach((id) => removed.add(id));
    mergedRemoved.forEach((id) => removed.add(id));
    removedAfter.forEach((id) => removed.add(id));
    for (const province of state.provinces.values()) {
      province.edgeIds = province.edgeIds.filter((eid) => state.edges.has(eid));
    }
    return removed;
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

  function splitEdgeWithIntersections(edgeId, intersections, runValidation = true) {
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
    if (runValidation) cleanEdgesAndProvinces({ mergeCollinear: false });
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


  function cleanEdgesAndProvinces(options = {}) {
    const invalidEdgeIds = validateAllEdges(options);
    for (const province of state.provinces.values()) {
      province.edgeIds = province.edgeIds.filter((eid) => !invalidEdgeIds.has(eid) && state.edges.has(eid));
    }
  }

  function snapshotState() {
    return {
      vertices: new Map(Array.from(state.vertices.entries()).map(([id, v]) => [id, { ...v }])),
      edges: new Map(Array.from(state.edges.entries()).map(([id, e]) => [id, { id: e.id, vertexIds: e.vertexIds.slice() }])),
      provinces: new Map(Array.from(state.provinces.entries()).map(([id, p]) => [id, { ...p, edgeIds: p.edgeIds.slice() }])),
      counters: { ...state.counters },
      selection: { ...state.selection },
      drafts: { edge: state.drafts.edge.slice(), province: new Set(state.drafts.province) },
      merge: { ...state.merge },
      view: { scale: state.view.scale, offset: { ...state.view.offset } },
      snapPx: state.snapPx,
      pan: { active: state.pan.active, last: { ...state.pan.last }, spaceHeld: state.pan.spaceHeld },
      hover: { ...state.hover },
      statusText: state.statusText,
    };
  }

  function restoreState(snapshot) {
    state.vertices = snapshot.vertices;
    state.edges = snapshot.edges;
    state.provinces = snapshot.provinces;
    state.counters = snapshot.counters;
    state.selection = snapshot.selection;
    state.drafts.edge = snapshot.drafts.edge;
    state.drafts.province = snapshot.drafts.province;
    state.merge = snapshot.merge;
    state.view = snapshot.view;
    state.snapPx = snapshot.snapPx;
    state.pan = snapshot.pan;
    state.hover = snapshot.hover;
    state.statusText = snapshot.statusText;
  }

  function resetStateForTests() {
    state.vertices = new Map();
    state.edges = new Map();
    state.provinces = new Map();
    state.counters = { v: 1, e: 1, p: 1 };
    state.selection = { vertexId: null, edgeId: null, provinceId: null };
    state.drafts.edge = [];
    state.drafts.province = new Set();
    state.merge = { active: false, sourceEdgeId: null };
  }

  function runEdgeValidationTests() {
    const snapshot = snapshotState();
    const results = [];

    const expect = (id, ok, details) => {
      results.push({ id, ok: Boolean(ok), details: details || "" });
    };

    const addVertex = (x, y) => {
      const id = newId("v");
      state.vertices.set(id, { id, x, y });
      return id;
    };

    const addEdge = (vertexIds) => {
      const id = newId("e");
      state.edges.set(id, { id, vertexIds: vertexIds.slice() });
      return id;
    };

    const hasOverlaps = () => {
      const edgeIds = Array.from(state.edges.keys()).sort();
      for (let i = 0; i < edgeIds.length; i += 1) {
        const edgeA = state.edges.get(edgeIds[i]);
        if (!edgeA) continue;
        const vertsA = edgeA.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
        for (let j = i + 1; j < edgeIds.length; j += 1) {
          const edgeB = state.edges.get(edgeIds[j]);
          if (!edgeB) continue;
          const vertsB = edgeB.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
          for (let aIdx = 0; aIdx < vertsA.length - 1; aIdx += 1) {
            const a1 = vertsA[aIdx];
            const a2 = vertsA[aIdx + 1];
            for (let bIdx = 0; bIdx < vertsB.length - 1; bIdx += 1) {
              const b1 = vertsB[bIdx];
              const b2 = vertsB[bIdx + 1];
              if (segmentOverlapRange(a1, a2, b1, b2)) return true;
            }
          }
        }
      }
      return false;
    };

    const findVertexNear = (pt, eps = 1e-4) => {
      for (const v of state.vertices.values()) {
        if (pointsEqual(v, pt, eps)) return v.id;
      }
      return null;
    };

    const normalizeSerialized = (data) => {
      const norm = {
        vertices: (data.vertices || []).map((v) => ({ id: v.id, x: v.x, y: v.y })),
        edges: (data.edges || []).map((e) => ({ id: e.id, vertexIds: e.vertexIds.slice() })),
        provinces: (data.provinces || []).map((p) => ({ id: p.id, name: p.name, edgeIds: p.edgeIds.slice() })),
      };
      norm.vertices.sort((a, b) => a.id.localeCompare(b.id));
      norm.edges.sort((a, b) => a.id.localeCompare(b.id));
      norm.provinces.sort((a, b) => a.id.localeCompare(b.id));
      return norm;
    };

    const normalizeGeometry = (data) => {
      const fixed = (n) => Number(n).toFixed(6);
      const vertexMap = new Map((data.vertices || []).map((v) => [v.id, `${fixed(v.x)},${fixed(v.y)}`]));
      const vertices = Array.from(vertexMap.values()).sort();
      const edges = (data.edges || []).map((e) => {
        const coords = e.vertexIds.map((vid) => vertexMap.get(vid)).filter(Boolean);
        if (coords.length <= 1) return "";
        if (coords.length === 2) {
          const [a, b] = coords;
          return a < b ? `${a}|${b}` : `${b}|${a}`;
        }
        const forward = coords.join("|");
        const backward = coords.slice().reverse().join("|");
        return forward < backward ? forward : backward;
      }).filter(Boolean).sort();
      return { vertices, edges };
    };

    try {
      resetStateForTests();
      const e1 = addEdge([]);
      cleanEdgesAndProvinces();
      expect("E1", !state.edges.has(e1), "Edge with 0 vertices should be rejected.");

      resetStateForTests();
      const v1 = addVertex(0.1, 0.1);
      const e2 = addEdge([v1]);
      cleanEdgesAndProvinces();
      expect("E2", !state.edges.has(e2), "Edge with 1 vertex should be rejected.");

      resetStateForTests();
      const v2 = addVertex(0.2, 0.2);
      const e3 = addEdge([v2, v2]);
      cleanEdgesAndProvinces();
      expect("E3", !state.edges.has(e3), "Edge with identical vertices should be deleted.");

      resetStateForTests();
      const v3a = addVertex(0.3, 0.3);
      const v3b = addVertex(0.300001, 0.300001);
      const e4 = addEdge([v3a, v3b]);
      cleanEdgesAndProvinces();
      const mergedCount = state.vertices.size === 1;
      expect("E4", !state.edges.has(e4) && mergedCount, "Near-duplicate vertices should merge and edge should be deleted.");

      resetStateForTests();
      const v4a = addVertex(0.4, 0.4);
      const v4b = addVertex(0.5, 0.45);
      const v4c = addVertex(0.6, 0.5);
      const e5 = addEdge([v4a, v4b, v4c]);
      cleanEdgesAndProvinces();
      const kept = state.edges.get(e5);
      const sameOrder = kept && kept.vertexIds[0] === v4a && kept.vertexIds[1] === v4b && kept.vertexIds[2] === v4c;
      expect("E5", Boolean(kept) && sameOrder, "Valid edge should persist without reordering.");

      resetStateForTests();
      const v5a = addVertex(0.1, 0.2);
      const v5b = addVertex(0.2, 0.3);
      const v5c = addVertex(0.3, 0.4);
      const eV1 = addEdge([v5a, v5b, v5b, v5c]);
      cleanEdgesAndProvinces();
      const v1Edge = state.edges.get(eV1);
      const v1Ok = v1Edge && v1Edge.vertexIds.length === 3 && v1Edge.vertexIds[1] === v5b;
      expect("V1", Boolean(v1Ok), "Consecutive duplicate vertices should be removed.");

      resetStateForTests();
      const v6a = addVertex(0.2, 0.25);
      const v6b = addVertex(0.25, 0.3);
      const v6c = addVertex(0.2500005, 0.3000004);
      const v6d = addVertex(0.35, 0.4);
      const eV2 = addEdge([v6a, v6b, v6c, v6d]);
      cleanEdgesAndProvinces();
      const v2Edge = state.edges.get(eV2);
      const v2Kink = v2Edge && v2Edge.vertexIds.some((vid, idx, arr) => idx > 0 && vid === arr[idx - 1]);
      const v2Merged = state.vertices.size === 3;
      expect("V2", Boolean(v2Edge) && v2Merged && !v2Kink, "Near-duplicate vertices should merge without kinks.");

      resetStateForTests();
      const shared = addVertex(0.4, 0.3);
      const a1 = addVertex(0.35, 0.25);
      const a2 = addVertex(0.45, 0.35);
      const b1 = addVertex(0.5, 0.25);
      const b2 = addVertex(0.6, 0.35);
      const eA = addEdge([a1, shared, a2]);
      const eB = addEdge([b1, shared, b2]);
      state.vertices.get(shared).x = 0.42;
      state.vertices.get(shared).y = 0.32;
      const edgeAHas = state.edges.get(eA)?.vertexIds.includes(shared);
      const edgeBHas = state.edges.get(eB)?.vertexIds.includes(shared);
      expect("V3", Boolean(edgeAHas && edgeBHas), "Moving a shared vertex should keep edges in sync.");

      resetStateForTests();
      const mv1 = addVertex(0.6, 0.2);
      const mv2 = addVertex(0.7, 0.2);
      const mv3 = addVertex(0.8, 0.2);
      const mv4 = addVertex(0.7, 0.25);
      const eM1 = addEdge([mv1, mv2]);
      const eM2 = addEdge([mv2, mv3]);
      const eM3 = addEdge([mv4, mv2]);
      mergeVertices(mv2, mv1);
      const updatedEdges = [eM1, eM2, eM3].every((eid) => state.edges.get(eid)?.vertexIds.includes(mv1));
      const oldGone = !state.vertices.has(mv2);
      expect("V4", Boolean(updatedEdges && oldGone), "Merging vertices should update all references.");

      resetStateForTests();
      const s1a = addVertex(0.2, 0.2);
      const s1b = addVertex(0.8, 0.8);
      const s1c = addVertex(0.2, 0.8);
      const s1d = addVertex(0.8, 0.2);
      const eS1 = addEdge([s1a, s1b, s1c, s1d, s1a]);
      cleanEdgesAndProvinces();
      const s1Edge = state.edges.get(eS1);
      const s1Hit = findVertexNear({ x: 0.5, y: 0.5 }, 2e-4);
      const s1Inserted = s1Edge && s1Hit && s1Edge.vertexIds.includes(s1Hit);
      const s1Clean = s1Edge && !edgeSelfIntersects(s1Edge);
      expect("S1", Boolean(s1Inserted && s1Clean), "Figure-8 should insert intersection and remove self-intersection.");

      resetStateForTests();
      const s2a = addVertex(0.2, 0.2);
      const s2b = addVertex(0.8, 0.8);
      const s2c = addVertex(0.2, 0.8);
      const s2d = addVertex(0.8, 0.2);
      const eS2 = addEdge([s2a, s2b, s2c, s2d]);
      cleanEdgesAndProvinces();
      const s2Edge = state.edges.get(eS2);
      const s2Hit = findVertexNear({ x: 0.5, y: 0.5 }, 2e-4);
      const s2Inserted = s2Edge && s2Hit && s2Edge.vertexIds.includes(s2Hit);
      const s2Clean = s2Edge && !edgeSelfIntersects(s2Edge);
      expect("S2", Boolean(s2Inserted && s2Clean), "Single crossing should be split at the intersection.");

      resetStateForTests();
      const s3a = addVertex(0.1, 0.1);
      const s3b = addVertex(0.9, 0.9);
      const s3c = addVertex(0.1, 0.9);
      const s3d = addVertex(0.9, 0.1);
      const s3e = addVertex(0.1, 0.7);
      const s3f = addVertex(0.9, 0.7);
      const eS3 = addEdge([s3a, s3b, s3c, s3d, s3e, s3f]);
      cleanEdgesAndProvinces();
      const s3Edge = state.edges.get(eS3);
      const s3Hit1 = findVertexNear({ x: 0.5, y: 0.5 }, 2e-4);
      const s3Hit2 = findVertexNear({ x: 0.3, y: 0.7 }, 2e-4);
      const s3Inserted = s3Edge && s3Hit1 && s3Hit2 && s3Edge.vertexIds.includes(s3Hit1) && s3Edge.vertexIds.includes(s3Hit2);
      const s3Clean = s3Edge && !edgeSelfIntersects(s3Edge);
      expect("S3", Boolean(s3Inserted && s3Clean), "Multiple crossings should be split at all intersections.");

      resetStateForTests();
      const cCenter = { x: 0.5, y: 0.5 };
      const cR = 0.2;
      const cPts = [
        { x: cCenter.x + cR, y: cCenter.y },
        { x: cCenter.x + cR * 0.7071, y: cCenter.y + cR * 0.7071 },
        { x: cCenter.x, y: cCenter.y + cR },
        { x: cCenter.x - cR * 0.7071, y: cCenter.y + cR * 0.7071 },
        { x: cCenter.x - cR, y: cCenter.y },
        { x: cCenter.x - cR * 0.7071, y: cCenter.y - cR * 0.7071 },
        { x: cCenter.x, y: cCenter.y - cR },
        { x: cCenter.x + cR * 0.7071, y: cCenter.y - cR * 0.7071 },
      ];
      const cIds = cPts.map((p) => addVertex(p.x, p.y));
      const eS4 = addEdge(cIds.concat(cIds[0]));
      cleanEdgesAndProvinces();
      const s4Edge = state.edges.get(eS4);
      const s4Ok = s4Edge && s4Edge.vertexIds.length === cIds.length + 1 && isPerfectCircle(s4Edge);
      expect("S4", Boolean(s4Ok), "Perfect circle should be allowed without splitting.");

      resetStateForTests();
      const ncCenter = { x: 0.6, y: 0.6 };
      const ncR = 0.18;
      const starAngles = [0, 144, 288, 72, 216];
      const ncPts = starAngles.map((deg, idx) => {
        const rad = ((deg * Math.PI) / 180);
        const scale = idx === 2 ? 1.03 : 1;
        return {
          x: ncCenter.x + Math.cos(rad) * ncR * scale,
          y: ncCenter.y + Math.sin(rad) * ncR * scale,
        };
      });
      const ncIds = ncPts.map((p) => addVertex(p.x, p.y));
      const eS5 = addEdge([ncIds[0], ncIds[1], ncIds[2], ncIds[3], ncIds[4], ncIds[0]]);
      cleanEdgesAndProvinces();
      const s5Edge = state.edges.get(eS5);
      const s5Perfect = s5Edge && isPerfectCircle(s5Edge);
      const s5Clean = s5Edge && !edgeSelfIntersects(s5Edge);
      const s5Inserted = s5Edge && s5Edge.vertexIds.length > ncIds.length + 1;
      expect("S5", Boolean(s5Edge && !s5Perfect && s5Inserted && s5Clean), "Near-circle self-intersection should split.");

      resetStateForTests();
      const i1a = addVertex(0.2, 0.2);
      const i1b = addVertex(0.8, 0.8);
      const i1c = addVertex(0.2, 0.8);
      const i1d = addVertex(0.8, 0.2);
      const eI1a = addEdge([i1a, i1b]);
      const eI1b = addEdge([i1c, i1d]);
      cleanEdgesAndProvinces();
      const i1EdgeA = state.edges.get(eI1a);
      const i1EdgeB = state.edges.get(eI1b);
      const i1Hit = findVertexNear({ x: 0.5, y: 0.5 }, 2e-4);
      const i1Split = i1Hit && i1EdgeA?.vertexIds.includes(i1Hit) && i1EdgeB?.vertexIds.includes(i1Hit);
      expect("I1", Boolean(i1Split), "Crossing edges should both split at the intersection.");

      resetStateForTests();
      const i2a = addVertex(0.2, 0.5);
      const i2b = addVertex(0.8, 0.5);
      const i2c = addVertex(0.5, 0.2);
      const i2d = addVertex(0.5, 0.5);
      const eI2a = addEdge([i2a, i2b]);
      const eI2b = addEdge([i2c, i2d]);
      cleanEdgesAndProvinces();
      const i2EdgeA = state.edges.get(eI2a);
      const i2EdgeB = state.edges.get(eI2b);
      const i2Split = i2EdgeA?.vertexIds.includes(i2d) && i2EdgeB?.vertexIds.includes(i2d);
      expect("I2", Boolean(i2Split), "T-intersection should split the hit edge at the endpoint.");

      resetStateForTests();
      const i3a = addVertex(0.2, 0.2);
      const i3b = addVertex(0.5, 0.5);
      const i3c = addVertex(0.8, 0.2);
      const eI3a = addEdge([i3a, i3b]);
      const eI3b = addEdge([i3b, i3c]);
      cleanEdgesAndProvinces();
      const i3VertexCount = state.vertices.size;
      const i3EdgeA = state.edges.get(eI3a);
      const i3EdgeB = state.edges.get(eI3b);
      const i3Ok = i3VertexCount === 3 && i3EdgeA?.vertexIds.length === 2 && i3EdgeB?.vertexIds.length === 2;
      expect("I3", Boolean(i3Ok), "Shared endpoints should be allowed without splitting.");

      resetStateForTests();
      const i4a = addVertex(0.2, 0.4);
      const i4b = addVertex(0.8, 0.4);
      const i4c = addVertex(0.5, 0.1);
      const i4d = addVertex(0.5, 0.4);
      const eI4a = addEdge([i4a, i4b]);
      const eI4b = addEdge([i4c, i4d]);
      cleanEdgesAndProvinces();
      const i4EdgeA = state.edges.get(eI4a);
      const i4EdgeB = state.edges.get(eI4b);
      const i4Split = i4EdgeA?.vertexIds.includes(i4d) && i4EdgeA?.vertexIds.length === 3;
      const i4OtherUnchanged = i4EdgeB?.vertexIds.length === 2;
      expect("I4", Boolean(i4Split && i4OtherUnchanged), "Endpoint touching midpoint should split the hit edge only.");

      resetStateForTests();
      const i5a = addVertex(0.1, 0.6);
      const i5b = addVertex(0.9, 0.6);
      const i5c = addVertex(0.3, 0.2);
      const i5d = addVertex(0.3, 0.9);
      const i5e = addVertex(0.7, 0.2);
      const i5f = addVertex(0.7, 0.9);
      const eI5a = addEdge([i5a, i5b]);
      const eI5b = addEdge([i5c, i5d]);
      const eI5c = addEdge([i5e, i5f]);
      cleanEdgesAndProvinces();
      const i5Hit1 = findVertexNear({ x: 0.3, y: 0.6 }, 2e-4);
      const i5Hit2 = findVertexNear({ x: 0.7, y: 0.6 }, 2e-4);
      const i5EdgeA = state.edges.get(eI5a);
      const i5EdgeB = state.edges.get(eI5b);
      const i5EdgeC = state.edges.get(eI5c);
      const i5Split = i5Hit1 && i5Hit2 &&
        i5EdgeA?.vertexIds.includes(i5Hit1) &&
        i5EdgeA?.vertexIds.includes(i5Hit2) &&
        i5EdgeB?.vertexIds.includes(i5Hit1) &&
        i5EdgeC?.vertexIds.includes(i5Hit2);
      expect("I5", Boolean(i5Split), "Multiple intersections should be applied in one pass.");

      resetStateForTests();
      const o1a = addVertex(0.2, 0.5);
      const o1b = addVertex(0.8, 0.5);
      addEdge([o1a, o1b]);
      addEdge([o1a, o1b]);
      cleanEdgesAndProvinces();
      expect("O1", !hasOverlaps(), "Fully overlapping edges should be merged into one shared edge.");

      resetStateForTests();
      const o2a = addVertex(0.1, 0.5);
      const o2b = addVertex(0.9, 0.5);
      const o2c = addVertex(0.5, 0.5);
      const o2d = addVertex(1.1, 0.5);
      addEdge([o2a, o2b]);
      addEdge([o2c, o2d]);
      cleanEdgesAndProvinces();
      const o2SplitA = findVertexNear({ x: 0.5, y: 0.5 }, 2e-4);
      const o2SplitB = findVertexNear({ x: 0.9, y: 0.5 }, 2e-4);
      const o2Split = Boolean(o2SplitA && o2SplitB);
      expect("O2", Boolean(o2Split && !hasOverlaps()), "Partial overlap should be split into distinct segments.");

      resetStateForTests();
      const o3a = addVertex(0.1, 0.4);
      const o3b = addVertex(0.9, 0.4);
      const o3c = addVertex(0.3, 0.4);
      const o3d = addVertex(0.7, 0.4);
      const eO3Outer = addEdge([o3a, o3b]);
      addEdge([o3c, o3d]);
      cleanEdgesAndProvinces();
      const o3Outer = state.edges.get(eO3Outer);
      const o3Split = o3Outer && o3Outer.vertexIds.length >= 3;
      expect("O3", Boolean(o3Split && !hasOverlaps()), "Outer edge should be split to remove nested overlap.");

      resetStateForTests();
      const o4a = addVertex(0.2, 0.3);
      const o4b = addVertex(0.8, 0.3);
      const o4c = addVertex(0.2, 0.300005);
      const o4d = addVertex(0.8, 0.300005);
      addEdge([o4a, o4b]);
      addEdge([o4c, o4d]);
      cleanEdgesAndProvinces();
      expect("O4", !hasOverlaps(), "Nearly overlapping edges should be treated as overlapping.");

      resetStateForTests();
      const sp1a = addVertex(0.2, 0.2);
      const sp1b = addVertex(0.8, 0.2);
      const eSP1 = addEdge([sp1a, sp1b]);
      const sp1Insert = ensureVertexAtPoint({ x: 0.5, y: 0.2 });
      applyEdgeInsertions(eSP1, new Map([[eSP1, new Map([[0, [{ t: 0.5, vertexId: sp1Insert }]]])]]));
      const sp1Edge = state.edges.get(eSP1);
      const sp1Order = sp1Edge && sp1Edge.vertexIds[0] === sp1a && sp1Edge.vertexIds[1] === sp1Insert && sp1Edge.vertexIds[2] === sp1b;
      expect("SP1", Boolean(sp1Order), "Split at interior point should insert in order.");

      resetStateForTests();
      const sp2a = addVertex(0.2, 0.3);
      const sp2b = addVertex(0.8, 0.3);
      const sp2c = addVertex(0.5, 0.3);
      const eSP2 = addEdge([sp2a, sp2b]);
      applyEdgeInsertions(eSP2, new Map([[eSP2, new Map([[0, [{ t: 0.5, vertexId: sp2c }]]])]]));
      applyEdgeInsertions(eSP2, new Map([[eSP2, new Map([[0, [{ t: 0.5, vertexId: sp2c }]]])]]));
      const sp2Edge = state.edges.get(eSP2);
      const sp2Dup = sp2Edge && sp2Edge.vertexIds.filter((vid) => vid === sp2c).length === 1;
      expect("SP2", Boolean(sp2Dup), "Split at existing vertex should not duplicate.");

      resetStateForTests();
      const sp3a = addVertex(0.2, 0.4);
      const sp3b = addVertex(0.8, 0.4);
      const eSP3 = addEdge([sp3a, sp3b]);
      applyEdgeInsertions(eSP3, new Map([[eSP3, new Map([[0, [{ t: 0, vertexId: sp3a }, { t: 1, vertexId: sp3b }]]])]]));
      const sp3Edge = state.edges.get(eSP3);
      const sp3Ok = sp3Edge && sp3Edge.vertexIds.length === 2 && sp3Edge.vertexIds[0] === sp3a && sp3Edge.vertexIds[1] === sp3b;
      expect("SP3", Boolean(sp3Ok), "Endpoint splits should be no-ops.");

      resetStateForTests();
      const sp4a = addVertex(0.1, 0.6);
      const sp4b = addVertex(0.9, 0.6);
      const eSP4 = addEdge([sp4a, sp4b]);
      const sp4v1 = ensureVertexAtPoint({ x: 0.3, y: 0.6 });
      const sp4v2 = ensureVertexAtPoint({ x: 0.6, y: 0.6 });
      const sp4Map = new Map([[eSP4, new Map([[0, [{ t: 0.666, vertexId: sp4v2 }, { t: 0.333, vertexId: sp4v1 }]]])]]);
      applyEdgeInsertions(eSP4, sp4Map);
      const sp4Edge = state.edges.get(eSP4);
      const sp4Ok = sp4Edge && sp4Edge.vertexIds[0] === sp4a && sp4Edge.vertexIds[1] === sp4v1 && sp4Edge.vertexIds[2] === sp4v2 && sp4Edge.vertexIds[3] === sp4b;
      expect("SP4", Boolean(sp4Ok), "Multiple splits should preserve ordering.");

      resetStateForTests();
      const m1a = addVertex(0.2, 0.7);
      const m1b = addVertex(0.5, 0.7);
      const m1c = addVertex(0.8, 0.7);
      const eM1a = addEdge([m1a, m1b]);
      addEdge([m1b, m1c]);
      cleanEdgesAndProvinces();
      const m1Edge = state.edges.get(eM1a);
      const m1Ok = state.edges.size === 1 && m1Edge && m1Edge.vertexIds.length === 3;
      expect("M1", Boolean(m1Ok), "Collinear edges sharing endpoint should merge without extra vertices.");

      resetStateForTests();
      const m2a = addVertex(0.2, 0.8);
      const m2b = addVertex(0.5, 0.8);
      const m2c = addVertex(0.8, 0.8);
      const eM2a = addEdge([m2b, m2a]);
      addEdge([m2b, m2c]);
      cleanEdgesAndProvinces();
      const m2Edge = state.edges.get(eM2a);
      const m2Ok = state.edges.size === 1 && m2Edge && m2Edge.vertexIds.includes(m2a) && m2Edge.vertexIds.includes(m2c);
      expect("M2", Boolean(m2Ok), "Opposite direction collinear edges should merge.");

      resetStateForTests();
      const m3a = addVertex(0.2, 0.9);
      const m3b = addVertex(0.5, 0.9);
      const m3c = addVertex(0.8, 0.92);
      addEdge([m3a, m3b]);
      addEdge([m3b, m3c]);
      cleanEdgesAndProvinces();
      expect("M3", state.edges.size === 2, "Slight angle deviation should not merge.");

      resetStateForTests();
      const m4a = addVertex(0.1, 0.15);
      const m4b = addVertex(0.4, 0.15);
      const m4c = addVertex(0.7, 0.15);
      const m4d = addVertex(0.4, 0.3);
      addEdge([m4a, m4b]);
      addEdge([m4b, m4c]);
      addEdge([m4b, m4d]);
      cleanEdgesAndProvinces();
      expect("M4", state.edges.size === 3, "Shared vertex with 3+ edges should not merge.");

      resetStateForTests();
      const g1v1 = addVertex(0.2, 0.2);
      const g1v2 = addVertex(0.8, 0.2);
      const g1v3 = addVertex(0.8, 0.8);
      const g1v4 = addVertex(0.2, 0.8);
      const g1e12 = addEdge([g1v1, g1v2]);
      const g1e23 = addEdge([g1v2, g1v3]);
      const g1e31 = addEdge([g1v3, g1v1]);
      const g1e14 = addEdge([g1v1, g1v4]);
      const g1e43 = addEdge([g1v4, g1v3]);
      const g1p1 = newId("p");
      const g1p2 = newId("p");
      state.provinces.set(g1p1, { id: g1p1, name: g1p1, edgeIds: [g1e12, g1e23, g1e31] });
      state.provinces.set(g1p2, { id: g1p2, name: g1p2, edgeIds: [g1e31, g1e43, g1e14] });
      const g1Shared = state.provinces.get(g1p1)?.edgeIds.includes(g1e31) &&
        state.provinces.get(g1p2)?.edgeIds.includes(g1e31) &&
        state.edges.has(g1e31);
      expect("G1", Boolean(g1Shared && state.edges.size === 5), "Shared edge should be a single instance.");

      resetStateForTests();
      const g2v1 = addVertex(0.2, 0.2);
      const g2v2 = addVertex(0.8, 0.2);
      const g2v3 = addVertex(0.8, 0.8);
      const g2v4 = addVertex(0.2, 0.8);
      const g2e12 = addEdge([g2v1, g2v2]);
      const g2e23 = addEdge([g2v2, g2v3]);
      const g2e31 = addEdge([g2v3, g2v1]);
      const g2e14 = addEdge([g2v1, g2v4]);
      const g2e43 = addEdge([g2v4, g2v3]);
      const g2p1 = newId("p");
      const g2p2 = newId("p");
      state.provinces.set(g2p1, { id: g2p1, name: g2p1, edgeIds: [g2e12, g2e23, g2e31] });
      state.provinces.set(g2p2, { id: g2p2, name: g2p2, edgeIds: [g2e31, g2e43, g2e14] });
      const moved = state.vertices.get(g2v1);
      moved.x = 0.25;
      moved.y = 0.25;
      const loopA = buildProvinceLoop(state.provinces.get(g2p1).edgeIds);
      const loopB = buildProvinceLoop(state.provinces.get(g2p2).edgeIds);
      const g2HasA = loopA.points.some((pt) => pointsEqual(pt, moved, 1e-6));
      const g2HasB = loopB.points.some((pt) => pointsEqual(pt, moved, 1e-6));
      expect("G2", Boolean(g2HasA && g2HasB), "Editing shared edge should update both provinces.");

      resetStateForTests();
      const g3v1 = addVertex(0.2, 0.2);
      const g3v2 = addVertex(0.8, 0.2);
      const g3v3 = addVertex(0.8, 0.8);
      const g3v4 = addVertex(0.2, 0.8);
      const g3e12 = addEdge([g3v1, g3v2]);
      const g3e23 = addEdge([g3v2, g3v3]);
      const g3e31 = addEdge([g3v3, g3v1]);
      const g3e14 = addEdge([g3v1, g3v4]);
      const g3e43 = addEdge([g3v4, g3v3]);
      const g3p1 = newId("p");
      const g3p2 = newId("p");
      state.provinces.set(g3p1, { id: g3p1, name: g3p1, edgeIds: [g3e12, g3e23, g3e31] });
      state.provinces.set(g3p2, { id: g3p2, name: g3p2, edgeIds: [g3e31, g3e43, g3e14] });
      state.edges.delete(g3e31);
      const g3Validation = computeValidation();
      const g3Errors = g3Validation.filter((m) => m.code === "province-open");
      expect("G3", g3Errors.length >= 2, "Deleting shared edge should invalidate provinces.");

      resetStateForTests();
      const g4v1 = addVertex(0.2, 0.2);
      const g4v2 = addVertex(0.8, 0.2);
      const g4v3 = addVertex(0.8, 0.8);
      const g4v4 = addVertex(0.2, 0.8);
      const g4e12 = addEdge([g4v1, g4v2]);
      const g4e23 = addEdge([g4v2, g4v3]);
      const g4e31 = addEdge([g4v3, g4v1]);
      const g4e14 = addEdge([g4v1, g4v4]);
      const g4e43 = addEdge([g4v4, g4v3]);
      const g4p1 = newId("p");
      const g4p2 = newId("p");
      state.provinces.set(g4p1, { id: g4p1, name: g4p1, edgeIds: [g4e12, g4e23, g4e31] });
      state.provinces.set(g4p2, { id: g4p2, name: g4p2, edgeIds: [g4e31, g4e43, g4e14] });
      const g4Mid = ensureVertexAtPoint({ x: 0.5, y: 0.5 });
      const newEdgeIds = splitEdgeWithIntersections(g4e31, [{ segmentIndex: 0, t: 0.5, vertexId: g4Mid }]);
      const g4Prov1 = state.provinces.get(g4p1).edgeIds;
      const g4Prov2 = state.provinces.get(g4p2).edgeIds;
      const g4Updated = !g4Prov1.includes(g4e31) && !g4Prov2.includes(g4e31) &&
        newEdgeIds.every((eid) => g4Prov1.includes(eid) && g4Prov2.includes(eid));
      expect("G4", Boolean(g4Updated), "Splitting shared edge should update provinces with new edges.");

      resetStateForTests();
      const n1a = addVertex(0.2, 0.2);
      const n1b = addVertex(0.8, 0.8);
      const n1c = addVertex(0.2, 0.8);
      const n1d = addVertex(0.8, 0.2);
      const n1e = addVertex(0.500001, 0.500001);
      const eN1a = addEdge([n1a, n1e, n1b]);
      const eN1b = addEdge([n1c, n1d]);
      cleanEdgesAndProvinces();
      const n1Hit = findVertexNear({ x: 0.5, y: 0.5 }, 2e-4);
      const n1EdgeA = state.edges.get(eN1a);
      const n1EdgeB = state.edges.get(eN1b);
      const n1Split = n1Hit && n1EdgeA?.vertexIds.includes(n1Hit) && n1EdgeB?.vertexIds.includes(n1Hit);
      expect("N1", Boolean(n1Split), "Near-intersection should be treated as intersection.");

      resetStateForTests();
      const n2a = addVertex(0.1, 0.1);
      const n2b = addVertex(0.9, 0.11);
      const n2c = addVertex(0.1, 0.3);
      const n2d = addVertex(0.9, 0.31);
      const eN2a = addEdge([n2a, n2b]);
      const eN2b = addEdge([n2c, n2d]);
      cleanEdgesAndProvinces();
      const n2EdgeA = state.edges.get(eN2a);
      const n2EdgeB = state.edges.get(eN2b);
      const n2Ok = n2EdgeA && n2EdgeB && state.edges.size === 2;
      expect("N2", Boolean(n2Ok), "Very small angles should not destabilize splitting.");

      resetStateForTests();
      const n3a = addVertex(0.2, 0.25);
      const n3b = addVertex(0.8, 0.25);
      const n3c = addVertex(0.2, 0.75);
      const n3d = addVertex(0.8, 0.75);
      addEdge([n3a, n3b]);
      addEdge([n3c, n3d]);
      cleanEdgesAndProvinces();
      const n3Snapshot1 = serializeState();
      cleanEdgesAndProvinces();
      const n3Snapshot2 = serializeState();
      const n3Stable = JSON.stringify(n3Snapshot1) === JSON.stringify(n3Snapshot2);
      expect("N3", Boolean(n3Stable), "Repeated validation should be stable.");

      resetStateForTests();
      state.view.scale = 5;
      const n4a = addVertex(0.3, 0.3);
      const n4b = addVertex(0.7, 0.7);
      const n4c = addVertex(0.3, 0.7);
      const n4d = addVertex(0.7, 0.3);
      const eN4a = addEdge([n4a, n4b]);
      const eN4b = addEdge([n4c, n4d]);
      cleanEdgesAndProvinces();
      const n4Hit = findVertexNear({ x: 0.5, y: 0.5 }, 2e-4);
      const n4EdgeA = state.edges.get(eN4a);
      const n4EdgeB = state.edges.get(eN4b);
      const n4Split = n4Hit && n4EdgeA?.vertexIds.includes(n4Hit) && n4EdgeB?.vertexIds.includes(n4Hit);
      expect("N4", Boolean(n4Split), "High zoom edits should not change validation results.");

      resetStateForTests();
      const d1a = addVertex(0.2, 0.2);
      const d1b = addVertex(0.8, 0.8);
      const d1c = addVertex(0.2, 0.8);
      const d1d = addVertex(0.8, 0.2);
      addEdge([d1a, d1b]);
      addEdge([d1c, d1d]);
      cleanEdgesAndProvinces();
      const d1First = normalizeSerialized(serializeState());
      cleanEdgesAndProvinces();
      const d1Second = normalizeSerialized(serializeState());
      expect("D1", JSON.stringify(d1First) === JSON.stringify(d1Second), "Validation should be deterministic.");

      resetStateForTests();
      const d2v1 = addVertex(0.2, 0.2);
      const d2v2 = addVertex(0.8, 0.2);
      const d2v3 = addVertex(0.8, 0.8);
      const d2v4 = addVertex(0.2, 0.8);
      addEdge([d2v1, d2v2]);
      addEdge([d2v2, d2v3]);
      addEdge([d2v3, d2v4]);
      addEdge([d2v4, d2v1]);
      cleanEdgesAndProvinces();
      const d2First = normalizeSerialized(serializeState());

      resetStateForTests();
      const d2w1 = addVertex(0.2, 0.2);
      const d2w2 = addVertex(0.8, 0.2);
      const d2w3 = addVertex(0.8, 0.8);
      const d2w4 = addVertex(0.2, 0.8);
      addEdge([d2w3, d2w4]);
      addEdge([d2w2, d2w3]);
      addEdge([d2w4, d2w1]);
      addEdge([d2w1, d2w2]);
      cleanEdgesAndProvinces();
      const d2Second = normalizeSerialized(serializeState());
      const d2GeomFirst = normalizeGeometry(d2First);
      const d2GeomSecond = normalizeGeometry(d2Second);
      expect("D2", JSON.stringify(d2GeomFirst) === JSON.stringify(d2GeomSecond), "Edge insertion order should not affect final geometry.");

      resetStateForTests();
      const d3a = addVertex(0.3, 0.3);
      const d3b = addVertex(0.7, 0.3);
      const d3c = addVertex(0.7, 0.7);
      const d3d = addVertex(0.3, 0.7);
      addEdge([d3a, d3b]);
      addEdge([d3b, d3c]);
      addEdge([d3c, d3d]);
      addEdge([d3d, d3a]);
      cleanEdgesAndProvinces();
      const d3Snapshot = snapshotState();
      restoreState(d3Snapshot);
      cleanEdgesAndProvinces();
      const d3After = normalizeSerialized(serializeState());
      const d3Before = normalizeSerialized(serializeState());
      expect("D3", JSON.stringify(d3Before) === JSON.stringify(d3After), "Undo/redo equivalent should preserve topology.");

      resetStateForTests();
      const d4a = addVertex(0.25, 0.25);
      const d4b = addVertex(0.75, 0.25);
      const d4c = addVertex(0.75, 0.75);
      const d4d = addVertex(0.25, 0.75);
      addEdge([d4a, d4b]);
      addEdge([d4b, d4c]);
      addEdge([d4c, d4d]);
      addEdge([d4d, d4a]);
      cleanEdgesAndProvinces();
      const d4Saved = serializeState();
      const d4Baseline = normalizeSerialized(d4Saved);
      applyLoadedData(d4Saved);
      cleanEdgesAndProvinces();
      const d4After = normalizeSerialized(serializeState());
      expect("D4", JSON.stringify(d4Baseline) === JSON.stringify(d4After), "Save/load round-trip should preserve geometry.");

      resetStateForTests();
      const u1v = addVertex(0.2, 0.2);
      const eU1 = addEdge([u1v, u1v]);
      const u1Validation = computeValidation();
      const u1Warn = u1Validation.some((m) => m.code === "edge-zero" && m.text.includes(eU1));
      expect("U1", Boolean(u1Warn), "Invalid edge should surface validation warning.");

      resetStateForTests();
      const u2a = addVertex(0.2, 0.4);
      const u2b = addVertex(0.8, 0.4);
      const eU2 = addEdge([u2a, u2b]);
      const u2Before = state.edges.get(eU2).vertexIds.slice();
      applyEdgeInsertions(eU2, new Map([[eU2, new Map([[0, [{ t: 0, vertexId: u2a }, { t: 1, vertexId: u2b }]]])]]));
      const u2After = state.edges.get(eU2).vertexIds.slice();
      expect("U2", JSON.stringify(u2Before) === JSON.stringify(u2After), "Invalid split requests should be safely ignored.");

      resetStateForTests();
      const u3a = addVertex(0.2, 0.2);
      const u3b = addVertex(0.8, 0.8);
      const u3c = addVertex(0.2, 0.8);
      const u3d = addVertex(0.8, 0.2);
      addEdge([u3a, u3b]);
      addEdge([u3c, u3d]);
      const u3Pre = computeValidation().some((m) => m.code === "edge-intersect");
      cleanEdgesAndProvinces();
      const u3Post = computeValidation().every((m) => m.code !== "edge-intersect");
      expect("U3", Boolean(u3Pre && u3Post), "Auto-corrected geometry should be detectable via validation changes.");

      resetStateForTests();
      const u4a = addVertex(0.2, 0.2);
      const u4b = addVertex(0.8, 0.8);
      const u4c = addVertex(0.2, 0.8);
      const u4d = addVertex(0.8, 0.2);
      const u4e1 = addEdge([u4a, u4b]);
      const u4e2 = addEdge([u4b, u4c]);
      const u4e3 = addEdge([u4c, u4d]);
      const u4e4 = addEdge([u4d, u4a]);
      const u4p = newId("p");
      state.provinces.set(u4p, { id: u4p, name: u4p, edgeIds: [u4e1, u4e2, u4e3, u4e4] });
      const u4Validation = computeValidation();
      const u4Blocked = u4Validation.some((m) => m.code === "province-self" || m.code === "province-open");
      expect("U4", Boolean(u4Blocked), "Impossible geometry should be flagged by validation.");

      resetStateForTests();
      const bugData = {
        vertices: [
          { id: "v3", x: 0.46035125641724944, y: 0.3821623118610548 },
          { id: "v4", x: 0.45980960797003895, y: 0.387265230565419 },
          { id: "v5", x: 0.46107345434686353, y: 0.39184477299241244 },
          { id: "v6", x: 0.46414279554772314, y: 0.3964243154194059 },
          { id: "v7", x: 0.4672121367485828, y: 0.40100385784639936 },
          { id: "v8", x: 0.4710036758790565, y: 0.4036207392332528 },
          { id: "v9", x: 0.4744341160447232, y: 0.40191976633179805 },
          { id: "v10", x: 0.4769618087983723, y: 0.40676099689747686 },
          { id: "v11", x: 0.4805727984464425, y: 0.4117330715324984 },
          { id: "v12", x: 0.4841837880945127, y: 0.4174902105835759 },
          { id: "v13", x: 0.48761422826017936, y: 0.4182752749996319 },
          { id: "v14", x: 0.4905030199786355, y: 0.4191911834850306 },
          { id: "v15", x: 0.4920376905790653, y: 0.422985661495968 },
          { id: "v16", x: 0.49528758126232847, y: 0.43057461751784293 },
          { id: "v17", x: 0.4972736255687671, y: 0.43253727855798296 },
          { id: "v18", x: 0.5014262636640477, y: 0.4327989666966683 },
          { id: "v19", x: 0.5112662104550391, y: 0.43253727855798296 },
          { id: "v20", x: 0.5139355107320543, y: 0.440506782468741 },
          { id: "v21", x: 0.5167530967472439, y: 0.4454839195486513 },
          { id: "v22", x: 0.5224763183405978, y: 0.44841915423680356 },
          { id: "v23", x: 0.527054895615281, y: 0.45033343772907675 },
          { id: "v26", x: 0.527319044304205, y: 0.4550553370100173 },
          { id: "v27", x: 0.5354196040978751, y: 0.46028771188889744 },
          { id: "v28", x: 0.5369164466684446, y: 0.46386104107447407 },
          { id: "v29", x: 0.5379730414241408, y: 0.4690934159533542 },
          { id: "v30", x: 0.5382371901130648, y: 0.47764388221884113 },
          { id: "v31", x: 0.5390296361798369, y: 0.4794305468116295 },
          { id: "v32", x: 0.543872362143444, y: 0.47777150111832606 },
          { id: "v33", x: 0.5526773184409116, y: 0.4726667451389308 },
          { id: "v34", x: 0.5535578140706584, y: 0.4688381781543844 },
          { id: "v35", x: 0.5554949044561013, y: 0.46411627887344387 },
          { id: "v36", x: 0.5581363913453415, y: 0.4597772362909579 },
          { id: "v37", x: 0.5595603333761682, y: 0.45560925976591904 },
          { id: "v38", x: 0.5587436304147386, y: 0.4494275690955284 },
          { id: "v39", x: 0.5572009692653718, y: 0.44403503042561315 },
          { id: "v40", x: 0.5523007514967948, y: 0.4399577450898236 },
          { id: "v41", x: 0.5505766008004437, y: 0.4353543584203837 },
          { id: "v42", x: 0.549669153065522, y: 0.4264106357483292 },
          { id: "v43", x: 0.5467653203137727, y: 0.42193877441230193 },
          { id: "v44", x: 0.5446781905234528, y: 0.41865064107698774 },
          { id: "v45", x: 0.5437707427885311, y: 0.4057611584025562 },
          { id: "v46", x: 0.5414766175740664, y: 0.40029502675155154 },
          { id: "v47", x: 0.5378207386222614, y: 0.39783045686287777 },
          { id: "v48", x: 0.5322944099741841, y: 0.3961052579408061 },
          { id: "v49", x: 0.5266830608853672, y: 0.39647494342410716 },
          { id: "v50", x: 0.5208166504743313, y: 0.3948729729964692 },
          { id: "v51", x: 0.5156304035892126, y: 0.39006706171355526 },
          { id: "v52", x: 0.5110392997892714, y: 0.3866166638694119 },
          { id: "v53", x: 0.5078935434819044, y: 0.38267335204753383 },
          { id: "v54", x: 0.5069583186337683, y: 0.37725129829245146 },
          { id: "v57", x: 0.5070276225001593, y: 0.36946240689624316 },
          { id: "v58", x: 0.5055380327009592, y: 0.36565239077439754 },
          { id: "v59", x: 0.5017702467382765, y: 0.363493381638685 },
          { id: "v60", x: 0.49782721491686455, y: 0.36336638110129016 },
          { id: "v61", x: 0.49423467481291133, y: 0.3609533708907879 },
          { id: "v63", x: 0.48494664430025186, y: 0.3500313246748304 },
          { id: "v64", x: 0.4822303334899458, y: 0.34787231553911785 },
          { id: "v65", x: 0.4789882851034515, y: 0.3471103123147487 },
          { id: "v66", x: 0.4763595972225101, y: 0.3485073182260921 },
          { id: "v67", x: 0.47346804055347463, y: 0.35130133004877895 },
          { id: "v68", x: 0.47075172974316853, y: 0.35574634885759887 },
          { id: "v69", x: 0.4685611565090508, y: 0.35752435638112684 },
          { id: "v70", x: 0.4659324686281094, y: 0.35828635960549593 },
          { id: "v71", x: 0.46277804317097976, y: 0.3598103660542342 },
          { id: "v72", x: 0.46041222407813254, y: 0.3631123800265004 },
          { id: "v73", x: 0.459360748925756, y: 0.36857340313447917 },
          { id: "v74", x: 0.46032460114876783, y: 0.373145422480694 },
          { id: "v75", x: 0.4609379616543208, y: 0.3775904412895139 },
          { id: "v76", x: 0.5124025969674821, y: 0.3943615638923198 },
          { id: "v77", x: 0.5082547100717383, y: 0.3961428796874462 },
          { id: "v78", x: 0.5030314450919127, y: 0.3970335375850094 },
          { id: "v79", x: 0.4979618055526703, y: 0.3981468599569634 },
          { id: "v80", x: 0.4915095370481799, y: 0.40015084022648056 },
          { id: "v81", x: 0.48736165015243604, y: 0.40326814286795176 },
          { id: "v82", x: 0.4816775088508612, y: 0.40527212313746896 },
          { id: "v83", x: 0.5447011359474644, y: 0.4249062266285397 },
          { id: "v84", x: 0.5399825844995167, y: 0.4298303506363852 },
          { id: "v85", x: 0.5350752909936511, y: 0.43201885019542763 },
          { id: "v86", x: 0.5305454816036215, y: 0.43366022486470945 },
          { id: "v87", x: 0.5269593825031812, y: 0.437763661537914 },
          { id: "v88", x: 0.5243169936923305, y: 0.4432349104355201 },
          { id: "v90", x: 0.4881602888202103, y: 0.3539027855485355 }
        ],
        edges: [
          { id: "e51", vertexIds: ["v67", "v66", "v65", "v64", "v63", "v90", "v61", "v60", "v59", "v58", "v57", "v54", "v53", "v52", "v51"] },
          { id: "e53", vertexIds: ["v10", "v11", "v12", "v13", "v14", "v15", "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v88", "v87", "v86", "v85", "v84", "v83", "v43", "v44", "v45", "v46", "v47", "v48", "v49", "v50", "v51"] },
          { id: "e54", vertexIds: ["v51", "v76", "v77", "v78", "v79", "v80", "v81", "v82", "v10"] },
          { id: "e56", vertexIds: ["v67", "v68", "v69", "v70", "v71", "v72", "v73", "v74", "v75", "v3", "v4", "v5", "v6", "v7", "v8", "v9", "v10"] }
        ],
        provinces: []
      };
      applyLoadedData(bugData);
      const mergedBug = mergeEdges("e51", "e56");
      const mergedEdge = mergedBug ? state.edges.get(mergedBug) : null;
      const edge51 = bugData.edges.find((e) => e.id === "e51");
      const edge56 = bugData.edges.find((e) => e.id === "e56");
      const set51 = new Set(edge51?.vertexIds || []);
      const set56 = new Set(edge56?.vertexIds || []);
      const only51 = edge51?.vertexIds.filter((vid) => !set56.has(vid)) || [];
      const only56 = edge56?.vertexIds.filter((vid) => !set51.has(vid)) || [];
      const mergedUses51 = mergedEdge && only51.some((vid) => mergedEdge.vertexIds.includes(vid));
      const mergedUses56 = mergedEdge && only56.some((vid) => mergedEdge.vertexIds.includes(vid));
      const bugMerged = Boolean(mergedEdge && mergedUses51 && mergedUses56);
      const bugRemoved = !state.edges.has("e51") && !state.edges.has("e56");
      expect("B1", Boolean(bugMerged && bugRemoved), "Merging edges 51 and 56 should include vertices from both edges.");

      resetStateForTests();
      const blockData = {
        vertices: [
          { id: "v3", x: 0.46035125641724944, y: 0.3821623118610548 },
          { id: "v4", x: 0.45980960797003895, y: 0.387265230565419 },
          { id: "v5", x: 0.46107345434686353, y: 0.39184477299241244 },
          { id: "v6", x: 0.46414279554772314, y: 0.3964243154194059 },
          { id: "v7", x: 0.4672121367485828, y: 0.40100385784639936 },
          { id: "v8", x: 0.4710036758790565, y: 0.4036207392332528 },
          { id: "v9", x: 0.4744341160447232, y: 0.40191976633179805 },
          { id: "v10", x: 0.4769618087983723, y: 0.40676099689747686 },
          { id: "v11", x: 0.4805727984464425, y: 0.4117330715324984 },
          { id: "v12", x: 0.4841837880945127, y: 0.4174902105835759 },
          { id: "v13", x: 0.48761422826017936, y: 0.4182752749996319 },
          { id: "v14", x: 0.4905030199786355, y: 0.4191911834850306 },
          { id: "v15", x: 0.4920376905790653, y: 0.422985661495968 },
          { id: "v16", x: 0.49528758126232847, y: 0.43057461751784293 },
          { id: "v17", x: 0.4972736255687671, y: 0.43253727855798296 },
          { id: "v18", x: 0.5014262636640477, y: 0.4327989666966683 },
          { id: "v19", x: 0.5112662104550391, y: 0.43253727855798296 },
          { id: "v20", x: 0.5139355107320543, y: 0.440506782468741 },
          { id: "v21", x: 0.5167530967472439, y: 0.4454839195486513 },
          { id: "v22", x: 0.5224763183405978, y: 0.44841915423680356 },
          { id: "v23", x: 0.527054895615281, y: 0.45033343772907675 },
          { id: "v26", x: 0.527319044304205, y: 0.4550553370100173 },
          { id: "v27", x: 0.5354196040978751, y: 0.46028771188889744 },
          { id: "v28", x: 0.5369164466684446, y: 0.46386104107447407 },
          { id: "v29", x: 0.5379730414241408, y: 0.4690934159533542 },
          { id: "v30", x: 0.5382371901130648, y: 0.47764388221884113 },
          { id: "v31", x: 0.5390296361798369, y: 0.4794305468116295 },
          { id: "v32", x: 0.543872362143444, y: 0.47777150111832606 },
          { id: "v33", x: 0.5526773184409116, y: 0.4726667451389308 },
          { id: "v34", x: 0.5535578140706584, y: 0.4688381781543844 },
          { id: "v35", x: 0.5554949044561013, y: 0.46411627887344387 },
          { id: "v36", x: 0.5581363913453415, y: 0.4597772362909579 },
          { id: "v37", x: 0.5595603333761682, y: 0.45560925976591904 },
          { id: "v38", x: 0.5587436304147386, y: 0.4494275690955284 },
          { id: "v39", x: 0.5572009692653718, y: 0.44403503042561315 },
          { id: "v40", x: 0.5523007514967948, y: 0.4399577450898236 },
          { id: "v41", x: 0.5505766008004437, y: 0.4353543584203837 },
          { id: "v42", x: 0.549669153065522, y: 0.4264106357483292 },
          { id: "v43", x: 0.5467653203137727, y: 0.42193877441230193 },
          { id: "v44", x: 0.5446781905234528, y: 0.41865064107698774 },
          { id: "v45", x: 0.5437707427885311, y: 0.4057611584025562 },
          { id: "v46", x: 0.5414766175740664, y: 0.40029502675155154 },
          { id: "v47", x: 0.5378207386222614, y: 0.39783045686287777 },
          { id: "v48", x: 0.5322944099741841, y: 0.3961052579408061 },
          { id: "v49", x: 0.5266830608853672, y: 0.39647494342410716 },
          { id: "v50", x: 0.5208166504743313, y: 0.3948729729964692 },
          { id: "v51", x: 0.5156304035892126, y: 0.39006706171355526 },
          { id: "v52", x: 0.5110392997892714, y: 0.3866166638694119 },
          { id: "v53", x: 0.5078935434819044, y: 0.38267335204753383 },
          { id: "v54", x: 0.5069583186337683, y: 0.37725129829245146 },
          { id: "v57", x: 0.5070276225001593, y: 0.36946240689624316 },
          { id: "v58", x: 0.5055380327009592, y: 0.36565239077439754 },
          { id: "v59", x: 0.5017702467382765, y: 0.363493381638685 },
          { id: "v60", x: 0.49782721491686455, y: 0.36336638110129016 },
          { id: "v61", x: 0.49423467481291133, y: 0.3609533708907879 },
          { id: "v63", x: 0.48494664430025186, y: 0.3500313246748304 },
          { id: "v64", x: 0.4822303334899458, y: 0.34787231553911785 },
          { id: "v65", x: 0.4789882851034515, y: 0.3471103123147487 },
          { id: "v66", x: 0.4763595972225101, y: 0.3485073182260921 },
          { id: "v67", x: 0.47346804055347463, y: 0.35130133004877895 },
          { id: "v68", x: 0.47075172974316853, y: 0.35574634885759887 },
          { id: "v69", x: 0.4685611565090508, y: 0.35752435638112684 },
          { id: "v70", x: 0.4659324686281094, y: 0.35828635960549593 },
          { id: "v71", x: 0.46277804317097976, y: 0.3598103660542342 },
          { id: "v72", x: 0.46041222407813254, y: 0.3631123800265004 },
          { id: "v73", x: 0.459360748925756, y: 0.36857340313447917 },
          { id: "v74", x: 0.46032460114876783, y: 0.373145422480694 },
          { id: "v75", x: 0.4609379616543208, y: 0.3775904412895139 },
          { id: "v76", x: 0.5124025969674821, y: 0.3943615638923198 },
          { id: "v77", x: 0.5082547100717383, y: 0.3961428796874462 },
          { id: "v78", x: 0.5030314450919127, y: 0.3970335375850094 },
          { id: "v79", x: 0.4979618055526703, y: 0.3981468599569634 },
          { id: "v80", x: 0.4915095370481799, y: 0.40015084022648056 },
          { id: "v81", x: 0.48736165015243604, y: 0.40326814286795176 },
          { id: "v82", x: 0.4816775088508612, y: 0.40527212313746896 },
          { id: "v83", x: 0.5447011359474644, y: 0.4249062266285397 },
          { id: "v84", x: 0.5399825844995167, y: 0.4298303506363852 },
          { id: "v85", x: 0.5350752909936511, y: 0.43201885019542763 },
          { id: "v86", x: 0.5305454816036215, y: 0.43366022486470945 },
          { id: "v87", x: 0.5269593825031812, y: 0.437763661537914 },
          { id: "v88", x: 0.5243169936923305, y: 0.4432349104355201 },
          { id: "v90", x: 0.4881602888202103, y: 0.3539027855485355 }
        ],
        edges: [
          { id: "e53", vertexIds: ["v10", "v11", "v12", "v13", "v14", "v15", "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v88", "v87", "v86", "v85", "v84", "v83", "v43", "v44", "v45", "v46", "v47", "v48", "v49", "v50", "v51"] },
          { id: "e54", vertexIds: ["v51", "v76", "v77", "v78", "v79", "v80", "v81", "v82", "v10"] },
          { id: "e57", vertexIds: ["v10", "v9", "v8", "v7", "v6", "v5", "v4", "v3", "v75", "v74", "v73", "v72", "v71", "v70", "v69", "v68", "v67", "v66", "v65", "v64", "v63", "v90", "v61", "v60", "v59", "v58", "v57", "v54", "v53", "v52", "v51"] }
        ],
        provinces: []
      };
      applyLoadedData(blockData);
      const mergedBlocked = mergeEdges("e54", "e57");
      expect("B2", mergedBlocked === null, "Merging edges 54 and 57 should be blocked by intersecting geometry.");

      resetStateForTests();
      const deleteData = {
        vertices: [
          { id: "v3", x: 0.46035125641724944, y: 0.3821623118610548 },
          { id: "v4", x: 0.45980960797003895, y: 0.387265230565419 },
          { id: "v5", x: 0.46107345434686353, y: 0.39184477299241244 },
          { id: "v6", x: 0.46414279554772314, y: 0.3964243154194059 },
          { id: "v7", x: 0.4672121367485828, y: 0.40100385784639936 },
          { id: "v8", x: 0.4710036758790565, y: 0.4036207392332528 },
          { id: "v9", x: 0.4744341160447232, y: 0.40191976633179805 },
          { id: "v10", x: 0.4769618087983723, y: 0.40676099689747686 },
          { id: "v11", x: 0.4805727984464425, y: 0.4117330715324984 },
          { id: "v12", x: 0.4841837880945127, y: 0.4174902105835759 },
          { id: "v13", x: 0.48761422826017936, y: 0.4182752749996319 },
          { id: "v14", x: 0.4905030199786355, y: 0.4191911834850306 },
          { id: "v15", x: 0.4920376905790653, y: 0.422985661495968 },
          { id: "v16", x: 0.49528758126232847, y: 0.43057461751784293 },
          { id: "v17", x: 0.4972736255687671, y: 0.43253727855798296 },
          { id: "v18", x: 0.5014262636640477, y: 0.4327989666966683 },
          { id: "v19", x: 0.5112662104550391, y: 0.43253727855798296 },
          { id: "v20", x: 0.5139355107320543, y: 0.440506782468741 },
          { id: "v21", x: 0.5167530967472439, y: 0.4454839195486513 },
          { id: "v22", x: 0.5224763183405978, y: 0.44841915423680356 },
          { id: "v23", x: 0.527054895615281, y: 0.45033343772907675 },
          { id: "v26", x: 0.527319044304205, y: 0.4550553370100173 },
          { id: "v27", x: 0.5354196040978751, y: 0.46028771188889744 },
          { id: "v28", x: 0.5369164466684446, y: 0.46386104107447407 },
          { id: "v29", x: 0.5379730414241408, y: 0.4690934159533542 },
          { id: "v30", x: 0.5382371901130648, y: 0.47764388221884113 },
          { id: "v31", x: 0.5390296361798369, y: 0.4794305468116295 },
          { id: "v32", x: 0.543872362143444, y: 0.47777150111832606 },
          { id: "v33", x: 0.5526773184409116, y: 0.4726667451389308 },
          { id: "v34", x: 0.5535578140706584, y: 0.4688381781543844 },
          { id: "v35", x: 0.5554949044561013, y: 0.46411627887344387 },
          { id: "v36", x: 0.5581363913453415, y: 0.4597772362909579 },
          { id: "v37", x: 0.5595603333761682, y: 0.45560925976591904 },
          { id: "v38", x: 0.5587436304147386, y: 0.4494275690955284 },
          { id: "v39", x: 0.5572009692653718, y: 0.44403503042561315 },
          { id: "v40", x: 0.5523007514967948, y: 0.4399577450898236 },
          { id: "v41", x: 0.5505766008004437, y: 0.4353543584203837 },
          { id: "v42", x: 0.549669153065522, y: 0.4264106357483292 },
          { id: "v43", x: 0.5467653203137727, y: 0.42193877441230193 },
          { id: "v44", x: 0.5446781905234528, y: 0.41865064107698774 },
          { id: "v45", x: 0.5437707427885311, y: 0.4057611584025562 },
          { id: "v46", x: 0.5414766175740664, y: 0.40029502675155154 },
          { id: "v47", x: 0.5378207386222614, y: 0.39783045686287777 },
          { id: "v48", x: 0.5322944099741841, y: 0.3961052579408061 },
          { id: "v49", x: 0.5266830608853672, y: 0.39647494342410716 },
          { id: "v50", x: 0.5208166504743313, y: 0.3948729729964692 },
          { id: "v51", x: 0.5156304035892126, y: 0.39006706171355526 },
          { id: "v52", x: 0.5110392997892714, y: 0.3866166638694119 },
          { id: "v53", x: 0.5078935434819044, y: 0.38267335204753383 },
          { id: "v54", x: 0.5069583186337683, y: 0.37725129829245146 },
          { id: "v57", x: 0.5070276225001593, y: 0.36946240689624316 },
          { id: "v58", x: 0.5055380327009592, y: 0.36565239077439754 },
          { id: "v59", x: 0.5017702467382765, y: 0.363493381638685 },
          { id: "v60", x: 0.49782721491686455, y: 0.36336638110129016 },
          { id: "v61", x: 0.49423467481291133, y: 0.3609533708907879 },
          { id: "v63", x: 0.48494664430025186, y: 0.3500313246748304 },
          { id: "v64", x: 0.4822303334899458, y: 0.34787231553911785 },
          { id: "v65", x: 0.4789882851034515, y: 0.3471103123147487 },
          { id: "v66", x: 0.4763595972225101, y: 0.3485073182260921 },
          { id: "v67", x: 0.47346804055347463, y: 0.35130133004877895 },
          { id: "v68", x: 0.47075172974316853, y: 0.35574634885759887 },
          { id: "v69", x: 0.4685611565090508, y: 0.35752435638112684 },
          { id: "v70", x: 0.4659324686281094, y: 0.35828635960549593 },
          { id: "v71", x: 0.46277804317097976, y: 0.3598103660542342 },
          { id: "v72", x: 0.46041222407813254, y: 0.3631123800265004 },
          { id: "v73", x: 0.459360748925756, y: 0.36857340313447917 },
          { id: "v74", x: 0.46032460114876783, y: 0.373145422480694 },
          { id: "v75", x: 0.4609379616543208, y: 0.3775904412895139 },
          { id: "v76", x: 0.5124025969674821, y: 0.3943615638923198 },
          { id: "v77", x: 0.5082547100717383, y: 0.3961428796874462 },
          { id: "v78", x: 0.5030314450919127, y: 0.3970335375850094 },
          { id: "v79", x: 0.4979618055526703, y: 0.3981468599569634 },
          { id: "v80", x: 0.4915095370481799, y: 0.40015084022648056 },
          { id: "v81", x: 0.48736165015243604, y: 0.40326814286795176 },
          { id: "v82", x: 0.4816775088508612, y: 0.40527212313746896 },
          { id: "v83", x: 0.5447011359474644, y: 0.4249062266285397 },
          { id: "v84", x: 0.5399825844995167, y: 0.4298303506363852 },
          { id: "v85", x: 0.5350752909936511, y: 0.43201885019542763 },
          { id: "v86", x: 0.5305454816036215, y: 0.43366022486470945 },
          { id: "v87", x: 0.5269593825031812, y: 0.437763661537914 },
          { id: "v88", x: 0.5243169936923305, y: 0.4432349104355201 },
          { id: "v90", x: 0.4881602888202103, y: 0.3539027855485355 },
          { id: "v96", x: 0.5723260599575373, y: 0.42447509758622803 }
        ],
        edges: [
          { id: "e132", vertexIds: ["v51", "v76", "v77", "v78", "v79", "v80", "v81", "v82", "v10"] },
          { id: "e135", vertexIds: ["v10", "v9", "v8", "v7", "v6", "v5", "v4", "v3", "v75", "v74", "v73", "v72", "v71", "v70", "v69", "v68", "v67", "v66", "v65", "v64", "v63", "v90", "v61", "v60", "v59", "v58", "v57", "v54", "v53", "v52", "v51"] },
          { id: "e177", vertexIds: ["v10", "v11", "v12"] },
          { id: "e199", vertexIds: ["v12", "v13", "v14", "v15", "v16", "v17", "v18", "v19", "v20", "v21", "v22"] },
          { id: "e213", vertexIds: ["v22", "v88", "v87", "v86", "v85", "v84", "v83", "v43"] },
          { id: "e216", vertexIds: ["v43", "v44", "v45", "v46", "v47", "v48", "v49", "v50", "v51"] },
          { id: "e220", vertexIds: ["v43", "v42", "v41", "v40", "v39", "v38", "v37"] },
          { id: "e223", vertexIds: ["v37", "v36", "v35", "v34", "v33", "v32", "v31", "v30", "v29", "v28", "v27", "v26", "v23", "v22"] },
          { id: "e224", vertexIds: ["v43", "v96"] },
          { id: "e226", vertexIds: ["v37", "v96"] }
        ],
        provinces: [
          { id: "p1", name: "Province 1", edgeIds: ["e135", "e132"] },
          { id: "p2", name: "Province 1", edgeIds: ["e216", "e213", "e177", "e199", "e132"] },
          { id: "p3", name: "Province 1", edgeIds: ["e213", "e220", "e223"] }
        ]
      };
      applyLoadedData(deleteData);
      state.selection.vertexId = "v96";
      deleteSelectedVertex();
      const mergedAfterDelete = mergeEdges("e220", "e223");
      expect("B3", Boolean(mergedAfterDelete), "Merging edges 220 and 223 should work after deleting vertex 96.");
    } finally {
      restoreState(snapshot);
      draw();
    }

    console.table(results.map((r) => ({ id: r.id, ok: r.ok, details: r.details })));
    return results;
  }

  window.runEdgeValidationTests = runEdgeValidationTests;

  function mergeEdges(edgeIdA, edgeIdB) {
    if (edgeIdA === edgeIdB) return null;
    const edgeA = state.edges.get(edgeIdA);
    const edgeB = state.edges.get(edgeIdB);
    if (!edgeA || !edgeB) return null;

    const pathA = normalizeEdgeVertexIds(edgeA);
    const pathB = normalizeEdgeVertexIds(edgeB);
    if (!pathA || !pathB) return null;

    const edgeUsageCount = (vertexId) => {
      let count = 0;
      for (const edge of state.edges.values()) {
        if (edge.vertexIds.includes(vertexId)) count += 1;
      }
      return count;
    };

    const variantsA = [pathA, pathA.slice().reverse()];
    const variantsB = [pathB, pathB.slice().reverse()];

    const tryJoin = (p1, p2) => {
      const aStart = p1[0];
      const aEnd = p1[p1.length - 1];
      const bStart = p2[0];
      const bEnd = p2[p2.length - 1];
      if (aEnd === bStart) {
        if (edgeUsageCount(aEnd) > 2) return null;
        return p1.concat(p2.slice(1));
      }
      if (aStart === bEnd) {
        if (edgeUsageCount(aStart) > 2) return null;
        return p2.concat(p1.slice(1));
      }
      return null;
    };

    let best = null;
    for (let i = 0; i < variantsA.length; i += 1) {
      for (let j = 0; j < variantsB.length; j += 1) {
        const mergedAB = tryJoin(variantsA[i], variantsB[j]);
        if (mergedAB) {
          const clean = normalizeDraftPath(mergedAB);
          if (clean && (!best || clean.length > best.length)) best = clean;
        }
        const mergedBA = tryJoin(variantsB[j], variantsA[i]);
        if (mergedBA) {
          const clean = normalizeDraftPath(mergedBA);
          if (clean && (!best || clean.length > best.length)) best = clean;
        }
      }
    }

    // If the merged path is identical to one of the inputs, abort to avoid losing an edge.
    const equalsPath = (a, b) => a.length === b.length && a.every((v, idx) => v === b[idx]);
    if (!best) return null;
    if (equalsPath(best, pathA) || equalsPath(best, pathB)) return null;

    const newEdgeId = newId("e");
    state.edges.set(newEdgeId, { id: newEdgeId, vertexIds: best });

    // Update provinces to replace either edge with the merged one.
    for (const province of state.provinces.values()) {
      let changed = false;
      const updated = [];
      for (const eid of province.edgeIds) {
        if (eid === edgeIdA || eid === edgeIdB) {
          if (updated[updated.length - 1] !== newEdgeId) {
            updated.push(newEdgeId);
          }
          changed = true;
        } else {
          updated.push(eid);
        }
      }
      if (changed) {
        // Collapse consecutive duplicates that might arise.
        const cleaned = [];
        updated.forEach((eid, idx) => {
          if (idx === 0 || eid !== updated[idx - 1]) cleaned.push(eid);
        });
        province.edgeIds = cleaned;
      }
    }

    state.edges.delete(edgeIdA);
    state.edges.delete(edgeIdB);

    cleanEdgesAndProvinces();
    return state.edges.has(newEdgeId) ? newEdgeId : null;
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
      splitEdgeWithIntersections(edgeId, hits, false);
    }

    // Build the new edge path with intersection vertices inserted.
    const adjustedDraft = applyIntersectionsToNewEdge(draft, intersectionsByDraftSegment);
    const normalizedDraft = normalizeDraftPath(adjustedDraft);
    if (!normalizedDraft || normalizedDraft.length < 2) {
      setStatus("Edge invalid after validation.");
      state.drafts.edge = [];
      draw();
      return;
    }

    const id = newId("e");
    state.edges.set(id, { id, vertexIds: normalizedDraft.slice() });
    cleanEdgesAndProvinces();
    if (!state.edges.has(id)) {
      setStatus("Edge invalid after validation.");
      state.drafts.edge = [];
      draw();
      return;
    }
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
    cleanEdgesAndProvinces();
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

  function edgeSelfIntersects(edge) {
    const verts = edge.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
    const segCount = verts.length - 1;
    for (let i = 0; i < segCount; i += 1) {
      for (let j = i + 2; j < segCount; j += 1) {
        if (i === 0 && j === segCount - 1 && edge.vertexIds[0] === edge.vertexIds[edge.vertexIds.length - 1]) {
          continue;
        }
        const a1 = verts[i];
        const a2 = verts[i + 1];
        const b1 = verts[j];
        const b2 = verts[j + 1];
        const hit = segmentIntersection(a1, a2, b1, b2);
        if (hit && !intersectionIsSharedEndpoint(a1, a2, b1, b2, hit.point)) return true;
        if (segmentOverlapRange(a1, a2, b1, b2)) return true;
      }
    }
    return false;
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
      if (edgeSelfIntersects(edge) && !isPerfectCircle(edge)) {
        messages.push({ type: "error", code: "edge-self", text: `Edge ${edge.id} self-intersects.` });
      }
      edge.vertexIds.forEach((vid) => vertexUsage.set(vid, (vertexUsage.get(vid) || 0) + 1));
    }

    const edgeIds = Array.from(state.edges.keys()).sort();
    for (let i = 0; i < edgeIds.length; i += 1) {
      const edgeA = state.edges.get(edgeIds[i]);
      if (!edgeA) continue;
      const vertsA = edgeA.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
      for (let j = i + 1; j < edgeIds.length; j += 1) {
        const edgeB = state.edges.get(edgeIds[j]);
        if (!edgeB) continue;
        const vertsB = edgeB.vertexIds.map((id) => state.vertices.get(id)).filter(Boolean);
        let intersects = false;
        let overlaps = false;
        for (let aIdx = 0; aIdx < vertsA.length - 1; aIdx += 1) {
          const a1 = vertsA[aIdx];
          const a2 = vertsA[aIdx + 1];
          for (let bIdx = 0; bIdx < vertsB.length - 1; bIdx += 1) {
            const b1 = vertsB[bIdx];
            const b2 = vertsB[bIdx + 1];
            const hit = segmentIntersection(a1, a2, b1, b2);
            if (hit && !intersectionIsSharedEndpoint(a1, a2, b1, b2, hit.point)) {
              intersects = true;
              break;
            }
            if (segmentOverlapRange(a1, a2, b1, b2)) {
              overlaps = true;
              break;
            }
          }
          if (intersects || overlaps) break;
        }
        if (intersects) {
          messages.push({ type: "error", code: "edge-intersect", text: `Edges ${edgeA.id} and ${edgeB.id} intersect.` });
        }
        if (overlaps) {
          messages.push({ type: "error", code: "edge-overlap", text: `Edges ${edgeA.id} and ${edgeB.id} overlap.` });
        }
      }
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
      validation
        .filter((m) => ["edge-invalid", "edge-zero", "edge-self", "edge-intersect", "edge-overlap"].includes(m.code))
        .flatMap((m) => m.text.match(/e\d+/g) || [])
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
        ctx.lineWidth = selected ? 2.2 : 1.5;
      } else {
        ctx.fillStyle = "rgba(255, 255, 255, 0.08)";
        ctx.strokeStyle = selected ? "#00c2ff" : "rgba(255,255,255,0.25)";
        ctx.lineWidth = selected ? 2.2 : 1.2;
      }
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
      ctx.fillStyle = "#f8f8f8";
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
    cleanEdgesAndProvinces();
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

    cleanEdgesAndProvinces();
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
          if (state.merge.active) {
            if (!state.merge.sourceEdgeId) {
              state.merge.sourceEdgeId = hitEdge.id;
              setStatus(`Merge mode: source edge ${hitEdge.id} chosen. Click another edge to merge.`);
            } else {
              const target = hitEdge.id;
              const source = state.merge.sourceEdgeId;
              const mergedId = mergeEdges(source, target);
              if (mergedId) {
                setStatus(`Merged ${source} + ${target} into ${mergedId}.`);
                state.selection = { vertexId: null, edgeId: mergedId, provinceId: null };
              } else {
                setStatus("Could not merge those edges (they must share a vertex).");
              }
              state.merge.active = false;
              state.merge.sourceEdgeId = null;
              draw();
            }
          } else {
            state.selection = { vertexId: null, edgeId: hitEdge.id, provinceId: null };
            setStatus(`Selected edge ${hitEdge.id}`);
          }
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
  mergeEdgeBtn.addEventListener("click", () => {
    state.merge.active = true;
    state.merge.sourceEdgeId = state.selection.edgeId || null;
    if (state.merge.sourceEdgeId) {
      setStatus(`Merge mode: source edge ${state.merge.sourceEdgeId} selected. Click another edge to merge.`);
    } else {
      setStatus("Merge mode: click a source edge, then another edge to merge.");
    }
  });
  cancelMergeBtn.addEventListener("click", () => {
    state.merge.active = false;
    state.merge.sourceEdgeId = null;
    setStatus("Merge mode cancelled.");
  });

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
