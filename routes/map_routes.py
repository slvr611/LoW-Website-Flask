from flask import Blueprint, render_template, session, redirect, url_for, g, send_from_directory, after_this_request, request, jsonify
from pymongo import ASCENDING
from app_core import mongo
import datetime
import os

map_routes = Blueprint('map_routes', __name__)

@map_routes.route("/map")
def map_viewer():
    return render_template("map_viewer.html")

@map_routes.route("/map/editor")
def map_editor():
    global_modifiers = mongo.db.global_modifiers.find_one({"name": "global_modifiers"})
    if not global_modifiers:
        global_modifiers = {"name": "global_modifiers"}
        mongo.db.global_modifiers.insert_one(global_modifiers)
    current_session = global_modifiers.get("session_counter", 1)
    return render_template("map_editor.html", current_session=current_session)


@map_routes.route("/api/map-data", methods=["GET", "POST"])
def map_data():
    """
    Persist and retrieve shared map geometry (vertices, edges, provinces).
    Data is stored as a single document keyed by name=map.
    """
    if request.method == "GET":
        doc = mongo.db.map_data.find_one({"name": "map"})
        if not doc:
            return jsonify({"vertices": [], "edges": [], "provinces": []})
        doc.pop("_id", None)
        doc.pop("name", None)
        return jsonify(doc)

    payload = request.get_json(silent=True) or {}

    def clean_vertices(vertices):
        cleaned = []
        for item in vertices or []:
            if not isinstance(item, dict):
                continue
            vid = str(item.get("id", "")).strip()
            try:
                x_val = float(item.get("x"))
                y_val = float(item.get("y"))
            except (TypeError, ValueError):
                continue
            if not vid:
                continue
            cleaned.append({"id": vid, "x": x_val, "y": y_val})
        return cleaned

    def clean_edges(edges, vertex_ids):
        cleaned = []
        for item in edges or []:
            if not isinstance(item, dict):
                continue
            eid = str(item.get("id", "")).strip()
            verts = [vid for vid in item.get("vertexIds", []) if vid in vertex_ids]
            if not eid or len(verts) < 2:
                continue
            cleaned.append({"id": eid, "vertexIds": verts})
        return cleaned

    def clean_provinces(provinces, edge_ids):
        cleaned = []
        for item in provinces or []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id", "")).strip()
            name = str(item.get("name", pid)).strip() or pid
            edges = [eid for eid in item.get("edgeIds", []) if eid in edge_ids]
            if not pid or not edges:
                continue
            cleaned.append({"id": pid, "name": name, "edgeIds": edges})
        return cleaned

    vertices = clean_vertices(payload.get("vertices", []))
    vertex_ids = {v["id"] for v in vertices}
    edges = clean_edges(payload.get("edges", []), vertex_ids)
    edge_ids = {e["id"] for e in edges}
    provinces = clean_provinces(payload.get("provinces", []), edge_ids)

    mongo.db.map_data.update_one(
        {"name": "map"},
        {
            "$set": {
                "name": "map",
                "vertices": vertices,
                "edges": edges,
                "provinces": provinces,
                "updated_at": datetime.datetime.utcnow(),
            }
        },
        upsert=True,
    )
    return jsonify({"status": "ok"})
