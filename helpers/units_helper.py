import json
import os

_UNITS_FILE = os.path.join(os.path.dirname(__file__), '..', 'json-data', 'units.json')

_units_cache = None


def load_all_units():
    """Load all unit definitions from json-data/units.json. Results are cached."""
    global _units_cache
    if _units_cache is not None:
        return _units_cache

    with open(_UNITS_FILE, 'r', encoding='utf-8') as f:
        data = json.load(f)

    _units_cache = {unit['id']: unit for unit in data['units']}
    return _units_cache


def get_unit(unit_id):
    """Return a single unit definition by id, or None if not found."""
    return load_all_units().get(unit_id)


def get_units_by_type(unit_type):
    """Return all units of a given type (infantry, ranged, cavalry, support)."""
    return [u for u in load_all_units().values() if u['unit_type'] == unit_type]


def get_units_list():
    """Return all unit definitions as a sorted list."""
    type_order = {'infantry': 0, 'cavalry': 1, 'ranged': 2, 'support': 3}
    return sorted(
        load_all_units().values(),
        key=lambda u: (u.get('tier', 99), type_order.get(u['unit_type'], 99), u['name'])
    )
