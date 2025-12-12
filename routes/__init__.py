from flask import g
from app_core import app, mongo, discord

from .base_routes import base_routes
from .auth_routes import auth_routes

def register_routes(app, mongo, discord):
    app.register_blueprint(base_routes)
    app.register_blueprint(auth_routes)

@app.context_processor
def inject_permission_data():
    """Make permission data available to all templates"""
    return {
        'view_access_level': getattr(g, 'view_access_level', 0),
        'edit_access_level': getattr(g, 'edit_access_level', 0)
    }
