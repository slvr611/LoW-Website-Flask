import json
import os

_UNITS_DIR = os.path.join(os.path.dirname(__file__), '..', 'json-data', 'units')

_units_cache = None


def load_all_units():
    """Load all unit definitions from json-data/units/. Results are cached."""
    global _units_cache
    if _units_cache is not None:
        return _units_cache

    units = {}
    for filename in os.listdir(_UNITS_DIR):
        if filename.endswith('.json'):
            filepath = os.path.join(_UNITS_DIR, filename)
            with open(filepath, 'r', encoding='utf-8') as f:
                unit = json.load(f)
            units[unit['id']] = unit

    _units_cache = units
    return units


def get_unit(unit_id):
    """Return a single unit definition by id, or None if not found."""
    return load_all_units().get(unit_id)


def get_units_by_type(unit_type):
    """Return all units of a given type (infantry, cavalry, ranged, support)."""
    return [u for u in load_all_units().values() if u['unit_type'] == unit_type]


def get_units_list():
    """Return all unit definitions as a sorted list."""
    type_order = {'infantry': 0, 'cavalry': 1, 'ranged': 2, 'support': 3}
    return sorted(
        load_all_units().values(),
        key=lambda u: (type_order.get(u['unit_type'], 99), u['name'])
    )
