from flask import g
from app_core import app, mongo, discord

from .base_routes import base_routes
from .auth_routes import auth_routes
from .map_routes import map_routes

def register_routes(app, mongo, discord):
    app.register_blueprint(base_routes)
    app.register_blueprint(auth_routes)
    app.register_blueprint(map_routes)

@app.context_processor
def inject_permission_data():
    """Make permission data available to all templates"""
    owned_houses = []
    owned_provinces = []
    if getattr(g, "user", None):
        owned_houses = list(mongo.db.houses.find({"owner_id": g.user.get("id")}, {"_id": 0, "id": 1, "name": 1}))
        owned_houses.sort(key=lambda item: item.get("name", item.get("id", "")))
        if owned_houses:
            house_names = [item.get("name") for item in owned_houses if item.get("name")]
            owned_provinces = [
                {"id": item.get("id"), "name": item.get("name") or item.get("id")}
                for item in mongo.db.province_details.find({"house": {"$in": house_names}}, {"_id": 0, "id": 1, "name": 1})
                if item.get("id")
            ]
            owned_provinces.sort(key=lambda item: item.get("name", item.get("id", "")))
    return {
        'view_access_level': getattr(g, 'view_access_level', 0),
        'edit_access_level': getattr(g, 'edit_access_level', 0),
        'owned_houses': owned_houses,
        'owned_provinces': owned_provinces,
    }
