from flask import Blueprint, render_template, session, redirect, url_for, g, send_from_directory, after_this_request, request, jsonify, abort, flash, current_app
from werkzeug.utils import secure_filename
from pymongo import ASCENDING
from app_core import mongo
import datetime
import json
import os
import re
import random
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from bson import ObjectId
import logging
import heapq
import threading

map_routes = Blueprint('map_routes', __name__)
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "schemas", "province_details.json")
TERRAIN_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "terrain_rules.json")
HOUSE_UPLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "uploads", "houses")
HOUSE_ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
RICHNESS_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "richness_rules.json")
FOOD_MOUNTS_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "food_mounts_rules.json")
BUILDINGS_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "buildings.json")
POPULATION_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "population_rules.json")
MIGRATION_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "migration_rules.json")
TRADE_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "trade_rules.json")
TRADE_PRICES_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "json-data", "trade_prices.json")

from helpers.units_helper import load_all_units

def slugify(text):
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", str(text).strip().lower())
    return cleaned.strip("-") or "house"

def save_house_crest(file_storage, house_id):
    if not file_storage or not file_storage.filename:
        return None
    _, ext = os.path.splitext(file_storage.filename)
    ext = ext.lower()
    if ext not in HOUSE_ALLOWED_EXTENSIONS:
        return None
    bucket = os.getenv("S3_BUCKET_NAME")
    if not bucket:
        logging.warning("House crest upload skipped: S3_BUCKET_NAME not set.")
        return None
    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    prefix = (os.getenv("S3_HOUSE_PREFIX") or "houses").strip("/")
    filename = secure_filename(f"{house_id}{ext}")
    key = f"{prefix}/{filename}" if prefix else filename
    try:
        logging.info(
            "Uploading house crest to S3 bucket=%s key=%s region=%s filename=%s content_type=%s",
            bucket,
            key,
            region or "default",
            file_storage.filename,
            file_storage.mimetype,
        )
        client_kwargs = {}
        if region:
            client_kwargs["region_name"] = region
        s3_client = boto3.client("s3", **client_kwargs)
        file_storage.stream.seek(0)
        extra = {"ContentType": file_storage.mimetype or "application/octet-stream"}
        acl = os.getenv("S3_OBJECT_ACL")
        if acl:
            extra["ACL"] = acl
        s3_client.upload_fileobj(file_storage.stream, bucket, key, ExtraArgs=extra)
    except (BotoCoreError, ClientError, OSError, ValueError):
        logging.exception("House crest upload failed for bucket=%s key=%s", bucket, key)
        return None
    public_base = os.getenv("S3_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if public_base:
        return {"url": f"{public_base}/{key}", "key": key}
    if region and region != "us-east-1":
        return {"url": f"https://{bucket}.s3.{region}.amazonaws.com/{key}", "key": key}
    return {"url": f"https://{bucket}.s3.amazonaws.com/{key}", "key": key}

def get_house_crest_url(house):
    if not house or not isinstance(house, dict):
        return None
    key = house.get("crest_key")
    if not key:
        return house.get("crest_url")
    bucket = os.getenv("S3_BUCKET_NAME")
    if not bucket:
        return house.get("crest_url")
    public_base = os.getenv("S3_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if public_base:
        return f"{public_base}/{key}"
    use_presigned = os.getenv("S3_HOUSE_USE_PRESIGNED", "true").strip().lower()
    if use_presigned in ("0", "false", "no"):
        return house.get("crest_url")
    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    try:
        client_kwargs = {}
        if region:
            client_kwargs["region_name"] = region
        s3_client = boto3.client("s3", **client_kwargs)
        return s3_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=3600,
        )
    except (BotoCoreError, ClientError, OSError, ValueError):
        logging.exception("House crest presign failed for bucket=%s key=%s", bucket, key)
        return house.get("crest_url")

def load_schema_defaults():
    if not os.path.exists(SCHEMA_PATH):
        return {}
    try:
        with open(SCHEMA_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data.get("default", {}) if isinstance(data, dict) else {}

def get_int(value, fallback=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return fallback

def load_terrain_rules():
    if not os.path.exists(TERRAIN_RULES_PATH):
        return []
    try:
        with open(TERRAIN_RULES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    rules = data.get("rules", [])
    return rules if isinstance(rules, list) else []

def load_richness_rules():
    if not os.path.exists(RICHNESS_RULES_PATH):
        return {}
    try:
        with open(RICHNESS_RULES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}

def load_food_mounts_rules():
    if not os.path.exists(FOOD_MOUNTS_RULES_PATH):
        return {}
    try:
        with open(FOOD_MOUNTS_RULES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}

def load_buildings():
    if not os.path.exists(BUILDINGS_PATH):
        return []
    try:
        with open(BUILDINGS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    buildings = data.get("buildings", [])
    return buildings if isinstance(buildings, list) else []

def load_population_rules():
    if not os.path.exists(POPULATION_RULES_PATH):
        return {}
    try:
        with open(POPULATION_RULES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}

def load_migration_rules():
    if not os.path.exists(MIGRATION_RULES_PATH):
        return {}
    try:
        with open(MIGRATION_RULES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}

def load_trade_rules():
    if not os.path.exists(TRADE_RULES_PATH):
        return {}
    try:
        with open(TRADE_RULES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}

def load_trade_prices():
    if not os.path.exists(TRADE_PRICES_PATH):
        return {}
    try:
        with open(TRADE_PRICES_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}

def build_player_trade_totals():
    if "player_trade_routes" not in mongo.db.list_collection_names():
        return {}
    totals = {}
    routes = mongo.db.player_trade_routes.find({}, {"_id": 0, "from": 1, "to": 1, "resource": 1, "amount": 1})
    for route in routes:
        if not isinstance(route, dict):
            continue
        from_id = route.get("from")
        to_id = route.get("to")
        resource = route.get("resource")
        if not from_id or not to_id or not resource:
            continue
        try:
            amount = float(route.get("amount", 0))
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0:
            continue
        totals.setdefault(from_id, {})
        totals.setdefault(to_id, {})
        totals[from_id][resource] = totals[from_id].get(resource, 0) - amount
        totals[to_id][resource] = totals[to_id].get(resource, 0) + amount
    return totals

def build_player_trade_routes():
    if "player_trade_routes" not in mongo.db.list_collection_names():
        return []
    return list(
        mongo.db.player_trade_routes.find(
            {},
            {"_id": 0, "from": 1, "to": 1, "resource": 1, "amount": 1},
        )
    )

def compute_route_net_for_resource(province_id, routes, resource_name):
    net = 0
    for route in routes or []:
        if not isinstance(route, dict):
            continue
        if route.get("resource") != resource_name:
            continue
        try:
            amount = float(route.get("amount", 0))
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0:
            continue
        if route.get("to") == province_id:
            net += amount
        if route.get("from") == province_id:
            net -= amount
    return net

def combine_trade_totals(auto_totals, player_totals):
    combined = {}
    for source in (auto_totals, player_totals):
        if not isinstance(source, dict):
            continue
        for pid, resources in source.items():
            if not isinstance(resources, dict):
                continue
            combined.setdefault(pid, {})
            merge_resource_totals(combined[pid], resources)
    return combined

def parse_tax_rate(value):
    if value is None:
        return 25
    if isinstance(value, (int, float)):
        return int(round(float(value)))
    text = str(value).strip()
    match = re.search(r"[-+]?\d*\.?\d+", text)
    if not match:
        return 25
    try:
        return int(round(float(match.group(0))))
    except ValueError:
        return 25

def get_pops_per_food():
    rules = load_population_rules()
    value = rules.get("pops_per_food", 100)
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = 100
    if value <= 0:
        return 100
    return value

def get_workforce_ratio():
    rules = load_population_rules()
    value = rules.get("workforce_ratio", 1)
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = 1
    if value <= 0:
        return 1
    return value

def format_meter_value(value):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "0"
    return f"{int(round(numeric)):,}"

def format_decimal_value(value, digits=2):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "0"
    return f"{numeric:,.{digits}f}"

def build_meter_segments(current, cap, delta=0):
    try:
        current_val = float(current)
    except (TypeError, ValueError):
        current_val = 0
    try:
        cap_val = float(cap)
    except (TypeError, ValueError):
        cap_val = 0
    try:
        delta_val = float(delta)
    except (TypeError, ValueError):
        delta_val = 0

    current_val = max(0, current_val)
    cap_val = max(0, cap_val)
    increase = max(0, delta_val)
    loss = max(0, -delta_val)

    over = max(0, current_val - cap_val)
    base_current = current_val - over

    scale = max(cap_val, base_current + over + increase + loss, 1)
    segments = []

    def add_segment(class_name, value):
        if value <= 0:
            return
        width = (value / scale) * 100
        segments.append({"class": class_name, "width": round(width, 2)})

    add_segment("loss", loss)
    add_segment("current", base_current)
    add_segment("increase", increase)
    add_segment("over", over)
    return segments

def build_center_meter(current, delta):
    try:
        current_val = float(current)
    except (TypeError, ValueError):
        current_val = 0
    try:
        delta_val = float(delta)
    except (TypeError, ValueError):
        delta_val = 0

    current_clamped = clamp(current_val, -100, 100)
    next_clamped = clamp(current_val + delta_val, -100, 100)
    delta_clamped = next_clamped - current_clamped
    current_offset = (current_clamped / 100) * 50
    delta_offset = (delta_clamped / 100) * 50

    current_start = 50
    current_end = 50 + current_offset
    if current_offset < 0:
        current_start, current_end = current_end, current_start

    delta_start = 50 + current_offset
    delta_end = delta_start + delta_offset
    if delta_offset < 0:
        delta_start, delta_end = delta_end, delta_start

    segments = []
    current_width = max(0, current_end - current_start)
    if current_width > 0:
        segments.append(
            {
                "class": "positive" if current_clamped >= 0 else "negative",
                "left": round(current_start, 2),
                "width": round(current_width, 2),
            }
        )
    delta_width = max(0, delta_end - delta_start)
    if delta_width > 0:
        segments.append(
            {
                "class": "gain" if delta_val >= 0 else "loss",
                "left": round(delta_start, 2),
                "width": round(delta_width, 2),
            }
        )
    return segments

def rule_matches(rule, temperature, vegetation, rockiness, is_sea=False):
    if "is_sea" in rule and bool(rule.get("is_sea")) != bool(is_sea):
        return False

    def unpack_range(range_value, min_key, max_key):
        if isinstance(range_value, (list, tuple)) and len(range_value) >= 2:
            return range_value[0], range_value[1]
        return rule.get(min_key), rule.get(max_key)

    min_temp, max_temp = unpack_range(rule.get("temperature"), "min_temperature", "max_temperature")
    min_veg, max_veg = unpack_range(rule.get("vegetation"), "min_vegetation", "max_vegetation")
    min_rock, max_rock = unpack_range(rule.get("rockiness"), "min_rockiness", "max_rockiness")

    if min_temp is not None and temperature < min_temp:
        return False
    if max_temp is not None and temperature > max_temp:
        return False
    if min_veg is not None and vegetation < min_veg:
        return False
    if max_veg is not None and vegetation > max_veg:
        return False
    if min_rock is not None and rockiness < min_rock:
        return False
    if max_rock is not None and rockiness > max_rock:
        return False
    return True

def describe_terrain(temperature, vegetation, rockiness, is_sea=False):
    rules = load_terrain_rules()
    for rule in rules:
        name = rule.get("name")
        if not name:
            continue
        if rule_matches(rule, temperature, vegetation, rockiness, is_sea):
            return name
    if is_sea:
        return "Sea"
    return "Unknown"

def calculate_stability(details, distance_to_capital=0, total_net_map=None):
    tax_rate = parse_tax_rate(details.get("tax_rate", 0))
    try:
        distance = float(distance_to_capital or 0)
    except (TypeError, ValueError):
        distance = 0
    total_net_map = total_net_map if isinstance(total_net_map, dict) else {}
    try:
        luxury_net = float(total_net_map.get("Luxuries", 0))
    except (TypeError, ValueError):
        luxury_net = 0
    population = details.get("population", 0)
    try:
        population = float(population)
    except (TypeError, ValueError):
        population = 0
    population_capacity = calculate_population_capacity(details)
    try:
        population_capacity = float(population_capacity)
    except (TypeError, ValueError):
        population_capacity = 0
    overage = max(0, population - population_capacity)

    stability = 100
    stability -= 2 * tax_rate
    stability -= 20 * distance
    stability += 2 * luxury_net
    stability -= 0.1 * overage

    return int(round(clamp(stability, -100, 100)))

def calculate_population_growth(details):
    if details.get("is_sea"):
        return 0
    population = details.get("population", 0)
    try:
        population = float(population)
    except (TypeError, ValueError):
        population = 0
    population_capacity = calculate_population_capacity(details)
    try:
        population_capacity = float(population_capacity)
    except (TypeError, ValueError):
        population_capacity = 0
    prosperity = details.get("prosperity", 0)
    try:
        prosperity = float(prosperity)
    except (TypeError, ValueError):
        prosperity = 0
    if population_capacity <= 0:
        return 0
    base_growth = population_capacity * 0.0004
    s_curve_growth = population * 0.005 * (1 - population / population_capacity) * (1 + (prosperity / 100))
    return base_growth + s_curve_growth

def calculate_population_change(details):
    if details.get("is_sea"):
        return 0
    if "population_change" in details:
        try:
            return float(details.get("population_change") or 0)
        except (TypeError, ValueError):
            return 0
    return calculate_population_growth(details)

def calculate_population_capacity(details):
    effects = calculate_building_effects(details)
    return effects.get("benefits", {}).get("population_capacity", 0)

def calculate_tax_base(details, trade_totals=None):
    population = details.get("population", 0)
    try:
        population = float(population)
    except (TypeError, ValueError):
        population = 0
    workforce_required = calculate_workforce_required(details)
    workforce_employed = max(0, min(population, workforce_required))
    prosperity = details.get("prosperity", 0)
    try:
        prosperity = float(prosperity)
    except (TypeError, ValueError):
        prosperity = 0
    prosperity = clamp(prosperity, -100, 100)
    prosperity_multiplier = 1 + (prosperity / 100) * 0.5

    trade_totals = trade_totals if isinstance(trade_totals, dict) else {}
    export_total = 0
    import_total = 0
    for value in trade_totals.values():
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if numeric < 0:
            export_total += abs(numeric)
        elif numeric > 0:
            import_total += numeric
    trade_impact = export_total - import_total
    weighted_population = (population - workforce_employed) + (workforce_employed * 2)

    return int(round((weighted_population * prosperity_multiplier) + trade_impact))

def calculate_migration_attraction(details):
    if details.get("is_sea"):
        return 0
    prosperity = details.get("prosperity", 0)
    try:
        prosperity = float(prosperity)
    except (TypeError, ValueError):
        prosperity = 0
    population = details.get("population", 0)
    try:
        population = float(population)
    except (TypeError, ValueError):
        population = 0
    population_capacity = calculate_population_capacity(details)
    try:
        population_capacity = float(population_capacity)
    except (TypeError, ValueError):
        population_capacity = 0
    migration_attraction = prosperity * 100
    if prosperity > 0:
        migration_attraction += (population_capacity - population) * (prosperity / 100)
    return int(round(migration_attraction))

def calculate_workforce_required(details):
    buildings = load_buildings()
    by_name, _ = build_building_index(buildings)
    total = 0
    for entry in normalize_building_states(details):
        if entry.get("status") == "construction":
            continue
        building = by_name.get(entry.get("name"))
        if not building:
            continue
        workforce = building.get("workforce_required", 0)
        try:
            total += float(workforce)
        except (TypeError, ValueError):
            continue
    return total

def calculate_workforce_available(details):
    population = details.get("population", 0)
    try:
        population = float(population)
    except (TypeError, ValueError):
        population = 0
    return population * get_workforce_ratio()

def calculate_prosperity_gain_per_tick(details, stability=None, resource_flows=None, stockpiles=None):
    if resource_flows is None:
        building_effects = calculate_building_effects(details)
        resource_flows = calculate_resource_flows(details, building_effects)
    production = resource_flows.get("production", {})
    consumption = resource_flows.get("consumption", {})
    prod_total = sum(float(value) for value in production.values() if isinstance(value, (int, float)))
    cons_total = sum(float(value) for value in consumption.values() if isinstance(value, (int, float)))

    if stability is None:
        stability = calculate_stability(details, 0, resource_flows.get("total_net_production", {}))

    if stability < 0:
        gain = -0.1 * abs(stability)
    else:
        base_gain = prod_total * 0.001 + cons_total * 0.0005
        gain = base_gain * (stability / 100)

    penalty = 0
    stockpiles = stockpiles if isinstance(stockpiles, dict) else details.get("stockpiles", {})
    if isinstance(stockpiles, dict):
        for value in stockpiles.values():
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            if numeric < 0:
                penalty += 0.1 * abs(numeric)
    return gain - penalty

def calculate_temperature(details):
    return details.get("temperature", details.get("base_temperature", 50))

def temperature_multiplier(rules, temperature, resource_key):
    points = rules.get("temperature_points", {})
    low_temp, high_temp, t = resolve_temp_brackets(points, temperature)
    if low_temp is None:
        return 1
    low_key = str(int(low_temp) if float(low_temp).is_integer() else low_temp)
    high_key = str(int(high_temp) if float(high_temp).is_integer() else high_temp)
    low_val = points.get(low_key, {}).get(resource_key, 1)
    high_val = points.get(high_key, {}).get(resource_key, 1)
    return low_val + (high_val - low_val) * t

def calculate_food_mounts_richness(details):
    rules = load_food_mounts_rules()
    temperature = details.get("temperature", details.get("base_temperature", 50))
    base_food = details.get("base_food_richness", details.get("richness", {}).get("Food", 0))
    base_mounts = details.get("base_mounts_richness", details.get("richness", {}).get("Mounts", 0))
    food_mult = temperature_multiplier(rules, temperature, "Food")
    mounts_mult = temperature_multiplier(rules, temperature, "Mounts")
    return {
        "food": clamp(round(base_food * food_mult, 2), 0, 100),
        "mounts": clamp(round(base_mounts * mounts_mult, 2), 0, 100),
    }

def aggregate_building_benefits(building_names):
    buildings = load_buildings()
    by_name = {b.get("name"): b for b in buildings if isinstance(b, dict) and b.get("name")}
    totals = {}
    for name in building_names or []:
        building = by_name.get(name)
        if not building:
            continue
        benefits = building.get("benefits", {})
        if not isinstance(benefits, dict):
            continue
        for key, value in benefits.items():
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            totals[key] = totals.get(key, 0) + numeric
    return totals

def normalize_building_states(details):
    states = details.get("buildings_state")
    if isinstance(states, list) and states:
        normalized = []
        for item in states:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            status = item.get("status", "finished")
            if not name:
                continue
            if status not in ("construction", "upgrading", "finished"):
                status = "finished"
            normalized.append({"name": name, "status": status})
        return normalized
    legacy = details.get("buildings") if isinstance(details.get("buildings"), list) else []
    return [{"name": name, "status": "finished"} for name in legacy if isinstance(name, str) and name]

def build_building_index(buildings):
    by_name = {}
    by_class_tier = {}
    for building in buildings:
        if not isinstance(building, dict):
            continue
        name = building.get("name")
        if name:
            by_name[name] = building
        b_class = building.get("class")
        tier = building.get("tier")
        if b_class and isinstance(tier, (int, float)):
            by_class_tier[(b_class, int(tier))] = building
    return by_name, by_class_tier

def merge_resource_totals(totals, delta):
    if not isinstance(delta, dict):
        return totals
    for key, value in delta.items():
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        totals[key] = totals.get(key, 0) + numeric
    return totals

def calculate_building_effects(details):
    buildings = load_buildings()
    by_name, by_class_tier = build_building_index(buildings)
    states = normalize_building_states(details)
    benefits = {}
    upkeep = {}
    build_cost = {}

    for entry in states:
        building = by_name.get(entry["name"])
        if not building:
            continue
        status = entry["status"]
        current_upkeep = building.get("upkeep", {})
        current_benefits = building.get("benefits", {})
        current_cost = building.get("building_cost_per_tick", {})
        next_cost = None

        if status == "upgrading":
            b_class = building.get("class")
            tier = building.get("tier")
            if b_class and isinstance(tier, (int, float)):
                next_building = by_class_tier.get((b_class, int(tier) + 1))
                if next_building:
                    next_cost = next_building.get("building_cost_per_tick", {})
            next_cost = next_cost if next_cost is not None else current_cost

        if status == "construction":
            merge_resource_totals(build_cost, current_cost)
        elif status == "upgrading":
            merge_resource_totals(upkeep, current_upkeep)
            merge_resource_totals(benefits, current_benefits)
            merge_resource_totals(build_cost, next_cost)
        else:
            merge_resource_totals(upkeep, current_upkeep)
            merge_resource_totals(benefits, current_benefits)

    return {"benefits": benefits, "upkeep": upkeep, "build_cost": build_cost, "states": states}

def normalize_resource_key(key):
    if not key:
        return None
    return key.replace("_", " ").title()

def calculate_resource_flows(details, building_effects, marching_upkeep=None):
    richness_map = details.get("richness") if isinstance(details.get("richness"), dict) else {}
    base_food = details.get("base_food_richness", richness_map.get("Food", 0))
    base_mounts = details.get("base_mounts_richness", richness_map.get("Mounts", 0))
    calculated = calculate_food_mounts_richness(details)
    richness_map = {
        **richness_map,
        "Food": calculated.get("food", base_food),
        "Mounts": calculated.get("mounts", base_mounts),
    }

    production = {}
    for key, value in building_effects.get("benefits", {}).items():
        if not key.endswith("_production"):
            continue
        resource_key = normalize_resource_key(key.replace("_production", ""))
        if not resource_key:
            continue
        try:
            amount = float(value)
        except (TypeError, ValueError):
            continue
        richness = float(richness_map.get(resource_key, 0) or 0)
        production[resource_key] = production.get(resource_key, 0) + amount * (richness / 100)

    production = {key: int(round(value)) for key, value in production.items()}

    consumption = {}
    for source in (building_effects.get("upkeep", {}), building_effects.get("build_cost", {})):
        for key, value in source.items():
            resource_key = normalize_resource_key(key)
            if not resource_key:
                continue
            try:
                amount = float(value)
            except (TypeError, ValueError):
                continue
            consumption[resource_key] = consumption.get(resource_key, 0) + amount

    all_unit_defs = load_all_units()
    units_stationed = details.get("units") if isinstance(details.get("units"), dict) else {}
    for unit_id, unit_count in units_stationed.items():
        unit_def = all_unit_defs.get(unit_id)
        if not unit_def or not unit_count:
            continue
        try:
            unit_count = float(unit_count)
        except (TypeError, ValueError):
            continue
        for res_key, res_val in unit_def.get("upkeep", {}).items():
            rkey = normalize_resource_key(res_key)
            if not rkey:
                continue
            try:
                consumption[rkey] = consumption.get(rkey, 0) + float(res_val) * unit_count
            except (TypeError, ValueError):
                pass

    # Foreign units stationed here also consume from this province's stockpiles
    foreign_units_list = details.get("foreign_units") if isinstance(details.get("foreign_units"), list) else []
    for fu in foreign_units_list:
        fu_unit_id = fu.get("unit_id")
        fu_count = fu.get("count", 0)
        fu_def = all_unit_defs.get(fu_unit_id) if fu_unit_id else None
        if not fu_def or not fu_count:
            continue
        try:
            fu_count = float(fu_count)
        except (TypeError, ValueError):
            continue
        for res_key, res_val in fu_def.get("upkeep", {}).items():
            rkey = normalize_resource_key(res_key)
            if not rkey:
                continue
            try:
                consumption[rkey] = consumption.get(rkey, 0) + float(res_val) * fu_count
            except (TypeError, ValueError):
                pass

    # Marching units currently passing through this province also consume upkeep here
    if marching_upkeep:
        for res_key, res_val in marching_upkeep.items():
            rkey = normalize_resource_key(res_key)
            if not rkey:
                continue
            try:
                consumption[rkey] = consumption.get(rkey, 0) + float(res_val)
            except (TypeError, ValueError):
                pass

    consumption = {key: int(round(value)) for key, value in consumption.items()}

    population = details.get("population", 0)
    try:
        population = float(population)
    except (TypeError, ValueError):
        population = 0
    pops_per_food = get_pops_per_food()
    if population > 0 and pops_per_food > 0:
        consumption["Food"] = consumption.get("Food", 0) + (population / pops_per_food)

    consumption["Food"] = int(round(consumption.get("Food", 0)))

    local_net = {}
    all_resources = set(production.keys()) | set(consumption.keys())
    for resource in all_resources:
        local_net[resource] = production.get(resource, 0) - consumption.get(resource, 0)

    return {
        "production": production,
        "consumption": consumption,
        "local_net_production": local_net,
        "trade": {},
        "total_net_production": local_net.copy(),
    }

def net_change_class(net_value, stockpile_value):
    try:
        net_val = float(net_value)
    except (TypeError, ValueError):
        return ""
    try:
        stock_val = float(stockpile_value)
    except (TypeError, ValueError):
        stock_val = 0
    if net_val > 0:
        return "positive"
    if net_val < 0:
        if stock_val + net_val < 0:
            return "negative-critical"
        return "negative"
    return ""

def clamp(value, min_val, max_val):
    return max(min_val, min(max_val, value))

def province_average_y(province, vertices, edges):
    vertex_ids = []
    for edge_id in province.get("edgeIds", []):
        edge = edges.get(edge_id)
        if not edge:
            continue
        vertex_ids.extend(edge.get("vertexIds", []))
    coords = [vertices.get(vid) for vid in set(vertex_ids) if vid in vertices]
    coords = [pt for pt in coords if isinstance(pt, dict) and "y" in pt]
    if not coords:
        return None
    return sum(pt.get("y", 0) for pt in coords) / len(coords)

def resolve_temp_brackets(temp_points, temperature):
    keys = sorted([float(k) for k in temp_points.keys()])
    if not keys:
        return None, None, 0
    if temperature <= keys[0]:
        return keys[0], keys[0], 0
    if temperature >= keys[-1]:
        return keys[-1], keys[-1], 0
    for idx in range(len(keys) - 1):
        if keys[idx] <= temperature <= keys[idx + 1]:
            low = keys[idx]
            high = keys[idx + 1]
            t = 0 if high == low else (temperature - low) / (high - low)
            return low, high, t
    return keys[-1], keys[-1], 0

def calculate_richness_mean(temperature, vegetation, rockiness, resource, rules):
    baseline = rules.get("base", {}).get(resource, 0)

    vegetation_mult = vegetation / 100
    rockiness_mult = rockiness / 100

    veg_effect = rules.get("vegetation", {}).get(resource, 0) * vegetation_mult
    rock_effect = rules.get("rockiness", {}).get(resource, 0) * rockiness_mult

    base_temp_mult = rules.get("standard_temperature_multipliers", {}).get(resource, 1)
    temp_mult = base_temp_mult
    if temperature < 50:
        cold_temp_mult = rules.get("cold_temperature_multipliers", {}).get(resource, 1)
        temp_mult = base_temp_mult + (cold_temp_mult - base_temp_mult) * abs(temperature - 50) / (50)
    else:
        hot_temp_mult = rules.get("hot_temperature_multipliers", {}).get(resource, 1)
        temp_mult = base_temp_mult + (hot_temp_mult - base_temp_mult) * abs(temperature - 50) / (50)
    
    return (baseline + veg_effect + rock_effect) * temp_mult
        

def generate_richness_for_province(details, rules, rng):
    if details.get("is_sea"):
        value = rng.gauss(50, 20)
        food_val = int(clamp(round(value, 0), 0, 100))
        food_val = max(10, food_val)
        return {"Food": food_val}

    temperature = details.get("base_temperature", 50)
    vegetation = details.get("vegetation", 50)
    rockiness = details.get("rockiness", 50)
    resources = rules.get("resources", [])
    stddev = rules.get("stddev", 5)
    richness = {}
    for resource in resources:
        if resource in ("Tools", "Metal"):
            continue
        mean = calculate_richness_mean(temperature, vegetation, rockiness, resource, rules)
        value = rng.gauss(mean, stddev)
        resource_val = int(clamp(round(value, 0), 0, 100))
        if resource == "Food":
            resource_val = max(10, resource_val)
        elif resource == "Mounts":
            resource_val = max(5, resource_val)
        richness[resource] = resource_val
    return richness

def build_province_adjacency(map_doc):
    provinces = [p for p in map_doc.get("provinces", []) if isinstance(p, dict)]
    edge_to_provinces = {}
    for province in provinces:
        pid = province.get("id")
        for edge_id in province.get("edgeIds", []):
            edge_to_provinces.setdefault(edge_id, []).append(pid)
    adjacency = {p.get("id"): set() for p in provinces if p.get("id")}
    for province_ids in edge_to_provinces.values():
        if len(province_ids) < 2:
            continue
        for pid in province_ids:
            adjacency.setdefault(pid, set()).update([other for other in province_ids if other != pid])
    return adjacency

def build_weighted_distances(adjacency, sea_map):
    distances = {}
    def is_sea(pid):
        return bool(sea_map.get(pid)) if isinstance(sea_map, dict) else False

    for start_id in adjacency.keys():
        dist_map = {start_id: 0}
        heap = [(0, start_id)]
        while heap:
            dist, current = heapq.heappop(heap)
            if dist != dist_map.get(current):
                continue
            for neighbor in adjacency.get(current, []):
                weight = 2 if not is_sea(current) and not is_sea(neighbor) else 1
                next_dist = dist + weight
                if next_dist < dist_map.get(neighbor, float("inf")):
                    dist_map[neighbor] = next_dist
                    heapq.heappush(heap, (next_dist, neighbor))
        distances[start_id] = dist_map
    return distances

def build_shortest_path(adjacency, start_id, goal_id, sea_map):
    if start_id == goal_id:
        return [start_id]
    def is_sea(pid):
        return bool(sea_map.get(pid)) if isinstance(sea_map, dict) else False
    distances = {start_id: 0}
    prev = {}
    heap = [(0, start_id)]
    while heap:
        dist, current = heapq.heappop(heap)
        if current == goal_id:
            break
        if dist != distances.get(current):
            continue
        for neighbor in adjacency.get(current, []):
            weight = 2 if not is_sea(current) and not is_sea(neighbor) else 1
            next_dist = dist + weight
            if next_dist < distances.get(neighbor, float("inf")):
                distances[neighbor] = next_dist
                prev[neighbor] = current
                heapq.heappush(heap, (next_dist, neighbor))
    if goal_id not in prev and goal_id != start_id:
        return []
    path = [goal_id]
    current = goal_id
    while current != start_id:
        current = prev.get(current)
        if current is None:
            return []
        path.append(current)
    path.reverse()
    return path

def build_land_only_path(adjacency, start_id, goal_id, sea_map):
    """Shortest path restricted to land provinces only (sea tiles are impassable).
    Land-to-land edge cost is always 2. Returns [] if no path exists."""
    def is_sea(pid):
        return bool(sea_map.get(pid)) if isinstance(sea_map, dict) else False
    if is_sea(start_id) or is_sea(goal_id):
        return []
    if start_id == goal_id:
        return [start_id]
    distances = {start_id: 0}
    prev = {}
    heap = [(0, start_id)]
    while heap:
        dist, current = heapq.heappop(heap)
        if current == goal_id:
            break
        if dist != distances.get(current):
            continue
        for neighbor in adjacency.get(current, []):
            if is_sea(neighbor):
                continue
            next_dist = dist + 2  # land-to-land always costs 2
            if next_dist < distances.get(neighbor, float("inf")):
                distances[neighbor] = next_dist
                prev[neighbor] = current
                heapq.heappush(heap, (next_dist, neighbor))
    if goal_id not in prev and goal_id != start_id:
        return []
    path = [goal_id]
    current = goal_id
    while current != start_id:
        current = prev.get(current)
        if current is None:
            return []
        path.append(current)
    path.reverse()
    return path


def get_house_relation(house_a, house_b):
    """Return the canonical relation string between two houses, or 'neutral' if none exists.
    Relations are stored with a direction (house -> target_house) but we look both ways.
    The 'war' state is stored on the document of whoever declared it; we check both directions
    and return 'war' if either side has it, then 'ally', then 'vassal', then whatever is found,
    then 'neutral'.
    Also respects overlord/vassal links stored on the house document itself (overlord_id).
    """
    if not house_a or not house_b or house_a == house_b:
        return "self"
    # Check overlord relationship encoded directly on house docs
    house_a_doc = mongo.db.houses.find_one({"name": house_a}, {"_id": 0, "overlord_id": 1, "id": 1}) or {}
    house_b_doc = mongo.db.houses.find_one({"name": house_b}, {"_id": 0, "overlord_id": 1, "id": 1}) or {}
    if house_a_doc.get("overlord_id") and house_a_doc["overlord_id"] == house_b_doc.get("id"):
        return "vassal"  # a is vassal of b
    if house_b_doc.get("overlord_id") and house_b_doc["overlord_id"] == house_a_doc.get("id"):
        return "vassal"  # b is vassal of a
    # Check house_relations collection
    docs = list(mongo.db.house_relations.find({
        "$or": [
            {"house": house_a, "target_house": house_b},
            {"house": house_b, "target_house": house_a},
        ]
    }, {"_id": 0, "relation": 1}))
    relations_found = {d.get("relation") for d in docs if d.get("relation")}
    if "war" in relations_found:
        return "war"
    if "ally" in relations_found:
        return "ally"
    if relations_found:
        return relations_found.pop()
    return "neutral"


def check_movement_permission(moving_house_name, target_house_name):
    """Check if moving_house can move units into/through a province owned by target_house.
    Returns (allowed: bool, reason: str).
    Uncontrolled/unassigned provinces are always passable.
    Permitted relations: own territory, vassal, ally, war.
    """
    if not target_house_name or target_house_name in ("", "Unassigned"):
        return True, ""
    if moving_house_name == target_house_name:
        return True, ""
    relation = get_house_relation(moving_house_name, target_house_name)
    if relation in ("self", "vassal", "ally", "war"):
        return True, ""
    return False, f"Relations with {target_house_name} ({relation}) do not permit troop movement."


def compute_reachable_provinces(start_id, house_name, adjacency, sea_map, province_house_map):
    """BFS from start_id over the adjacency graph.
    A province is reachable if a land path exists through it where every tile is either:
      - unowned/unassigned
      - owned by house_name
      - owned by an ally, vassal, or a house at war with house_name
    Sea tiles are never passable for land units.
    Returns a set of province ids (excluding start_id).
    """
    # Pre-cache relations for every distinct house encountered so we don't hit Mongo per-node
    relation_cache = {}

    def passable(pid):
        if sea_map.get(pid):
            return False
        target_house = province_house_map.get(pid, "")
        if not target_house or target_house == "Unassigned" or target_house == house_name:
            return True
        if target_house not in relation_cache:
            relation_cache[target_house] = get_house_relation(house_name, target_house)
        return relation_cache[target_house] in ("self", "vassal", "ally", "war")

    visited = {start_id}
    queue = [start_id]
    while queue:
        current = queue.pop(0)
        for neighbor in adjacency.get(current, []):
            if neighbor in visited:
                continue
            if passable(neighbor):
                visited.add(neighbor)
                queue.append(neighbor)
    visited.discard(start_id)
    return visited


def calculate_migration_routes(map_doc, provinces):
    rules = load_migration_rules()
    k_mig = float(rules.get("k_mig", 0.0000005))
    dist_exp = float(rules.get("dist_exp", 2))
    dist_floor = float(rules.get("dist_floor", 1))
    max_share = float(rules.get("max_share", 0.001))

    sea_map = {p.get("id"): p.get("is_sea", False) for p in provinces if p.get("id")}
    adjacency = build_province_adjacency(map_doc)
    distance_map = build_weighted_distances(adjacency, sea_map)

    attraction = {}
    population = {}
    for details in provinces:
        pid = details.get("id")
        if not pid:
            continue
        attraction[pid] = calculate_migration_attraction(details)
        try:
            pop_val = float(details.get("population", 0))
        except (TypeError, ValueError):
            pop_val = 0
        if sea_map.get(pid):
            pop_val = 0
            attraction[pid] = 0
        population[pid] = pop_val

    routes = []
    totals = {}
    available = {pid: max(0, float(pop)) for pid, pop in population.items()}
    debug = {
        "k_mig": k_mig,
        "dist_exp": dist_exp,
        "dist_floor": dist_floor,
        "max_share": max_share,
        "max_abs_base_flow": 0,
        "max_abs_flow": 0,
        "max_abs_delta_attraction": 0,
        "max_avg_pop": 0,
        "max_distance": 0,
    }
    ids = [pid for pid in population.keys() if not sea_map.get(pid)]
    for idx, pid in enumerate(ids):
        for other in ids[idx + 1:]:
            dist = distance_map.get(pid, {}).get(other)
            if dist is None:
                continue
            avg_pop = (population[pid] + population[other]) / 2
            debug["max_avg_pop"] = max(debug["max_avg_pop"], avg_pop)
            debug["max_distance"] = max(debug["max_distance"], dist)
            delta_attraction = attraction.get(other, 0) - attraction.get(pid, 0)
            debug["max_abs_delta_attraction"] = max(debug["max_abs_delta_attraction"], abs(delta_attraction))
            base_flow = k_mig * (attraction.get(other, 0) - attraction.get(pid, 0)) * avg_pop
            base_flow /= (dist ** dist_exp + dist_floor)
            debug["max_abs_base_flow"] = max(debug["max_abs_base_flow"], abs(base_flow))
            max_flow = max_share * avg_pop
            flow = clamp(base_flow, -max_flow, max_flow)
            debug["max_abs_flow"] = max(debug["max_abs_flow"], abs(flow))
            flow = int(round(flow))
            if flow == 0:
                continue
            if flow > 0:
                from_id, to_id, amount = pid, other, flow
            else:
                from_id, to_id, amount = other, pid, abs(flow)
            if available.get(from_id, 0) <= 0:
                continue
            amount = min(amount, int(available.get(from_id, 0)))
            if amount <= 0:
                continue
            routes.append({"from": from_id, "to": to_id, "amount": amount})
            totals[from_id] = totals.get(from_id, 0) - amount
            totals[to_id] = totals.get(to_id, 0) + amount
            available[from_id] = max(0, available.get(from_id, 0) - amount)
    return routes, totals, debug
def find_province_distance(map_doc, start_id, goal_id, sea_map=None):
    if not start_id or not goal_id or start_id == goal_id:
        return 0 if start_id == goal_id and start_id else None
    adjacency = build_province_adjacency(map_doc)
    if start_id not in adjacency or goal_id not in adjacency:
        return None

    def is_sea(pid):
        if isinstance(sea_map, dict):
            return bool(sea_map.get(pid))
        return False

    distances = {start_id: 0}
    heap = [(0, start_id)]
    while heap:
        dist, current = heapq.heappop(heap)
        if current == goal_id:
            return dist
        if dist != distances.get(current):
            continue
        for neighbor in adjacency.get(current, []):
            weight = 2 if not is_sea(current) and not is_sea(neighbor) else 1
            next_dist = dist + weight
            if next_dist < distances.get(neighbor, float("inf")):
                distances[neighbor] = next_dist
                heapq.heappush(heap, (next_dist, neighbor))
    return None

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

def default_province_details(province_id, province_name):
    defaults = load_schema_defaults()
    defaults = defaults if isinstance(defaults, dict) else {}
    defaults["id"] = province_id
    defaults["name"] = province_name
    return defaults

@map_routes.route("/province/<province_id>")
def province_detail(province_id):
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    provinces = {p.get("id"): p for p in map_doc.get("provinces", []) if isinstance(p, dict)}
    province_names = {pid: data.get("name") for pid, data in provinces.items()}
    province = provinces.get(province_id) or {"id": province_id, "name": province_id}
    details = mongo.db.province_details.find_one({"id": province_id}) or {}
    house = mongo.db.houses.find_one({"name": details.get("house", "")}, {"_id": 0}) if details.get("house") else None
    is_owner = bool(g.user and house and house.get("owner_id") == g.user.get("id"))
    capital_id = house.get("capital_province_id") if house else None
    capital = provinces.get(capital_id) if capital_id else None
    sea_map = {doc.get("id"): doc.get("is_sea", False) for doc in mongo.db.province_details.find({}, {"_id": 0, "id": 1, "is_sea": 1}) if doc.get("id")}
    distance_to_capital = find_province_distance(map_doc, province_id, capital_id, sea_map) if capital_id else None
    defaults = default_province_details(province_id, province.get("name", province_id))

    def get_number(value, fallback=0):
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback

    def get_int_value(value, fallback=0):
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            return fallback

    def round_dict_values(source):
        rounded = {}
        if not isinstance(source, dict):
            return rounded
        for key, value in source.items():
            try:
                rounded[key] = int(round(float(value)))
            except (TypeError, ValueError):
                continue
        return rounded

    building_effects = calculate_building_effects(details)

    # Marching units passing through this province consume upkeep here
    _march_unit_defs = load_all_units()
    _marching_upkeep_here = {}
    for _mv in mongo.db.unit_movements.find(
        {"status": "moving", "current_province_id": province_id},
        {"_id": 0, "unit_id": 1, "count": 1},
    ):
        _mv_uid = _mv.get("unit_id")
        _mv_count = _mv.get("count", 0)
        _mv_def = _march_unit_defs.get(_mv_uid) if _mv_uid else None
        if not _mv_def or not _mv_count:
            continue
        try:
            _mv_count = float(_mv_count)
        except (TypeError, ValueError):
            continue
        for _rk, _rv in _mv_def.get("upkeep", {}).items():
            _rkey = normalize_resource_key(_rk)
            if _rkey:
                try:
                    _marching_upkeep_here[_rkey] = _marching_upkeep_here.get(_rkey, 0) + float(_rv) * _mv_count
                except (TypeError, ValueError):
                    pass

    resource_flows = calculate_resource_flows(details, building_effects, marching_upkeep=_marching_upkeep_here or None)

    resource_names = details.get("resources") if isinstance(details.get("resources"), list) else defaults["resources"]
    richness_map = details.get("richness") if isinstance(details.get("richness"), dict) else {}
    production_map = resource_flows.get("production", {})
    consumption_map = resource_flows.get("consumption", {})
    local_net_map = resource_flows.get("local_net_production", {})
    trade_map = resource_flows.get("trade", {})
    total_net_map = resource_flows.get("total_net_production", {})
    trade_doc = mongo.db.trade_routes.find_one({"name": "current"}) or {}
    trade_totals = trade_doc.get("totals", {})
    player_trade_totals = build_player_trade_totals()
    combined_trade_totals = combine_trade_totals(trade_totals, player_trade_totals)
    player_trade_routes_all = build_player_trade_routes()
    if isinstance(combined_trade_totals, dict) and province_id in combined_trade_totals:
        province_trade = combined_trade_totals.get(province_id, {})
        if isinstance(province_trade, dict):
            trade_map = trade_map.copy()
            total_net_map = total_net_map.copy()
            merge_resource_totals(trade_map, province_trade)
            merge_resource_totals(total_net_map, province_trade)

    auto_routes = trade_doc.get("routes", []) if isinstance(trade_doc, dict) else []
    mounts_route_net = compute_route_net_for_resource(province_id, auto_routes, "Mounts")
    mounts_route_net += compute_route_net_for_resource(province_id, player_trade_routes_all, "Mounts")
    mounts_trade_total = 0
    if isinstance(combined_trade_totals, dict):
        try:
            mounts_trade_total = float(combined_trade_totals.get(province_id, {}).get("Mounts", 0))
        except (TypeError, ValueError):
            mounts_trade_total = 0
    mounts_trade_upkeep = max(0, mounts_route_net - mounts_trade_total)
    if mounts_trade_upkeep > 0:
        consumption_map = consumption_map.copy()
        local_net_map = local_net_map.copy()
        consumption_map["Mounts"] = consumption_map.get("Mounts", 0) + mounts_trade_upkeep
        local_net_map["Mounts"] = production_map.get("Mounts", 0) - consumption_map.get("Mounts", 0)
    trade_map = trade_map.copy()
    trade_map["Mounts"] = mounts_route_net
    total_net_map = total_net_map.copy()
    total_net_map["Mounts"] = local_net_map.get("Mounts", 0) + trade_map.get("Mounts", 0)
    stockpiles_map = details.get("stockpiles") if isinstance(details.get("stockpiles"), dict) else {}
    resources = []
    for name in resource_names:
        stock_val = stockpiles_map.get(name)
        net_val = total_net_map.get(name)
        if name in richness_map:
            richness_display = get_int_value(richness_map.get(name))
        else:
            richness_display = "-"
        resources.append(
            {
                "name": name,
                "richness": richness_display,
                "production": get_int_value(production_map.get(name)),
                "consumption": get_int_value(consumption_map.get(name)),
                "local_net_production": get_int_value(local_net_map.get(name)),
                "trade": get_int_value(trade_map.get(name)),
                "total_net_production": get_int_value(total_net_map.get(name)),
                "stockpiles": get_int_value(stockpiles_map.get(name)),
                "net_class": net_change_class(net_val, stock_val),
            }
        )

    trade_routes = []
    routes = trade_doc.get("routes", [])
    if isinstance(routes, list):
        for route in routes:
            if not isinstance(route, dict):
                continue
            if route.get("from") == province_id or route.get("to") == province_id:
                try:
                    route_amount = int(round(float(route.get("amount", 0))))
                except (TypeError, ValueError):
                    route_amount = 0
                trade_routes.append(
                    {
                        "resource": route.get("resource"),
                        "from": route.get("from"),
                        "to": route.get("to"),
                        "amount": route_amount,
                        "from_name": province_names.get(route.get("from"), route.get("from")),
                        "to_name": province_names.get(route.get("to"), route.get("to")),
                        "direction": "exports" if route.get("from") == province_id else "imports",
                        "source": "automatic",
                    }
                )

    player_routes = list(
        mongo.db.player_trade_routes.find(
            {"$or": [{"from": province_id}, {"to": province_id}]},
            {"_id": 1, "from": 1, "to": 1, "resource": 1, "amount": 1, "owner_id": 1},
        )
    ) if "player_trade_routes" in mongo.db.list_collection_names() else []
    for route in player_routes:
        if not isinstance(route, dict):
            continue
        route_id = route.get("_id")
        if route_id:
            route_id = str(route_id)
        try:
            route_amount = int(round(float(route.get("amount", 0))))
        except (TypeError, ValueError):
            route_amount = 0
        trade_routes.append(
            {
                "resource": route.get("resource"),
                "from": route.get("from"),
                "to": route.get("to"),
                "amount": route_amount,
                "from_name": province_names.get(route.get("from"), route.get("from")),
                "to_name": province_names.get(route.get("to"), route.get("to")),
                "direction": "exports" if route.get("from") == province_id else "imports",
                "source": "player",
                "route_id": route_id,
                "owner_id": route.get("owner_id"),
            }
        )

    migration_doc = mongo.db.migration_routes.find_one({"name": "current"}) or {}
    migration_routes = []
    migration_list = migration_doc.get("routes", [])
    if isinstance(migration_list, list):
        for route in migration_list:
            if not isinstance(route, dict):
                continue
            if route.get("from") == province_id or route.get("to") == province_id:
                try:
                    mig_amount = int(round(float(route.get("amount", 0))))
                except (TypeError, ValueError):
                    mig_amount = 0
                migration_routes.append(
                    {
                        "from": route.get("from"),
                        "to": route.get("to"),
                        "amount": mig_amount,
                        "from_name": province_names.get(route.get("from"), route.get("from")),
                        "to_name": province_names.get(route.get("to"), route.get("to")),
                        "direction": "outgoing" if route.get("from") == province_id else "incoming",
                    }
                )

    stability_value = calculate_stability(details, distance_to_capital, total_net_map)
    population = details.get("population", defaults["population"])
    population_capacity = calculate_population_capacity(details)
    population_change = calculate_population_change(details)
    population_bar = {
        "segments": build_meter_segments(population, population_capacity, population_change),
        "label": f"{format_meter_value(population)} + {format_meter_value(population_change)} / {format_meter_value(population_capacity)}",
    }
    workforce_required = calculate_workforce_required(details)
    workforce_available = calculate_workforce_available(details)
    workforce_bar = {
        "segments": build_meter_segments(workforce_required, workforce_available, 0),
        "label": f"{format_meter_value(workforce_required)} / {format_meter_value(workforce_available)}",
    }
    prosperity_value = float(details.get("prosperity", defaults["prosperity"]))
    prosperity_delta = float(calculate_prosperity_gain_per_tick(details, stability_value, resource_flows, stockpiles_map))
    trade_bonus = 0
    trade_prosperity = trade_doc.get("prosperity_totals", {}) if isinstance(trade_doc, dict) else {}
    if isinstance(trade_prosperity, dict):
        try:
            trade_bonus = float(trade_prosperity.get(province_id, 0))
        except (TypeError, ValueError):
            trade_bonus = 0
    prosperity_delta += trade_bonus
    province_trade_totals = combined_trade_totals.get(province_id, {}) if isinstance(combined_trade_totals, dict) else {}
    tax_base_value = calculate_tax_base(details, province_trade_totals)
    tax_base_remaining = details.get("tax_base_remaining", tax_base_value)
    tax_rate_value = parse_tax_rate(details.get("tax_rate", defaults["tax_rate"]))
    house_income = int(round(tax_base_value * (tax_rate_value / 100)))
    prosperity_bar = {
        "segments": build_center_meter(prosperity_value, prosperity_delta),
        "label": f"{format_decimal_value(prosperity_value, 3)} ({prosperity_delta:+.3f})",
    }
    duplicate_commands = []
    if is_owner:
        duplicate_commands = list(
            mongo.db.house_commands.find(
                {"owner_id": g.user.get("id"), "province_id": province_id, "status": "queued"},
                {"_id": 0, "command_type": 1, "payload": 1},
            )
        )
    province_commands = []
    if is_owner:
        province_commands = list(
            mongo.db.house_commands.find(
                {"owner_id": g.user.get("id"), "province_id": province_id},
                {"_id": 0, "command_type": 1, "payload": 1, "status": 1, "created_at": 1},
            ).sort("created_at", -1)
        )
        for cmd in province_commands:
            cmd["detail_summary"] = json.dumps(cmd.get("payload", {}))
            cmd["created_at"] = cmd.get("created_at").strftime("%Y-%m-%d %H:%M") if cmd.get("created_at") else ""
            cmd["result_message"] = cmd.get("result_message", "")
            cmd["processed_at"] = cmd.get("processed_at").strftime("%Y-%m-%d %H:%M") if cmd.get("processed_at") else ""
    buildings_catalog = load_buildings()
    building_names = sorted({b.get("name") for b in buildings_catalog if isinstance(b, dict) and b.get("name")})
    building_catalog = [
        {"name": item.get("name"), "class": item.get("class"), "tier": item.get("tier")}
        for item in buildings_catalog
        if isinstance(item, dict) and item.get("name")
    ]
    all_provinces = [
        {"id": item.get("id"), "name": item.get("name") or item.get("id")}
        for item in map_doc.get("provinces", [])
        if isinstance(item, dict) and item.get("id")
    ]
    all_provinces.sort(key=lambda item: item.get("name", item.get("id", "")))

    # Compute which provinces units can march to from this province
    moving_house_name = house.get("name") if house else ""
    reachable_province_ids = set()       # for province owner's garrison units
    user_reachable_province_ids = set()  # for logged-in user's foreign units stationed here
    _adj_mv = build_province_adjacency(map_doc)
    _sea_mv = {d.get("id"): d.get("is_sea", False) for d in mongo.db.province_details.find({}, {"_id": 0, "id": 1, "is_sea": 1}) if d.get("id")}
    _house_map_mv = {d.get("id"): d.get("house", "") for d in mongo.db.province_details.find({}, {"_id": 0, "id": 1, "house": 1}) if d.get("id")}
    if moving_house_name and is_owner:
        reachable_province_ids = compute_reachable_provinces(province_id, moving_house_name, _adj_mv, _sea_mv, _house_map_mv)
    if g.user:
        user_house_for_reach = mongo.db.houses.find_one({"owner_id": g.user.get("id")}, {"_id": 0, "name": 1}) or {}
        user_house_name_for_reach = user_house_for_reach.get("name", "")
        if user_house_name_for_reach and user_house_name_for_reach != moving_house_name:
            user_reachable_province_ids = compute_reachable_provinces(province_id, user_house_name_for_reach, _adj_mv, _sea_mv, _house_map_mv)
        else:
            user_reachable_province_ids = reachable_province_ids

    type_order = {"infantry": 0, "cavalry": 1, "ranged": 2, "support": 3}
    all_unit_defs = load_all_units()
    units_stationed_raw = details.get("units") if isinstance(details.get("units"), dict) else {}
    units_state_raw = details.get("units_state") if isinstance(details.get("units_state"), list) else []

    units_stationed = []
    units_upkeep = {}
    for uid, ucount in units_stationed_raw.items():
        udef = all_unit_defs.get(uid)
        if not udef or not ucount:
            continue
        try:
            ucount = int(ucount)
        except (TypeError, ValueError):
            continue
        unit_upkeep_total = {
            normalize_resource_key(k): int(round(float(v) * ucount))
            for k, v in udef.get("upkeep", {}).items()
            if normalize_resource_key(k)
        }
        unit_size = udef.get("unit_size", 1) or 1
        unit_upkeep_per_100 = {
            normalize_resource_key(k): round(float(v) / unit_size * 100, 1)
            for k, v in udef.get("upkeep", {}).items()
            if normalize_resource_key(k)
        }
        units_stationed.append({
            "id": uid,
            "name": udef.get("name", uid),
            "count": ucount,
            "unit_type": udef.get("unit_type"),
            "weapon": udef.get("weapon"),
            "unit_size": unit_size,
            "upkeep": unit_upkeep_total,
            "upkeep_per_100": unit_upkeep_per_100,
        })
        for res, amt in unit_upkeep_total.items():
            units_upkeep[res] = units_upkeep.get(res, 0) + amt
    units_stationed.sort(key=lambda u: (type_order.get(u["unit_type"], 99), u["name"]))

    units_in_training = []
    for entry in units_state_raw:
        uid = entry.get("unit_id")
        udef = all_unit_defs.get(uid) if uid else None
        if not udef:
            continue
        count = entry.get("count", 1)
        training_cost = {
            normalize_resource_key(k): int(round(float(v) * count))
            for k, v in udef.get("training_cost", {}).items()
            if normalize_resource_key(k)
        }
        units_in_training.append({
            "id": uid,
            "name": udef.get("name", uid),
            "count": count,
            "remaining_ticks": entry.get("remaining_ticks", 0),
            "unit_type": udef.get("unit_type"),
            "training_cost": training_cost,
        })

    unit_catalog = sorted(
        all_unit_defs.values(),
        key=lambda u: (type_order.get(u.get("unit_type"), 99), u.get("name", ""))
    )

    # Foreign units stationed in this province (owned by other houses)
    foreign_stationed = []
    foreign_upkeep = {}
    for fu in (details.get("foreign_units") or []):
        fu_uid = fu.get("unit_id")
        fu_count = get_int(fu.get("count"), 0)
        fu_def = all_unit_defs.get(fu_uid) if fu_uid else None
        if not fu_def or not fu_count:
            continue
        fu_upkeep_total = {
            normalize_resource_key(k): int(round(float(v) * fu_count))
            for k, v in fu_def.get("upkeep", {}).items()
            if normalize_resource_key(k)
        }
        fu_unit_size = fu_def.get("unit_size", 1) or 1
        fu_upkeep_per_100 = {
            normalize_resource_key(k): round(float(v) / fu_unit_size * 100, 1)
            for k, v in fu_def.get("upkeep", {}).items()
            if normalize_resource_key(k)
        }
        foreign_stationed.append({
            "id": fu_uid,
            "name": fu_def.get("name", fu_uid),
            "count": fu_count,
            "unit_type": fu_def.get("unit_type"),
            "owner_house": fu.get("owner_house", ""),
            "upkeep_per_100": fu_upkeep_per_100,
            "upkeep": fu_upkeep_total,
            "can_move": bool(g.user and fu.get("owner_id") == g.user.get("id")),
        })
        for res, amt in fu_upkeep_total.items():
            foreign_upkeep[res] = foreign_upkeep.get(res, 0) + amt
    foreign_stationed.sort(key=lambda u: (type_order.get(u["unit_type"], 99), u["name"]))

    # Movements passing through or originating from this province
    user_house_name_for_mv = house.get("name") if house else ""
    movements_here = []
    for mv in mongo.db.unit_movements.find(
        {"status": "moving", "$or": [
            {"current_province_id": province_id},
            {"destination_province_id": province_id},
            {"origin_province_id": province_id},
        ]},
        {"_id": 0, "unit_id": 1, "count": 1, "owner_house": 1, "owner_id": 1,
         "current_province_id": 1, "destination_province_id": 1, "route": 1, "route_step": 1,
         "movement_banked": 1},
    ):
        mv_uid = mv.get("unit_id")
        mv_def = all_unit_defs.get(mv_uid) if mv_uid else None
        dest_province_id_mv = mv.get("destination_province_id", "")
        dest_name_mv = province_names.get(dest_province_id_mv, dest_province_id_mv)
        cur_name_mv = province_names.get(mv.get("current_province_id", ""), mv.get("current_province_id", ""))
        route_mv = mv.get("route", [])
        route_step = get_int(mv.get("route_step"), 0)
        steps_remaining = max(0, len(route_mv) - 1 - route_step)
        try:
            banked = float(mv.get("movement_banked", 0))
        except (TypeError, ValueError):
            banked = 0.0
        # 2 banked ticks needed per land step; show how far into the current step
        ticks_into_step = min(int(banked), 1)
        next_province_id = route_mv[route_step + 1] if route_step + 1 < len(route_mv) else ""
        next_province_name = province_names.get(next_province_id, next_province_id) if next_province_id else ""
        movements_here.append({
            "unit_name": mv_def.get("name", mv_uid) if mv_def else mv_uid,
            "count": get_int(mv.get("count"), 0),
            "owner_house": mv.get("owner_house", ""),
            "current_province": cur_name_mv,
            "destination": dest_name_mv,
            "steps_remaining": steps_remaining,
            "ticks_into_step": ticks_into_step,
            "next_province": next_province_name,
        })

    season_doc = mongo.db.global_modifiers.find_one({"name": "global_modifiers"}) or {}
    season_temp_offset = round(float(season_doc.get("season_temp_offset", 0.0)), 2)
    season_trend = round(float(season_doc.get("season_trend", 0.0)), 4)
    season_nudge_dir = int(season_doc.get("season_nudge_dir", 1))
    season_breakpoint = round(float(season_doc.get("season_breakpoint", BP_MAX)), 2)

    return render_template(
        "province_detail.html",
        province_id=province_id,
        province_name=details.get("name") or province.get("name") or province_id,
        season_temp_offset=season_temp_offset,
        season_trend=season_trend,
        season_nudge_dir=season_nudge_dir,
        season_breakpoint=season_breakpoint,
        house=details.get("house", defaults["house"]),
        house_capital=capital.get("name") if capital else None,
        distance_to_capital=distance_to_capital,
        political_control=details.get("political_control", defaults["political_control"]),
        stability=stability_value,
        tax_rate=tax_rate_value,
        base_temperature=details.get("base_temperature", defaults.get("base_temperature", 50)),
        temperature=calculate_temperature(details),
        vegetation=details.get("vegetation", defaults.get("vegetation", 50)),
        rockiness=details.get("rockiness", defaults.get("rockiness", 50)),
        is_sea=details.get("is_sea", defaults.get("is_sea", False)),
        terrain=describe_terrain(
            details.get("base_temperature", defaults.get("base_temperature", 50)),
            details.get("vegetation", defaults.get("vegetation", 50)),
            details.get("rockiness", defaults.get("rockiness", 50)),
            details.get("is_sea", defaults.get("is_sea", False)),
        ),
        population=int(round(population)),
        population_capacity=int(round(population_capacity)),
        population_bar=population_bar,
        workforce_bar=workforce_bar,
        prosperity=prosperity_value,
        prosperity_gain_per_tick=prosperity_delta,
        prosperity_bar=prosperity_bar,
        tax_base=tax_base_value,
        tax_base_remaining=tax_base_remaining,
        house_income=house_income,
        migration_attraction=calculate_migration_attraction(details),
        base_food_richness=details.get("base_food_richness", details.get("richness", {}).get("Food", defaults.get("base_food_richness", 0))),
        base_mounts_richness=details.get("base_mounts_richness", details.get("richness", {}).get("Mounts", defaults.get("base_mounts_richness", 0))),
        calculated_food_richness=get_int_value(calculate_food_mounts_richness(details).get("food")),
        calculated_mounts_richness=get_int_value(calculate_food_mounts_richness(details).get("mounts")),
        resources=resources,
        trade_routes=trade_routes,
        migration_routes=migration_routes,
        buildings=building_effects.get("states", []),
        building_benefits=building_effects.get("benefits", {}),
        building_upkeep=round_dict_values(building_effects.get("upkeep")),
        building_costs=round_dict_values(building_effects.get("build_cost")),
        units_stationed=units_stationed,
        units_in_training=units_in_training,
        units_upkeep=units_upkeep,
        unit_catalog=unit_catalog,
        foreign_stationed=foreign_stationed,
        foreign_upkeep=foreign_upkeep,
        movements_here=movements_here,
        reachable_province_ids=reachable_province_ids,
        user_reachable_province_ids=user_reachable_province_ids,
        is_owner=is_owner,
        building_options=building_names,
        building_catalog=building_catalog,
        all_provinces=all_provinces,
        resource_names=defaults.get("resources", []),
        duplicate_commands=duplicate_commands,
        province_commands=province_commands,
    )

@map_routes.route("/province/<province_id>/commands", methods=["POST"])
def province_queue_command(province_id):
    if not g.user:
        abort(403)
    details = mongo.db.province_details.find_one({"id": province_id}) or {}
    province_house = mongo.db.houses.find_one({"name": details.get("house", "")}, {"_id": 0}) if details.get("house") else None
    is_province_owner = bool(province_house and province_house.get("owner_id") == g.user.get("id"))

    command_type = request.form.get("command_type")
    if not command_type:
        flash("Command type is required.")
        return redirect(url_for("map_routes.province_detail", province_id=province_id))

    if is_province_owner:
        house = province_house
    elif command_type == "move_unit":
        # Allow if the user has foreign units stationed in this province
        user_house = mongo.db.houses.find_one({"owner_id": g.user.get("id")}, {"_id": 0}) or {}
        user_house_name = user_house.get("name", "")
        foreign_units_list = details.get("foreign_units", []) if isinstance(details.get("foreign_units"), list) else []
        if not user_house_name or not any(f.get("owner_house") == user_house_name for f in foreign_units_list):
            abort(403)
        house = user_house
    else:
        abort(403)

    payload = {}
    if command_type == "set_tax_rate":
        tax_rate = parse_tax_rate(request.form.get("tax_rate"))
        payload["tax_rate"] = tax_rate
    elif command_type == "trade_route":
        trade_to_id = request.form.get("trade_to_id")
        resource = request.form.get("resource")
        amount = get_int(request.form.get("amount"), 0)
        if not trade_to_id or not resource or amount <= 0:
            flash("Trade route requires a destination, resource, and amount.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        payload.update({"to_id": trade_to_id, "resource": resource, "amount": amount})
    elif command_type == "trade_route_remove":
        route_id = request.form.get("route_id")
        if not route_id:
            flash("Trade route selection is required.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        try:
            route_obj_id = ObjectId(route_id)
        except Exception:
            flash("Invalid trade route selection.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        route = mongo.db.player_trade_routes.find_one({"_id": route_obj_id})
        if not route or route.get("owner_id") != g.user.get("id"):
            flash("Trade route not found.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        payload.update({"route_id": route_id})
    elif command_type in ("build_start", "build_upgrade", "build_dismantle"):
        building_name = request.form.get("building_name")
        if not building_name:
            flash("Building name is required for this command.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        payload["building_name"] = building_name
    elif command_type == "train_unit":
        unit_id = request.form.get("unit_id")
        count = get_int(request.form.get("count"), 1)
        if not unit_id or count < 1:
            flash("Unit type and count are required.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        payload.update({"unit_id": unit_id, "count": count})
    elif command_type == "disband_unit":
        unit_id = request.form.get("unit_id")
        count = get_int(request.form.get("count"), 1)
        if not unit_id or count < 1:
            flash("Unit type and count are required.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        payload.update({"unit_id": unit_id, "count": count})
    elif command_type == "move_unit":
        unit_id = request.form.get("unit_id")
        count = get_int(request.form.get("count"), 1)
        to_province_id = request.form.get("to_province_id")
        if not unit_id or count < 1 or not to_province_id:
            flash("Unit type, count, and destination province are required.")
            return redirect(url_for("map_routes.province_detail", province_id=province_id))
        payload.update({"unit_id": unit_id, "count": count, "to_province_id": to_province_id})
    else:
        flash("Unknown command type.")
        return redirect(url_for("map_routes.province_detail", province_id=province_id))

    mongo.db.house_commands.insert_one(
        {
            "house_id": house.get("id"),
            "house_name": house.get("name"),
            "owner_id": g.user.get("id"),
            "owner_name": g.user.get("name"),
            "command_type": command_type,
            "province_id": province_id,
            "payload": payload,
            "status": "queued",
            "created_at": datetime.datetime.utcnow(),
        }
    )
    flash("Command queued.")
    return redirect(url_for("map_routes.province_detail", province_id=province_id))

def build_command_result(status, message):
    return {"status": status, "message": message}

def apply_house_command(command, province_ids, resources, building_by_name, building_by_class_tier, adjacency=None, sea_map=None):
    command_type = command.get("command_type")
    payload = command.get("payload") if isinstance(command.get("payload"), dict) else {}
    province_id = command.get("province_id")
    if not province_id:
        return build_command_result("failed", "Missing province id.")
    if province_ids and province_id not in province_ids:
        return build_command_result("failed", "Province not found on map.")
    details = mongo.db.province_details.find_one({"id": province_id}) or {}
    if not details:
        return build_command_result("failed", "Province details not found.")
    house_name = command.get("house_name")
    if house_name and details.get("house") and details.get("house") != house_name:
        return build_command_result("failed", "House no longer controls the province.")

    if command_type == "set_tax_rate":
        tax_rate = parse_tax_rate(payload.get("tax_rate"))
        tax_rate = int(round(clamp(tax_rate, 0, 100)))
        mongo.db.province_details.update_one(
            {"id": province_id},
            {"$set": {"tax_rate": tax_rate}},
            upsert=True,
        )
        return build_command_result("completed", f"Tax rate set to {tax_rate}%.")

    if command_type == "trade_route":
        to_id = payload.get("to_id")
        resource = payload.get("resource")
        amount = get_int(payload.get("amount"), 0)
        if not to_id or not resource or amount <= 0:
            return build_command_result("failed", "Trade route payload missing destination, resource, or amount.")
        if to_id == province_id:
            return build_command_result("failed", "Trade route destination must differ from origin.")
        if province_ids and to_id not in province_ids:
            return build_command_result("failed", "Trade route destination not found.")
        if resources and resource not in resources:
            return build_command_result("failed", "Trade route resource is not valid.")
        mongo.db.player_trade_routes.insert_one(
            {
                "from": province_id,
                "to": to_id,
                "resource": resource,
                "amount": amount,
                "house_id": command.get("house_id"),
                "house_name": command.get("house_name"),
                "owner_id": command.get("owner_id"),
                "owner_name": command.get("owner_name"),
                "created_at": datetime.datetime.utcnow(),
            }
        )
        return build_command_result("completed", "Trade route created.")

    if command_type == "trade_route_remove":
        route_id = payload.get("route_id")
        if not route_id:
            return build_command_result("failed", "Trade route selection is required.")
        try:
            route_obj_id = ObjectId(route_id)
        except Exception:
            return build_command_result("failed", "Invalid trade route selection.")
        route = mongo.db.player_trade_routes.find_one({"_id": route_obj_id})
        if not route:
            return build_command_result("failed", "Trade route not found.")
        if route.get("owner_id") != command.get("owner_id"):
            return build_command_result("failed", "Trade route owner mismatch.")
        if route.get("from") != province_id:
            return build_command_result("failed", "Only the origin province may remove this route.")
        mongo.db.player_trade_routes.delete_one({"_id": route_obj_id})
        return build_command_result("completed", "Trade route removed.")

    if command_type in ("build_start", "build_upgrade", "build_dismantle"):
        building_name = payload.get("building_name")
        if not building_name:
            return build_command_result("failed", "Building name is required.")
        if building_name not in building_by_name:
            return build_command_result("failed", "Unknown building name.")
        states = normalize_building_states(details)

        if command_type == "build_start":
            if any(item.get("name") == building_name for item in states):
                return build_command_result("failed", "Building already exists in the province.")
            states.append({"name": building_name, "status": "construction"})
            mongo.db.province_details.update_one(
                {"id": province_id},
                {"$set": {"buildings_state": states, "buildings": [item["name"] for item in states]}},
                upsert=True,
            )
            return build_command_result("completed", f"Construction started for {building_name}.")

        if command_type == "build_upgrade":
            entry = next((item for item in states if item.get("name") == building_name), None)
            if not entry:
                return build_command_result("failed", "Building not found in the province.")
            if entry.get("status") in ("construction", "upgrading"):
                return build_command_result("failed", "Building is already under construction or upgrading.")
            building = building_by_name.get(building_name)
            b_class = building.get("class")
            tier = building.get("tier")
            if not b_class or not isinstance(tier, (int, float)):
                return build_command_result("failed", "Building cannot be upgraded.")
            next_building = building_by_class_tier.get((b_class, int(tier) + 1))
            if not next_building:
                return build_command_result("failed", "No higher tier building is available.")
            entry["status"] = "upgrading"
            mongo.db.province_details.update_one(
                {"id": province_id},
                {"$set": {"buildings_state": states, "buildings": [item["name"] for item in states]}},
                upsert=True,
            )
            return build_command_result("completed", f"Upgrade started toward {next_building.get('name', building_name)}.")

        if command_type == "build_dismantle":
            new_states = [item for item in states if item.get("name") != building_name]
            if len(new_states) == len(states):
                return build_command_result("failed", "Building not found in the province.")
            mongo.db.province_details.update_one(
                {"id": province_id},
                {"$set": {"buildings_state": new_states, "buildings": [item["name"] for item in new_states]}},
                upsert=True,
            )
            return build_command_result("completed", f"{building_name} dismantled.")

    if command_type == "train_unit":
        unit_id = payload.get("unit_id")
        count = get_int(payload.get("count"), 1)
        if not unit_id or count < 1:
            return build_command_result("failed", "Unit type and count are required.")
        all_unit_defs = load_all_units()
        unit_def = all_unit_defs.get(unit_id)
        if not unit_def:
            return build_command_result("failed", f"Unknown unit type: {unit_id}.")
        building_effects = calculate_building_effects(details)
        unit_capacity = get_int(building_effects.get("benefits", {}).get("unit_capacity"), 0)
        if unit_capacity <= 0:
            return build_command_result("failed", "This province has no Barracks. Build one before training units.")
        units_state = details.get("units_state") if isinstance(details.get("units_state"), list) else []
        current_training = sum(get_int(e.get("count"), 0) for e in units_state)
        if current_training + count > unit_capacity:
            available = max(0, unit_capacity - current_training)
            return build_command_result(
                "failed",
                f"Not enough training capacity (capacity: {unit_capacity}, in use: {current_training}, available: {available})."
            )
        training_ticks = get_int(unit_def.get("training_time_ticks"), 1)
        units_state.append({"unit_id": unit_id, "count": count, "remaining_ticks": training_ticks})
        mongo.db.province_details.update_one(
            {"id": province_id},
            {"$set": {"units_state": units_state}},
            upsert=True,
        )
        return build_command_result("completed", f"Training {count}x {unit_def.get('name', unit_id)} queued ({training_ticks} ticks).")

    if command_type == "disband_unit":
        unit_id = payload.get("unit_id")
        count = get_int(payload.get("count"), 1)
        if not unit_id or count < 1:
            return build_command_result("failed", "Unit type and count are required.")
        units_map = details.get("units") if isinstance(details.get("units"), dict) else {}
        current = get_int(units_map.get(unit_id), 0)
        if current < count:
            return build_command_result("failed", f"Not enough units to disband (have {current}, requested {count}).")
        new_count = current - count
        if new_count <= 0:
            units_map.pop(unit_id, None)
        else:
            units_map[unit_id] = new_count
        mongo.db.province_details.update_one(
            {"id": province_id},
            {"$set": {"units": units_map}},
            upsert=True,
        )
        return build_command_result("completed", f"Disbanded {count}x {unit_id}.")

    if command_type == "move_unit":
        unit_id = payload.get("unit_id")
        count = get_int(payload.get("count"), 1)
        to_province_id = payload.get("to_province_id")
        if not unit_id or count < 1 or not to_province_id:
            return build_command_result("failed", "Unit type, count, and destination province are required.")
        if to_province_id == province_id:
            return build_command_result("failed", "Destination must differ from origin.")

        all_unit_defs_mv = load_all_units()
        unit_def_mv = all_unit_defs_mv.get(unit_id)
        if not unit_def_mv:
            return build_command_result("failed", f"Unknown unit type: {unit_id}.")

        house_name = command.get("house_name")

        # Locate the units — either in the province owner's pool or in foreign_units
        units_map = details.get("units") if isinstance(details.get("units"), dict) else {}
        foreign_units_list = details.get("foreign_units", []) if isinstance(details.get("foreign_units"), list) else []
        province_house = details.get("house", "")

        if province_house == house_name:
            # Moving own units from own province
            current = get_int(units_map.get(unit_id), 0)
            if current < count:
                return build_command_result("failed", f"Not enough units (have {current}, requested {count}).")
            source_is_foreign = False
        else:
            # Moving foreign units from someone else's province
            fu_entry = next((f for f in foreign_units_list if f.get("unit_id") == unit_id and f.get("owner_house") == house_name), None)
            if not fu_entry or get_int(fu_entry.get("count"), 0) < count:
                have = get_int(fu_entry.get("count"), 0) if fu_entry else 0
                return build_command_result("failed", f"Not enough units (have {have}, requested {count}).")
            source_is_foreign = True

        # Load map data for pathfinding
        _adj = adjacency
        _sea = sea_map
        if _adj is None or _sea is None:
            map_doc_mv = mongo.db.map_data.find_one({"name": "map"}) or {}
            _adj = build_province_adjacency(map_doc_mv)
            _sea = {d.get("id"): d.get("is_sea", False) for d in mongo.db.province_details.find({}, {"_id": 0, "id": 1, "is_sea": 1}) if d.get("id")}

        # Validate destination accessibility and compute land path
        dest_details = mongo.db.province_details.find_one({"id": to_province_id}) or {}
        if not dest_details:
            return build_command_result("failed", "Destination province not found.")
        if _sea.get(to_province_id):
            return build_command_result("failed", "Land units cannot be ordered to a sea province.")

        dest_house = dest_details.get("house", "")
        allowed, reason = check_movement_permission(house_name, dest_house)
        if not allowed:
            return build_command_result("failed", f"Cannot move to destination: {reason}")

        path = build_land_only_path(_adj, province_id, to_province_id, _sea)
        if not path:
            return build_command_result("failed", "No land route to destination found.")

        # Validate each intermediate province is passable
        for step_id in path[1:-1]:
            step_details = mongo.db.province_details.find_one({"id": step_id}, {"house": 1}) or {}
            step_house = step_details.get("house", "")
            ok, msg = check_movement_permission(house_name, step_house)
            if not ok:
                step_name = step_id
                return build_command_result("failed", f"Route blocked at {step_name}: {msg}")

        # Deduct units from source
        if source_is_foreign:
            new_foreign = []
            for f in foreign_units_list:
                if f.get("unit_id") == unit_id and f.get("owner_house") == house_name:
                    remaining = get_int(f.get("count"), 0) - count
                    if remaining > 0:
                        new_foreign.append({**f, "count": remaining})
                else:
                    new_foreign.append(f)
            mongo.db.province_details.update_one(
                {"id": province_id},
                {"$set": {"foreign_units": new_foreign}},
                upsert=True,
            )
        else:
            new_count = get_int(units_map.get(unit_id), 0) - count
            if new_count <= 0:
                units_map.pop(unit_id, None)
            else:
                units_map[unit_id] = new_count
            mongo.db.province_details.update_one(
                {"id": province_id},
                {"$set": {"units": units_map}},
                upsert=True,
            )

        # Create the movement record; units will advance each movement tick
        mongo.db.unit_movements.insert_one({
            "unit_id": unit_id,
            "count": count,
            "owner_house": house_name,
            "owner_id": command.get("owner_id", ""),
            "origin_province_id": province_id,
            "current_province_id": province_id,
            "destination_province_id": to_province_id,
            "route": path,
            "route_step": 0,
            "movement_banked": 0.0,
            "status": "moving",
            "created_at": datetime.datetime.utcnow(),
        })

        dest_name = dest_details.get("name") or to_province_id
        steps = len(path) - 1
        return build_command_result("completed", f"Marching {count}x {unit_def_mv.get('name', unit_id)} to {dest_name} ({steps} step{'s' if steps != 1 else ''}).")

    return build_command_result("failed", "Unknown command type.")

def run_house_command_tick():
    queued = list(mongo.db.house_commands.find({"status": "queued"}).sort("created_at", ASCENDING))
    counts = {"processed": len(queued), "completed": 0, "failed": 0}
    if not queued:
        return counts
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    province_ids = {
        province.get("id")
        for province in map_doc.get("provinces", [])
        if isinstance(province, dict) and province.get("id")
    }
    defaults = load_schema_defaults()
    resources = defaults.get("resources", [])
    if not isinstance(resources, list):
        resources = []
    buildings = load_buildings()
    building_by_name, building_by_class_tier = build_building_index(buildings)
    # Pre-build adjacency and sea map once for move_unit pathfinding
    adjacency = build_province_adjacency(map_doc)
    sea_map = {d.get("id"): d.get("is_sea", False) for d in mongo.db.province_details.find({}, {"_id": 0, "id": 1, "is_sea": 1}) if d.get("id")}
    for command in queued:
        processed_at = datetime.datetime.utcnow()
        result = apply_house_command(command, province_ids, resources, building_by_name, building_by_class_tier, adjacency=adjacency, sea_map=sea_map)
        status = result.get("status", "failed")
        if status == "completed":
            counts["completed"] += 1
        else:
            counts["failed"] += 1
        mongo.db.house_commands.update_one(
            {"_id": command["_id"]},
            {
                "$set": {
                    "status": status,
                    "result_message": result.get("message", ""),
                    "processed_at": processed_at,
                }
            },
        )
    return counts

BASE_NUDGE     = 0.075
TREND_FRACTION = 0.20
NUDGE_STD_DEV  = 0.225
BP_MIN         = 15.0
BP_MAX         = 25.0

def run_season_tick():
    mod_doc = mongo.db.global_modifiers.find_one({"name": "global_modifiers"}) or {}

    temp_offset   = float(mod_doc.get("season_temp_offset", 0.0))
    trend         = float(mod_doc.get("season_trend", 0.0))
    nudge_dir     = int(mod_doc.get("season_nudge_dir", 1))
    breakpoint_val = float(mod_doc.get("season_breakpoint", random.uniform(BP_MIN, BP_MAX)))

    # Drift the trend: directed nudge + proportional drag + gaussian noise
    trend += (nudge_dir * BASE_NUDGE) - (TREND_FRACTION * trend) + random.gauss(0, NUDGE_STD_DEV)

    # Apply the trend to the global offset
    temp_offset += trend

    # Check whether the current breakpoint has been crossed; only nudgeDir changes
    if nudge_dir == 1 and temp_offset >= breakpoint_val:
        nudge_dir = -1
        breakpoint_val = -random.uniform(BP_MIN, BP_MAX)
    elif nudge_dir == -1 and temp_offset <= breakpoint_val:
        nudge_dir = 1
        breakpoint_val = random.uniform(BP_MIN, BP_MAX)

    mongo.db.global_modifiers.update_one(
        {"name": "global_modifiers"},
        {"$set": {
            "season_temp_offset": round(temp_offset, 4),
            "season_trend":       round(trend, 6),
            "season_nudge_dir":   nudge_dir,
            "season_breakpoint":  round(breakpoint_val, 4),
        }},
        upsert=True,
    )

    mongo.db.season_history.insert_one({
        "temp_offset": round(temp_offset, 4),
        "trend":       round(trend, 6),
        "nudge_dir":   nudge_dir,
        "created_at":  datetime.datetime.utcnow(),
    })

    # Update every province's temperature to base + seasonal offset
    all_details = list(mongo.db.province_details.find({}, {"_id": 0, "id": 1, "base_temperature": 1}))
    updated = 0
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        base_temp = float(details.get("base_temperature", 50))
        new_temp = round(base_temp + temp_offset, 2)
        mongo.db.province_details.update_one(
            {"id": pid},
            {"$set": {"temperature": new_temp}},
        )
        updated += 1

    return {
        "updated": updated,
        "temp_offset": round(temp_offset, 2),
        "trend": round(trend, 4),
    }

def run_resource_tick():
    defaults = load_schema_defaults()
    all_details = list(mongo.db.province_details.find({}, {"_id": 0}))
    trade_doc = mongo.db.trade_routes.find_one({"name": "current"}) or {}
    trade_totals = trade_doc.get("totals", {}) if isinstance(trade_doc, dict) else {}
    player_trade_totals = build_player_trade_totals()
    combined_trade_totals = combine_trade_totals(trade_totals, player_trade_totals)

    # Pre-build marching unit upkeep grouped by current province
    _all_unit_defs = load_all_units()
    _marching_upkeep_by_province = {}
    for _mv in mongo.db.unit_movements.find({"status": "moving"}, {"_id": 0, "unit_id": 1, "count": 1, "current_province_id": 1}):
        _mv_pid = _mv.get("current_province_id")
        if not _mv_pid:
            continue
        _mv_uid = _mv.get("unit_id")
        _mv_count = _mv.get("count", 0)
        _mv_def = _all_unit_defs.get(_mv_uid) if _mv_uid else None
        if not _mv_def or not _mv_count:
            continue
        try:
            _mv_count = float(_mv_count)
        except (TypeError, ValueError):
            continue
        if _mv_pid not in _marching_upkeep_by_province:
            _marching_upkeep_by_province[_mv_pid] = {}
        for _rk, _rv in _mv_def.get("upkeep", {}).items():
            _rkey = normalize_resource_key(_rk)
            if _rkey:
                try:
                    _marching_upkeep_by_province[_mv_pid][_rkey] = _marching_upkeep_by_province[_mv_pid].get(_rkey, 0) + float(_rv) * _mv_count
                except (TypeError, ValueError):
                    pass

    updated = 0
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        building_effects = calculate_building_effects(details)
        resource_flows = calculate_resource_flows(details, building_effects, marching_upkeep=_marching_upkeep_by_province.get(pid))
        net = resource_flows.get("total_net_production", {})
        trade_for_province = combined_trade_totals.get(pid, {}) if isinstance(combined_trade_totals, dict) else {}
        if isinstance(trade_for_province, dict):
            for resource, delta in trade_for_province.items():
                try:
                    delta_val = float(delta)
                except (TypeError, ValueError):
                    delta_val = 0
                net[resource] = net.get(resource, 0) + delta_val
        stockpiles = details.get("stockpiles") if isinstance(details.get("stockpiles"), dict) else {}
        resources = details.get("resources") if isinstance(details.get("resources"), list) else defaults.get("resources", [])
        next_stockpiles = {}
        for resource in resources:
            delta = net.get(resource, 0)
            try:
                delta = float(delta)
            except (TypeError, ValueError):
                delta = 0
            current = stockpiles.get(resource, 0)
            try:
                current = float(current)
            except (TypeError, ValueError):
                current = 0
            next_stockpiles[resource] = current + delta
        mongo.db.province_details.update_one(
            {"id": pid},
            {"$set": {"stockpiles": next_stockpiles}},
            upsert=True,
        )
        updated += 1
    return {"updated": updated}

def run_prosperity_tick():
    all_details = list(mongo.db.province_details.find({}, {"_id": 0}))
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    trade_doc = mongo.db.trade_routes.find_one({"name": "current"}) or {}
    trade_prosperity_totals = trade_doc.get("prosperity_totals", {}) if isinstance(trade_doc, dict) else {}
    trade_totals_map = trade_doc.get("totals", {}) if isinstance(trade_doc, dict) else {}
    player_trade_totals = build_player_trade_totals()
    combined_trade_totals = combine_trade_totals(trade_totals_map, player_trade_totals)
    trade_money_costs = trade_doc.get("money_costs", {}) if isinstance(trade_doc, dict) else {}
    trade_money_transfers = trade_doc.get("money_transfers", {}) if isinstance(trade_doc, dict) else {}
    sea_map = {doc.get("id"): doc.get("is_sea", False) for doc in all_details if doc.get("id")}
    house_caps = {
        house.get("name"): house.get("capital_province_id")
        for house in mongo.db.houses.find({}, {"_id": 0, "name": 1, "capital_province_id": 1})
        if house.get("name")
    }
    updated = 0
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        building_effects = calculate_building_effects(details)
        resource_flows = calculate_resource_flows(details, building_effects)
        net = resource_flows.get("total_net_production", {})
        trade_for_province = combined_trade_totals.get(pid, {}) if isinstance(combined_trade_totals, dict) else {}
        if isinstance(trade_for_province, dict):
            for resource, delta in trade_for_province.items():
                try:
                    delta_val = float(delta)
                except (TypeError, ValueError):
                    delta_val = 0
                net[resource] = net.get(resource, 0) + delta_val
        stockpiles = details.get("stockpiles") if isinstance(details.get("stockpiles"), dict) else {}
        house_name = details.get("house")
        capital_id = house_caps.get(house_name)
        distance_to_capital = find_province_distance(map_doc, pid, capital_id, sea_map) if capital_id else 0
        stability_value = calculate_stability(details, distance_to_capital, net)
        prosperity_gain = calculate_prosperity_gain_per_tick(details, stability_value, resource_flows, stockpiles)
        trade_bonus = 0
        if isinstance(trade_prosperity_totals, dict):
            try:
                trade_bonus = float(trade_prosperity_totals.get(pid, 0))
            except (TypeError, ValueError):
                trade_bonus = 0
        prosperity_gain += trade_bonus
        current_prosperity = details.get("prosperity", 0)
        try:
            current_prosperity = float(current_prosperity)
        except (TypeError, ValueError):
            current_prosperity = 0
        next_prosperity = clamp(current_prosperity + prosperity_gain, -100, 100)
        province_trade_totals = combined_trade_totals.get(pid, {}) if isinstance(combined_trade_totals, dict) else {}
        tax_base = calculate_tax_base(details, province_trade_totals)
        money_cost = 0
        if isinstance(trade_money_costs, dict):
            try:
                money_cost = float(trade_money_costs.get(pid, 0))
            except (TypeError, ValueError):
                money_cost = 0
        money_transfer = 0
        if isinstance(trade_money_transfers, dict):
            try:
                money_transfer = float(trade_money_transfers.get(pid, 0))
            except (TypeError, ValueError):
                money_transfer = 0
        tax_base_remaining = tax_base - money_cost + money_transfer
        mongo.db.province_details.update_one(
            {"id": pid},
            {
                "$set": {
                    "prosperity": next_prosperity,
                    "prosperity_gain_per_tick": prosperity_gain,
                    "tax_base": tax_base,
                    "tax_base_remaining": tax_base_remaining,
                }
            },
            upsert=True,
        )
        updated += 1
    return {"updated": updated}

def run_population_tick():
    all_details = list(mongo.db.province_details.find({}, {"_id": 0}))
    migration_doc = mongo.db.migration_routes.find_one({"name": "current"}) or {}
    migration_totals = migration_doc.get("totals", {}) if isinstance(migration_doc, dict) else {}
    updated = 0
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        is_sea = details.get("is_sea", False)
        population = details.get("population", 0)
        try:
            population = float(population)
        except (TypeError, ValueError):
            population = 0
        if is_sea:
            net_population_change = -population
            next_population = 0
        else:
            population_change = calculate_population_growth(details)
            migration_change = 0
            if isinstance(migration_totals, dict):
                try:
                    migration_change = float(migration_totals.get(pid, 0))
                except (TypeError, ValueError):
                    migration_change = 0
            net_population_change = population_change + migration_change
            next_population = population + net_population_change
        mongo.db.province_details.update_one(
            {"id": pid},
            {
                "$set": {
                    "population": int(round(next_population)),
                    "population_change": int(round(net_population_change)),
                }
            },
            upsert=True,
        )
        updated += 1
    return {"updated": updated}

def run_building_tick():
    buildings = load_buildings()
    building_by_name, building_by_class_tier = build_building_index(buildings)
    all_details = list(mongo.db.province_details.find({}, {"_id": 0}))
    updated = 0
    completed = 0
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        states = normalize_building_states(details)
        changed = False
        for entry in states:
            status = entry.get("status")
            if status not in ("construction", "upgrading"):
                continue
            building = building_by_name.get(entry.get("name"))
            if not building:
                continue
            remaining = entry.get("remaining_ticks")
            if not isinstance(remaining, (int, float)):
                remaining = None
            if status == "upgrading":
                b_class = building.get("class")
                tier = building.get("tier")
                next_building = None
                if b_class and isinstance(tier, (int, float)):
                    next_building = building_by_class_tier.get((b_class, int(tier) + 1))
                if not next_building:
                    entry["status"] = "finished"
                    entry.pop("remaining_ticks", None)
                    changed = True
                    continue
                if remaining is None:
                    remaining = get_int(next_building.get("building_time_ticks"), 1)
                remaining = max(0, int(round(remaining)) - 1)
                if remaining <= 0:
                    entry["name"] = next_building.get("name", entry.get("name"))
                    entry["status"] = "finished"
                    entry.pop("remaining_ticks", None)
                    completed += 1
                else:
                    entry["remaining_ticks"] = remaining
                changed = True
            else:
                if remaining is None:
                    remaining = get_int(building.get("building_time_ticks"), 1)
                remaining = max(0, int(round(remaining)) - 1)
                if remaining <= 0:
                    entry["status"] = "finished"
                    entry.pop("remaining_ticks", None)
                    completed += 1
                else:
                    entry["remaining_ticks"] = remaining
                changed = True
        if changed:
            mongo.db.province_details.update_one(
                {"id": pid},
                {"$set": {"buildings_state": states, "buildings": [item["name"] for item in states]}},
                upsert=True,
            )
            updated += 1
    return {"updated": updated, "completed": completed}

def run_unit_training_tick():
    all_unit_defs = load_all_units()
    all_details = list(mongo.db.province_details.find({}, {"_id": 0}))
    updated = 0
    completed = 0
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        units_state = details.get("units_state") if isinstance(details.get("units_state"), list) else []
        if not units_state:
            continue
        units_map = details.get("units") if isinstance(details.get("units"), dict) else {}
        changed = False
        remaining_state = []
        for entry in units_state:
            unit_id = entry.get("unit_id")
            count = get_int(entry.get("count"), 1)
            remaining = entry.get("remaining_ticks")
            unit_def = all_unit_defs.get(unit_id) if unit_id else None
            if not unit_def:
                continue
            if not isinstance(remaining, (int, float)):
                remaining = get_int(unit_def.get("training_time_ticks"), 1)
            remaining = max(0, int(round(remaining)) - 1)
            changed = True
            if remaining <= 0:
                units_map[unit_id] = get_int(units_map.get(unit_id), 0) + count
                completed += count
            else:
                entry["remaining_ticks"] = remaining
                remaining_state.append(entry)
        if changed:
            mongo.db.province_details.update_one(
                {"id": pid},
                {"$set": {"units": units_map, "units_state": remaining_state}},
                upsert=True,
            )
            updated += 1
    return {"updated": updated, "completed": completed}

def run_unit_movement_tick():
    """Advance every active unit_movements document along its route by movement_speed per tick.
    Land-to-land edge cost is 2, so a unit with speed 1 moves 0.5 provinces/tick and crosses
    a land border every 2 ticks.  When a unit reaches its destination it is deposited into
    foreign_units (or units if the province owner matches) and the movement document is closed.
    """
    all_unit_defs = load_all_units()
    movements = list(mongo.db.unit_movements.find({"status": "moving"}))
    if not movements:
        return {"advanced": 0, "arrived": 0}

    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    adjacency = build_province_adjacency(map_doc)
    sea_map = {d.get("id"): d.get("is_sea", False) for d in mongo.db.province_details.find({}, {"_id": 0, "id": 1, "is_sea": 1}) if d.get("id")}

    advanced = 0
    arrived = 0

    for mv in movements:
        unit_id = mv.get("unit_id")
        count = get_int(mv.get("count"), 1)
        owner_house = mv.get("owner_house", "")
        owner_id_mv = mv.get("owner_id", "")
        route = mv.get("route", [])
        route_step = get_int(mv.get("route_step"), 0)
        banked = float(mv.get("movement_banked", 0.0))

        unit_def = all_unit_defs.get(unit_id) if unit_id else None
        if not unit_def or not route or route_step >= len(route) - 1:
            # Already arrived or corrupted — clean up
            mongo.db.unit_movements.update_one(
                {"_id": mv["_id"]},
                {"$set": {"status": "arrived"}},
            )
            continue

        speed = float(unit_def.get("movement_speed", 1))
        banked += speed  # add this tick's movement allowance

        # Consume movement points to advance steps
        while route_step < len(route) - 1 and banked >= 2.0:
            next_province_id = route[route_step + 1]
            # Re-validate permission at each step (diplomacy may have changed)
            next_details = mongo.db.province_details.find_one({"id": next_province_id}, {"house": 1, "is_sea": 1}) or {}
            if next_details.get("is_sea"):
                # Route is now impassable — park the unit in current province
                mongo.db.unit_movements.update_one(
                    {"_id": mv["_id"]},
                    {"$set": {"status": "blocked", "block_reason": f"Route blocked by sea at {next_province_id}"}},
                )
                break
            next_house = next_details.get("house", "")
            ok, reason = check_movement_permission(owner_house, next_house)
            if not ok:
                mongo.db.unit_movements.update_one(
                    {"_id": mv["_id"]},
                    {"$set": {"status": "blocked", "block_reason": f"Route blocked at {next_province_id}: {reason}"}},
                )
                break
            banked -= 2.0
            route_step += 1
        else:
            # Not broken out of the while — movement proceeded normally
            if route_step >= len(route) - 1:
                # Arrived at destination
                dest_id = route[-1]
                dest_details = mongo.db.province_details.find_one({"id": dest_id}) or {}
                dest_house = dest_details.get("house", "")

                if dest_house == owner_house:
                    # Own province — add to units
                    units_map = dest_details.get("units", {}) if isinstance(dest_details.get("units"), dict) else {}
                    units_map[unit_id] = get_int(units_map.get(unit_id), 0) + count
                    mongo.db.province_details.update_one(
                        {"id": dest_id},
                        {"$set": {"units": units_map}},
                        upsert=True,
                    )
                else:
                    # Foreign province — add to foreign_units list
                    fu_list = dest_details.get("foreign_units", []) if isinstance(dest_details.get("foreign_units"), list) else []
                    matched = False
                    for fu in fu_list:
                        if fu.get("unit_id") == unit_id and fu.get("owner_house") == owner_house:
                            fu["count"] = get_int(fu.get("count"), 0) + count
                            matched = True
                            break
                    if not matched:
                        fu_list.append({"unit_id": unit_id, "count": count, "owner_house": owner_house, "owner_id": owner_id_mv})
                    mongo.db.province_details.update_one(
                        {"id": dest_id},
                        {"$set": {"foreign_units": fu_list}},
                        upsert=True,
                    )

                mongo.db.unit_movements.update_one(
                    {"_id": mv["_id"]},
                    {"$set": {"status": "arrived", "current_province_id": dest_id, "route_step": route_step, "movement_banked": banked}},
                )
                arrived += 1
            else:
                # Still moving — persist updated position
                mongo.db.unit_movements.update_one(
                    {"_id": mv["_id"]},
                    {"$set": {"route_step": route_step, "movement_banked": banked, "current_province_id": route[route_step]}},
                )
                advanced += 1

    return {"advanced": advanced, "arrived": arrived}

def run_migration_tick():
    all_details = list(mongo.db.province_details.find({}, {"_id": 0}))
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    migration_routes, migration_totals, migration_debug = calculate_migration_routes(map_doc, all_details)
    mongo.db.migration_routes.update_one(
        {"name": "current"},
        {
            "$set": {
                "name": "current",
                "routes": migration_routes,
                "totals": migration_totals,
                "debug": migration_debug,
                "updated_at": datetime.datetime.utcnow(),
            }
        },
        upsert=True,
    )
    return {"routes": len(migration_routes)}

def run_trade_tick_sync(requested_by=None):
    start_time = datetime.datetime.utcnow()
    job_doc = {
        "status": "running",
        "created_at": start_time,
        "started_at": start_time,
        "requested_by": requested_by,
    }
    job_result = mongo.db.trade_tick_jobs.insert_one(job_doc)
    try:
        provinces = list(mongo.db.province_details.find({}, {"_id": 0}))
        map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
        trades, trade_totals, prosperity_totals, money_costs, money_transfers, trade_debug = calculate_trade_routes(map_doc, provinces)
        rules = load_trade_rules()
        stored_trades, stored_debug = build_trade_storage(trades, trade_debug, rules)
        mongo.db.trade_routes.update_one(
            {"name": "current"},
            {
                "$set": {
                    "name": "current",
                    "routes": stored_trades,
                    "totals": trade_totals,
                    "prosperity_totals": prosperity_totals,
                    "money_costs": money_costs,
                    "money_transfers": money_transfers,
                    "debug": stored_debug,
                    "updated_at": datetime.datetime.utcnow(),
                }
            },
            upsert=True,
        )
        finished_at = datetime.datetime.utcnow()
        mongo.db.trade_tick_jobs.update_one(
            {"_id": job_result.inserted_id},
            {
                "$set": {
                    "status": "finished",
                    "finished_at": finished_at,
                    "duration_seconds": (finished_at - start_time).total_seconds(),
                    "trade_count": len(trades),
                    "province_count": len(trade_totals),
                    "requested_by": requested_by,
                }
            },
        )
        return {"status": "complete", "message": f"{len(trades)} routes updated."}
    except Exception as exc:
        logging.exception("Trade tick failed.")
        finished_at = datetime.datetime.utcnow()
        mongo.db.trade_tick_jobs.update_one(
            {"_id": job_result.inserted_id},
            {
                "$set": {
                    "status": "failed",
                    "finished_at": finished_at,
                    "duration_seconds": (finished_at - start_time).total_seconds(),
                    "error": str(exc),
                    "requested_by": requested_by,
                }
            },
        )
        return {"status": "failed", "message": "Trade tick failed."}

def run_tick_job(app, job_id, selected, requested_by=None):
    with app.app_context():
        start_time = datetime.datetime.utcnow()
        mongo.db.tick_jobs.update_one(
            {"_id": job_id},
            {"$set": {"status": "running", "started_at": start_time}},
        )
        order = [
            ("season", "Season Tick"),
            ("resource", "Resource Tick"),
            ("population", "Population Tick"),
            ("prosperity", "Prosperity Tick"),
            ("building", "Building Tick"),
            ("military", "Military Tick"),
            ("movement", "Movement Tick"),
            ("command", "Command Tick"),
            ("trade", "Trade Tick"),
            ("migration", "Migration Tick"),
        ]
        results = []
        try:
            for key, label in order:
                if key not in selected:
                    continue
                if key == "season":
                    outcome = run_season_tick()
                    results.append({
                        "label": label,
                        "status": "complete",
                        "message": (
                            f"{outcome.get('updated', 0)} provinces updated. "
                            f"Global temp offset: {outcome.get('temp_offset', 0):+.2f}\u00b0, "
                            f"trend: {outcome.get('trend', 0):+.4f}\u00b0/tick"
                        ),
                    })
                elif key == "resource":
                    outcome = run_resource_tick()
                    results.append({"label": label, "status": "complete", "message": f"{outcome.get('updated', 0)} provinces updated."})
                elif key == "population":
                    outcome = run_population_tick()
                    results.append({"label": label, "status": "complete", "message": f"{outcome.get('updated', 0)} provinces updated."})
                elif key == "prosperity":
                    outcome = run_prosperity_tick()
                    results.append({"label": label, "status": "complete", "message": f"{outcome.get('updated', 0)} provinces updated."})
                elif key == "building":
                    outcome = run_building_tick()
                    results.append(
                        {
                            "label": label,
                            "status": "complete",
                            "message": f"{outcome.get('completed', 0)} buildings finished in {outcome.get('updated', 0)} provinces.",
                        }
                    )
                elif key == "military":
                    outcome = run_unit_training_tick()
                    results.append(
                        {
                            "label": label,
                            "status": "complete",
                            "message": f"{outcome.get('completed', 0)} units finished training in {outcome.get('updated', 0)} provinces.",
                        }
                    )
                elif key == "movement":
                    outcome = run_unit_movement_tick()
                    results.append(
                        {
                            "label": label,
                            "status": "complete",
                            "message": f"{outcome.get('arrived', 0)} units arrived, {outcome.get('advanced', 0)} stacks advanced.",
                        }
                    )
                elif key == "command":
                    outcome = run_house_command_tick()
                    results.append(
                        {
                            "label": label,
                            "status": "complete",
                            "message": (
                                f"{outcome.get('processed', 0)} processed "
                                f"({outcome.get('completed', 0)} completed, {outcome.get('failed', 0)} failed)."
                            ),
                        }
                    )
                elif key == "trade":
                    outcome = run_trade_tick_sync(requested_by)
                    results.append({"label": label, "status": outcome.get("status", "complete"), "message": outcome.get("message", "")})
                elif key == "migration":
                    outcome = run_migration_tick()
                    results.append(
                        {
                            "label": label,
                            "status": "complete",
                            "message": f"{outcome.get('routes', 0)} routes updated.",
                        }
                    )
                mongo.db.tick_jobs.update_one(
                    {"_id": job_id},
                    {"$set": {"results": results, "updated_at": datetime.datetime.utcnow()}},
                )
            finished_at = datetime.datetime.utcnow()
            mongo.db.tick_jobs.update_one(
                {"_id": job_id},
                {
                    "$set": {
                        "status": "finished",
                        "finished_at": finished_at,
                        "duration_seconds": (finished_at - start_time).total_seconds(),
                        "requested_by": requested_by,
                        "results": results,
                    }
                },
            )
        except Exception as exc:
            logging.exception("Tick job failed.")
            finished_at = datetime.datetime.utcnow()
            mongo.db.tick_jobs.update_one(
                {"_id": job_id},
                {
                    "$set": {
                        "status": "failed",
                        "finished_at": finished_at,
                        "duration_seconds": (finished_at - start_time).total_seconds(),
                        "error": str(exc),
                        "requested_by": requested_by,
                        "results": results,
                    }
                },
            )

def format_tick_job(job):
    if not isinstance(job, dict):
        return {}
    formatted = job.copy()
    if formatted.get("_id"):
        formatted["_id"] = str(formatted["_id"])
    for key in ("created_at", "started_at", "finished_at", "updated_at"):
        if formatted.get(key):
            formatted[key] = formatted[key].strftime("%Y-%m-%d %H:%M:%S")
    formatted["result_count"] = len(formatted.get("results", []) or [])
    return formatted

@map_routes.route("/admin/ticks/pause", methods=["POST"])
def tick_toggle_pause():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    settings = mongo.db.global_modifiers.find_one({}) or {}
    new_state = not settings.get("game_paused", False)
    mongo.db.global_modifiers.update_one({}, {"$set": {"game_paused": new_state}}, upsert=True)
    flash(f"Game {'paused' if new_state else 'unpaused'}.")
    return redirect(url_for("map_routes.tick_manager"))


@map_routes.route("/admin/ticks/schedule", methods=["POST"])
def tick_update_schedule():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    try:
        hour = int(request.form.get("hour", 0))
        minute = int(request.form.get("minute", 0))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except ValueError:
        flash("Invalid time. Hour must be 0-23, minute 0-59.")
        return redirect(url_for("map_routes.tick_manager"))
    mongo.db.global_modifiers.update_one(
        {}, {"$set": {"auto_tick_hour": hour, "auto_tick_minute": minute}}, upsert=True
    )
    from scheduler import reschedule_tick
    reschedule_tick(hour, minute)
    flash(f"Daily auto tick rescheduled to {hour:02d}:{minute:02d} UTC.")
    return redirect(url_for("map_routes.tick_manager"))


@map_routes.route("/admin/ticks", methods=["GET", "POST"])
def tick_manager():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    job = None
    running_job = mongo.db.tick_jobs.find_one({"status": {"$in": ["queued", "running"]}})
    if request.method == "POST":
        if running_job:
            flash("A tick is already running. Please wait for it to finish.")
            return redirect(url_for("map_routes.tick_manager", job_id=str(running_job["_id"])))
        selected = request.form.getlist("ticks")
        job_doc = {
            "status": "queued",
            "created_at": datetime.datetime.utcnow(),
            "requested_by": g.user.get("id"),
            "selected": selected,
        }
        job_result = mongo.db.tick_jobs.insert_one(job_doc)
        app = current_app._get_current_object()
        thread = threading.Thread(
            target=run_tick_job,
            args=(app, job_result.inserted_id, set(selected), g.user.get("id")),
            daemon=True,
        )
        thread.start()
        return redirect(url_for("map_routes.tick_manager", job_id=str(job_result.inserted_id)))
    job_id = request.args.get("job_id")
    if job_id:
        try:
            job_obj_id = ObjectId(job_id)
        except Exception:
            job_obj_id = None
        if job_obj_id:
            job = format_tick_job(mongo.db.tick_jobs.find_one({"_id": job_obj_id}))
    elif running_job:
        return redirect(url_for("map_routes.tick_manager", job_id=str(running_job["_id"])))
    settings = mongo.db.global_modifiers.find_one({}) or {}
    game_paused = settings.get("game_paused", False)
    auto_tick_hour = settings.get("auto_tick_hour", 0)
    auto_tick_minute = settings.get("auto_tick_minute", 0)
    from scheduler import get_scheduler
    scheduler = get_scheduler()
    next_tick = None
    if scheduler:
        sched_job = scheduler.get_job("daily_tick")
        if sched_job and sched_job.next_run_time:
            next_tick = sched_job.next_run_time.strftime("%Y-%m-%d %H:%M UTC")
    return render_template(
        "tick_manager.html",
        job=job,
        game_paused=game_paused,
        auto_tick_hour=auto_tick_hour,
        auto_tick_minute=auto_tick_minute,
        next_tick=next_tick,
    )

@map_routes.route("/admin/ticks/status/<job_id>")
def tick_manager_status(job_id):
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    try:
        job_obj_id = ObjectId(job_id)
    except Exception:
        abort(404)
    job = mongo.db.tick_jobs.find_one({"_id": job_obj_id}) or {}
    return jsonify(format_tick_job(job))

@map_routes.route("/admin/ticks/kill", methods=["POST"])
def tick_kill_running():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    running_job = mongo.db.tick_jobs.find_one({"status": {"$in": ["queued", "running"]}})
    if not running_job:
        flash("No running tick job found.")
        return redirect(url_for("map_routes.tick_manager"))
    now = datetime.datetime.utcnow()
    mongo.db.tick_jobs.update_one(
        {"_id": running_job["_id"]},
        {
            "$set": {
                "status": "failed",
                "finished_at": now,
                "duration_seconds": (now - running_job.get("created_at", now)).total_seconds(),
                "error": "Tick job manually stopped by admin.",
                "updated_at": now,
            }
        },
    )
    flash("Tick job marked failed.")
    return redirect(url_for("map_routes.tick_manager", job_id=str(running_job["_id"])))

@map_routes.route("/admin/ticks/log")
def tick_log():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    jobs = list(mongo.db.tick_jobs.find({}).sort("created_at", -1).limit(25))
    jobs = [format_tick_job(job) for job in jobs]
    return render_template("tick_log.html", jobs=jobs)

@map_routes.route("/admin/provinces/reset-population-prosperity", methods=["GET", "POST"])
def reset_population_prosperity():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    if request.method == "POST":
        result = mongo.db.province_details.update_many(
            {"is_sea": {"$ne": True}},
            {
                "$set": {
                    "population": 2000,
                    "population_change": 0,
                    "prosperity": 0,
                    "prosperity_gain_per_tick": 0,
                    "stockpiles": {"Food": 100, "Wood": 100, "Stone": 100, "Mounts": 100},
                }
            },
        )
        trade_outcome = run_trade_tick_sync(g.user.get("id"))
        migration_outcome = run_migration_tick()
        flash(
            "Reset population, prosperity, and stockpiles for "
            f"{result.modified_count} land provinces. "
            f"Trade tick: {trade_outcome.get('message', '')} "
            f"Migration tick: {migration_outcome.get('routes', 0)} routes updated."
        )
        return redirect(url_for("map_routes.tick_manager"))
    return render_template("reset_population_prosperity.html")


@map_routes.route("/admin/commands/tick", methods=["GET", "POST"])
def tick_house_commands():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    results = run_house_command_tick()
    flash(
        "Command tick complete: "
        f"{results.get('processed', 0)} processed "
        f"({results.get('completed', 0)} completed, {results.get('failed', 0)} failed)."
    )
    return redirect(request.referrer or url_for("map_routes.admin_commands"))

@map_routes.route("/api/province-details")
def province_details_api():
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    map_provinces = [p for p in map_doc.get("provinces", []) if isinstance(p, dict)]
    details_docs = {doc.get("id"): doc for doc in mongo.db.province_details.find({}, {"_id": 0}) if doc.get("id")}
    house_map = {
        house.get("name"): house
        for house in mongo.db.houses.find({}, {"_id": 0, "name": 1, "color": 1, "crest_url": 1, "crest_key": 1})
        if house.get("name")
    }
    items = []
    if map_provinces:
        for province in map_provinces:
            pid = province.get("id")
            if not pid:
                continue
            defaults = default_province_details(pid, province.get("name", pid))
            merged = defaults.copy()
            merged.update(details_docs.get(pid, {}))
            merged["terrain"] = describe_terrain(
                merged.get("base_temperature", defaults.get("base_temperature", 50)),
                merged.get("vegetation", defaults.get("vegetation", 50)),
                merged.get("rockiness", defaults.get("rockiness", 50)),
                merged.get("is_sea", defaults.get("is_sea", False)),
            )
            house = house_map.get(merged.get("house"))
            if house:
                merged["house_color"] = house.get("color")
                merged["house_crest_url"] = get_house_crest_url(house)
            items.append(merged)
    else:
        for item in details_docs.values():
            item["terrain"] = describe_terrain(
                item.get("base_temperature", 50),
                item.get("vegetation", 50),
                item.get("rockiness", 50),
                item.get("is_sea", False),
            )
            items.append(item)
    return jsonify({"items": items})

@map_routes.route("/province/<province_id>/edit", methods=["GET", "POST"])
def province_edit(province_id):
    if not g.user or not g.user.get("is_admin"):
        abort(403)

    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    provinces = {p.get("id"): p for p in map_doc.get("provinces", []) if isinstance(p, dict)}
    province = provinces.get(province_id) or {"id": province_id, "name": province_id}
    details = mongo.db.province_details.find_one({"id": province_id}) or {}
    defaults = default_province_details(province_id, province.get("name", province_id))

    def get_number(value, fallback=0):
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback

    houses = list(mongo.db.houses.find({}, {"_id": 0}).sort("name", ASCENDING))
    house_names = [house.get("name", "") for house in houses if house.get("name")]
    current_house = details.get("house", defaults.get("house", "Unassigned"))
    if current_house and current_house not in house_names and current_house != "Unassigned":
        house_names.append(current_house)
        house_names.sort()

    if request.method == "POST":
        name = request.form.get("name", "").strip() or province.get("name", province_id)
        house = request.form.get("house", "").strip() or defaults.get("house", "Unassigned")
        political_control = request.form.get("political_control", "").strip() or defaults.get("political_control", "Neutral")
        tax_rate = parse_tax_rate(request.form.get("tax_rate", "").strip() or defaults.get("tax_rate", 50))
        base_temperature = get_int(request.form.get("base_temperature"), defaults.get("base_temperature", 50))
        base_temperature = max(0, min(100, base_temperature))
        base_food_richness = int(round(get_number(details.get("base_food_richness"), defaults.get("base_food_richness", 0))))
        base_mounts_richness = int(round(get_number(details.get("base_mounts_richness"), defaults.get("base_mounts_richness", 0))))
        is_sea = request.form.get("is_sea") == "on"
        vegetation = get_int(request.form.get("vegetation"), defaults.get("vegetation", 50))
        vegetation = max(0, min(100, vegetation))
        rockiness = get_int(request.form.get("rockiness"), defaults.get("rockiness", 50))
        rockiness = max(0, min(100, rockiness))
        if is_sea:
            vegetation = 0
            rockiness = 0
        population = int(round(get_number(request.form.get("population"))))
        prosperity = get_number(request.form.get("prosperity"))

        resource_names = [item.strip() for item in request.form.getlist("resource_name") if item.strip()]
        richness_vals = request.form.getlist("richness")
        stockpiles_vals = request.form.getlist("stockpiles")

        def build_metric(values):
            metric = {}
            for idx, resource in enumerate(resource_names):
                if idx >= len(values):
                    break
                metric[resource] = int(round(get_number(values[idx])))
            return metric

        def build_metric_from_existing(source):
            metric = {}
            source = source if isinstance(source, dict) else {}
            for resource in resource_names:
                metric[resource] = get_number(source.get(resource))
            return metric

        building_names = request.form.getlist("building_name")
        building_statuses = request.form.getlist("building_status")
        buildings_state = []
        for idx, building_name in enumerate(building_names):
            building_name = building_name.strip()
            if not building_name:
                continue
            status = building_statuses[idx] if idx < len(building_statuses) else "finished"
            if status not in ("construction", "upgrading", "finished"):
                status = "finished"
            buildings_state.append({"name": building_name, "status": status})
        unit_stationed_ids = request.form.getlist("unit_stationed_id")
        unit_stationed_counts = request.form.getlist("unit_stationed_count")
        units_dict = {}
        for idx, uid in enumerate(unit_stationed_ids):
            uid = uid.strip()
            if not uid:
                continue
            count = get_int(unit_stationed_counts[idx] if idx < len(unit_stationed_counts) else 0, 0)
            if count > 0:
                units_dict[uid] = units_dict.get(uid, 0) + count

        unit_training_ids = request.form.getlist("unit_training_id")
        unit_training_counts = request.form.getlist("unit_training_count")
        unit_training_ticks_list = request.form.getlist("unit_training_ticks")
        units_state_list = []
        for idx, uid in enumerate(unit_training_ids):
            uid = uid.strip()
            if not uid:
                continue
            count = get_int(unit_training_counts[idx] if idx < len(unit_training_counts) else 1, 1)
            ticks = get_int(unit_training_ticks_list[idx] if idx < len(unit_training_ticks_list) else 0, 0)
            if count > 0:
                units_state_list.append({"unit_id": uid, "count": count, "remaining_ticks": max(0, ticks)})

        richness_map = build_metric(richness_vals)
        if "Food" in richness_map:
            base_food_richness = int(round(richness_map.get("Food", base_food_richness)))
        if "Mounts" in richness_map:
            base_mounts_richness = int(round(richness_map.get("Mounts", base_mounts_richness)))
        if is_sea:
            base_mounts_richness = 0

        payload = {
            "id": province_id,
            "name": name,
            "house": house,
            "political_control": political_control,
            "tax_rate": tax_rate,
            "base_temperature": base_temperature,
            "base_food_richness": base_food_richness,
            "base_mounts_richness": base_mounts_richness,
            "is_sea": is_sea,
            "vegetation": vegetation,
            "rockiness": rockiness,
            "population": population,
            "prosperity": prosperity,
            "resources": resource_names,
            "richness": richness_map,
            "production": build_metric_from_existing(details.get("production")),
            "consumption": build_metric_from_existing(details.get("consumption")),
            "local_net_production": build_metric_from_existing(details.get("local_net_production")),
            "trade": build_metric_from_existing(details.get("trade")),
            "total_net_production": build_metric_from_existing(details.get("total_net_production")),
            "stockpiles": build_metric(stockpiles_vals),
            "buildings_state": buildings_state,
            "buildings": [item["name"] for item in buildings_state],
            "units": units_dict,
            "units_state": units_state_list,
        }

        mongo.db.province_details.update_one({"id": province_id}, {"$set": payload}, upsert=True)

        map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
        provinces = map_doc.get("provinces", [])
        if isinstance(provinces, list):
            updated = []
            changed = False
            for item in provinces:
                if not isinstance(item, dict):
                    updated.append(item)
                    continue
                if item.get("id") == province_id and item.get("name") != name:
                    copy_item = item.copy()
                    copy_item["name"] = name
                    updated.append(copy_item)
                    changed = True
                else:
                    updated.append(item)
            if changed:
                mongo.db.map_data.update_one({"name": "map"}, {"$set": {"provinces": updated}})

        return redirect(url_for("map_routes.province_detail", province_id=province_id))

    building_effects = calculate_building_effects(details)
    resource_flows = calculate_resource_flows(details, building_effects)

    resource_names = details.get("resources") if isinstance(details.get("resources"), list) else defaults.get("resources", [])
    resource_names = list(resource_names) + ["", "", ""]
    richness_map = details.get("richness") if isinstance(details.get("richness"), dict) else {}
    production_map = resource_flows.get("production", {})
    consumption_map = resource_flows.get("consumption", {})
    local_net_map = resource_flows.get("local_net_production", {})
    trade_map = resource_flows.get("trade", {})
    total_net_map = resource_flows.get("total_net_production", {})
    trade_doc = mongo.db.trade_routes.find_one({"name": "current"}) or {}
    trade_totals = trade_doc.get("totals", {})
    if isinstance(trade_totals, dict) and province_id in trade_totals:
        province_trade = trade_totals.get(province_id, {})
        if isinstance(province_trade, dict):
            trade_map = {**trade_map, **province_trade}
            total_net_map = total_net_map.copy()
            for resource, delta in province_trade.items():
                try:
                    delta_val = float(delta)
                except (TypeError, ValueError):
                    delta_val = 0
                total_net_map[resource] = total_net_map.get(resource, 0) + delta_val
    stockpiles_map = details.get("stockpiles") if isinstance(details.get("stockpiles"), dict) else {}

    resources = []
    for name in resource_names:
        stock_val = stockpiles_map.get(name)
        net_val = total_net_map.get(name)
        resources.append(
            {
                "name": name,
                "richness": int(round(richness_map.get(name, 0))),
                "production": int(round(production_map.get(name, 0))),
                "consumption": int(round(consumption_map.get(name, 0))),
                "local_net_production": int(round(local_net_map.get(name, 0))),
                "trade": int(round(trade_map.get(name, 0))),
                "total_net_production": int(round(total_net_map.get(name, 0))),
                "stockpiles": int(round(stockpiles_map.get(name, 0))),
                "net_class": net_change_class(net_val, stock_val),
            }
        )

    buildings_catalog = load_buildings()
    building_names = sorted({b.get("name") for b in buildings_catalog if isinstance(b, dict) and b.get("name")})
    building_rows = building_effects.get("states", [])
    for _ in range(5):
        building_rows.append({"name": "", "status": "finished"})

    edit_type_order = {"infantry": 0, "cavalry": 1, "ranged": 2, "support": 3}
    all_unit_defs_edit = load_all_units()
    unit_catalog_edit = sorted(
        all_unit_defs_edit.values(),
        key=lambda u: (edit_type_order.get(u.get("unit_type"), 99), u.get("name", ""))
    )
    units_stationed_edit = details.get("units") if isinstance(details.get("units"), dict) else {}
    unit_rows = [{"id": uid, "count": count} for uid, count in units_stationed_edit.items()]
    for _ in range(3):
        unit_rows.append({"id": "", "count": ""})
    units_state_edit = details.get("units_state") if isinstance(details.get("units_state"), list) else []
    unit_training_rows = list(units_state_edit)
    for _ in range(2):
        unit_training_rows.append({"unit_id": "", "count": "", "remaining_ticks": ""})

    return render_template(
        "province_edit.html",
        province_id=province_id,
        province_name=details.get("name") or province.get("name") or province_id,
        house=current_house,
        political_control=details.get("political_control", defaults.get("political_control", "Neutral")),
        tax_rate=parse_tax_rate(details.get("tax_rate", defaults.get("tax_rate", 50))),
        base_temperature=details.get("base_temperature", defaults.get("base_temperature", 50)),
        base_food_richness=details.get("base_food_richness", details.get("richness", {}).get("Food", defaults.get("base_food_richness", 0))),
        base_mounts_richness=details.get("base_mounts_richness", details.get("richness", {}).get("Mounts", defaults.get("base_mounts_richness", 0))),
        is_sea=details.get("is_sea", defaults.get("is_sea", False)),
        vegetation=details.get("vegetation", defaults.get("vegetation", 50)),
        rockiness=details.get("rockiness", defaults.get("rockiness", 50)),
        houses=house_names,
        population=details.get("population", defaults.get("population", 0)),
        prosperity=details.get("prosperity", defaults.get("prosperity", 0)),
        resources=resources,
        building_rows=building_rows,
        building_options=building_names,
        unit_rows=unit_rows,
        unit_training_rows=unit_training_rows,
        unit_catalog=unit_catalog_edit,
    )

@map_routes.route("/houses")
def houses_list():
    houses = list(mongo.db.houses.find({}, {"_id": 0}).sort("name", ASCENDING))
    return render_template("houses_list.html", houses=houses)

@map_routes.route("/houses/<house_id>")
def house_detail(house_id):
    house = mongo.db.houses.find_one({"id": house_id}, {"_id": 0})
    if not house:
        abort(404)
    house["crest_display_url"] = get_house_crest_url(house)
    overlord = None
    if house.get("overlord_id"):
        overlord = mongo.db.houses.find_one({"id": house.get("overlord_id")}, {"_id": 0})
    owner = None
    if house.get("owner_id"):
        owner = mongo.db.players.find_one({"id": house.get("owner_id")}, {"_id": 0})
    capital = None
    if house.get("capital_province_id"):
        map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
        capital = next(
            (p for p in map_doc.get("provinces", []) if p.get("id") == house.get("capital_province_id")),
            None,
        )
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    map_names = {p.get("id"): p.get("name") for p in map_doc.get("provinces", []) if isinstance(p, dict)}
    defaults = load_schema_defaults()
    trade_doc = mongo.db.trade_routes.find_one({"name": "current"}) or {}
    trade_totals = trade_doc.get("totals", {})
    provinces = []
    for details in mongo.db.province_details.find({"house": house.get("name", "")}, {"_id": 0}):
        pid = details.get("id")
        if not pid:
            continue
        province_name = details.get("name") or map_names.get(pid) or pid
        building_effects = calculate_building_effects(details)
        resource_flows = calculate_resource_flows(details, building_effects)
        richness_map = details.get("richness") if isinstance(details.get("richness"), dict) else {}
        stockpiles_map = details.get("stockpiles") if isinstance(details.get("stockpiles"), dict) else {}
        resource_names = details.get("resources") if isinstance(details.get("resources"), list) else defaults.get("resources", [])
        calculated = calculate_food_mounts_richness(details)
        trade_for_province = trade_totals.get(pid, {}) if isinstance(trade_totals, dict) else {}
        resources = []
        for name in resource_names:
            if name == "Food":
                if "Food" in richness_map or "base_food_richness" in details:
                    richness_val = int(round(calculated.get("food", richness_map.get(name, 0))))
                else:
                    richness_val = "-"
            elif name == "Mounts":
                if "Mounts" in richness_map or "base_mounts_richness" in details:
                    richness_val = int(round(calculated.get("mounts", richness_map.get(name, 0))))
                else:
                    richness_val = "-"
            else:
                if name in richness_map:
                    richness_val = int(round(richness_map.get(name, 0)))
                else:
                    richness_val = "-"
            stock_val = stockpiles_map.get(name)
            net_val = resource_flows.get("total_net_production", {}).get(name, 0)
            if isinstance(trade_for_province, dict):
                try:
                    trade_delta = float(trade_for_province.get(name, 0) or 0)
                except (TypeError, ValueError):
                    trade_delta = 0
                net_val += trade_delta
            resources.append(
                {
                    "name": name,
                    "richness": richness_val,
                    "net": int(round(net_val)),
                    "stockpiles": int(round(stock_val or 0)),
                    "net_class": net_change_class(net_val, stock_val),
                }
            )
        provinces.append({"id": pid, "name": province_name, "resources": resources})
    provinces.sort(key=lambda item: item.get("name", item.get("id", "")))
    subjects = list(mongo.db.houses.find({"overlord_id": house.get("id")}, {"_id": 0, "id": 1, "name": 1}))
    subjects.sort(key=lambda item: item.get("name", item.get("id", "")))

    # Build relations display: all other houses with their relation to this house
    all_other_houses = list(mongo.db.houses.find(
        {"id": {"$ne": house.get("id")}}, {"_id": 0, "id": 1, "name": 1, "overlord_id": 1}
    ))
    house_relations_display = []
    for other in all_other_houses:
        rel = get_house_relation(house.get("name", ""), other.get("name", ""))
        house_relations_display.append({
            "id": other.get("id"),
            "name": other.get("name"),
            "relation": rel,
        })
    house_relations_display.sort(key=lambda r: (r["relation"], r["name"]))

    # Determine what diplomacy actions the logged-in user can take
    viewer_house = None
    can_do_diplomacy = False
    if g.user:
        viewer_house = mongo.db.houses.find_one({"owner_id": g.user.get("id")}, {"_id": 0, "id": 1, "name": 1}) or {}
        can_do_diplomacy = bool(viewer_house.get("id") and viewer_house.get("id") != house.get("id"))
    viewer_relation = None
    if viewer_house and viewer_house.get("name"):
        viewer_relation = get_house_relation(viewer_house["name"], house.get("name", ""))

    return render_template(
        "house_detail.html",
        house=house,
        provinces=provinces,
        capital=capital,
        overlord=overlord,
        subjects=subjects,
        owner=owner,
        house_relations=house_relations_display,
        viewer_house=viewer_house,
        viewer_relation=viewer_relation,
        can_do_diplomacy=can_do_diplomacy,
    )

@map_routes.route("/houses/new", methods=["GET", "POST"])
def house_new():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            return render_template("house_new.html", error="House name is required.")
        house_id = slugify(name)
        color = request.form.get("color", "").strip() or "#777777"
        crest_result = save_house_crest(request.files.get("crest"), house_id)
        crest_url = crest_result.get("url") if crest_result else None
        crest_key = crest_result.get("key") if crest_result else None
        mongo.db.houses.update_one(
            {"id": house_id},
            {
                "$set": {
                    "id": house_id,
                    "name": name,
                    "description": request.form.get("description", "").strip(),
                    "color": color,
                    "crest_url": crest_url,
                    "crest_key": crest_key,
                    "treasury": 0,
                    "overlord_id": None,
                    "owner_id": None,
                }
            },
            upsert=True,
        )
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    return render_template("house_new.html")

@map_routes.route("/houses/<house_id>/edit", methods=["GET", "POST"])
def house_edit(house_id):
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    house = mongo.db.houses.find_one({"id": house_id}, {"_id": 0})
    if not house:
        abort(404)
    if request.method == "POST":
        description = request.form.get("description", "").strip()
        color = request.form.get("color", "").strip() or house.get("color", "#777777")
        crest_result = save_house_crest(request.files.get("crest"), house_id)
        crest_url = crest_result.get("url") if crest_result else house.get("crest_url")
        crest_key = crest_result.get("key") if crest_result else house.get("crest_key")
        capital_id = request.form.get("capital_province_id", "").strip() or None
        overlord_id = request.form.get("overlord_id", "").strip() or None
        if overlord_id == house_id:
            overlord_id = None
        owner_id = request.form.get("owner_id", "").strip() or None
        mongo.db.houses.update_one(
            {"id": house_id},
            {
                "$set": {
                    "description": description,
                    "color": color,
                    "crest_url": crest_url,
                    "crest_key": crest_key,
                    "capital_province_id": capital_id,
                    "overlord_id": overlord_id,
                    "owner_id": owner_id,
                }
            },
        )
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    controlled = list(mongo.db.province_details.find({"house": house.get("name", "")}, {"_id": 0, "id": 1, "name": 1}))
    controlled.sort(key=lambda item: item.get("name", item.get("id", "")))
    houses = list(mongo.db.houses.find({}, {"_id": 0, "id": 1, "name": 1}))
    houses = [item for item in houses if item.get("id") and item.get("id") != house_id]
    houses.sort(key=lambda item: item.get("name", item.get("id", "")))
    players = list(mongo.db.players.find({}, {"_id": 0, "id": 1, "name": 1}))
    players.sort(key=lambda item: item.get("name", item.get("id", "")))
    house["crest_display_url"] = get_house_crest_url(house)
    return render_template("house_edit.html", house=house, controlled_provinces=controlled, houses=houses, players=players)


# ---------------------------------------------------------------------------
# Diplomacy routes
# ---------------------------------------------------------------------------

def _get_user_house():
    """Return the house document owned by the current user, or None."""
    if not g.user:
        return None
    return mongo.db.houses.find_one({"owner_id": g.user.get("id")}, {"_id": 0})


def _set_relation(house_name, target_name, relation):
    """Upsert a house_relations document (house → target_house).
    For symmetry, war and peace are mirrored; ally is stored once (both directions checked by get_house_relation)."""
    mongo.db.house_relations.update_one(
        {"house": house_name, "target_house": target_name},
        {"$set": {"house": house_name, "target_house": target_name, "relation": relation,
                  "updated_at": datetime.datetime.utcnow()}},
        upsert=True,
    )
    # Mirror the other direction so get_house_relation finds it from both sides
    mongo.db.house_relations.update_one(
        {"house": target_name, "target_house": house_name},
        {"$set": {"house": target_name, "target_house": house_name, "relation": relation,
                  "updated_at": datetime.datetime.utcnow()}},
        upsert=True,
    )


@map_routes.route("/houses/<house_id>/declare-war", methods=["POST"])
def house_declare_war(house_id):
    if not g.user:
        abort(403)
    user_house = _get_user_house()
    if not user_house:
        flash("You do not own a house.")
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    if user_house.get("id") == house_id:
        flash("You cannot declare war on yourself.")
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    target_house = mongo.db.houses.find_one({"id": house_id}, {"_id": 0})
    if not target_house:
        abort(404)
    _set_relation(user_house["name"], target_house["name"], "war")
    flash(f"War declared on House {target_house['name']}.")
    return redirect(url_for("map_routes.house_detail", house_id=house_id))


@map_routes.route("/houses/<house_id>/offer-peace", methods=["POST"])
def house_offer_peace(house_id):
    if not g.user:
        abort(403)
    user_house = _get_user_house()
    if not user_house:
        flash("You do not own a house.")
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    if user_house.get("id") == house_id:
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    target_house = mongo.db.houses.find_one({"id": house_id}, {"_id": 0})
    if not target_house:
        abort(404)
    _set_relation(user_house["name"], target_house["name"], "neutral")
    flash(f"Peace offered to House {target_house['name']}. Relations set to neutral.")
    return redirect(url_for("map_routes.house_detail", house_id=house_id))


@map_routes.route("/houses/<house_id>/offer-alliance", methods=["POST"])
def house_offer_alliance(house_id):
    if not g.user:
        abort(403)
    user_house = _get_user_house()
    if not user_house:
        flash("You do not own a house.")
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    if user_house.get("id") == house_id:
        flash("You cannot ally with yourself.")
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    target_house = mongo.db.houses.find_one({"id": house_id}, {"_id": 0})
    if not target_house:
        abort(404)
    # Check if the other side has already offered alliance; if so, confirm it
    existing = mongo.db.house_relations.find_one({
        "house": target_house["name"], "target_house": user_house["name"], "relation": "ally_proposed"
    })
    if existing:
        _set_relation(user_house["name"], target_house["name"], "ally")
        flash(f"Alliance with House {target_house['name']} confirmed.")
    else:
        mongo.db.house_relations.update_one(
            {"house": user_house["name"], "target_house": target_house["name"]},
            {"$set": {"house": user_house["name"], "target_house": target_house["name"],
                      "relation": "ally_proposed", "updated_at": datetime.datetime.utcnow()}},
            upsert=True,
        )
        flash(f"Alliance proposal sent to House {target_house['name']}. Awaiting their acceptance.")
    return redirect(url_for("map_routes.house_detail", house_id=house_id))


@map_routes.route("/houses/<house_id>/break-alliance", methods=["POST"])
def house_break_alliance(house_id):
    if not g.user:
        abort(403)
    user_house = _get_user_house()
    if not user_house:
        flash("You do not own a house.")
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    target_house = mongo.db.houses.find_one({"id": house_id}, {"_id": 0})
    if not target_house:
        abort(404)
    _set_relation(user_house["name"], target_house["name"], "neutral")
    flash(f"Alliance with House {target_house['name']} dissolved. Relations set to neutral.")
    return redirect(url_for("map_routes.house_detail", house_id=house_id))


@map_routes.route("/province/<province_id>/reset-temperature", methods=["POST"])
def province_reset_temperature(province_id):
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    vertices = {v.get("id"): v for v in map_doc.get("vertices", []) if isinstance(v, dict) and v.get("id")}
    edges = {e.get("id"): e for e in map_doc.get("edges", []) if isinstance(e, dict) and e.get("id")}
    provinces = {p.get("id"): p for p in map_doc.get("provinces", []) if isinstance(p, dict)}
    province = provinces.get(province_id)
    if not province:
        abort(404)
    avg_y = province_average_y(province, vertices, edges)
    if avg_y is None:
        flash("Could not calculate temperature: no vertex data.")
        return redirect(url_for("map_routes.province_detail", province_id=province_id))
    avg_y = clamp(avg_y, 0, 1)
    base_temp = int(round(10 + (60 - 10) * avg_y))
    mongo.db.province_details.update_one(
        {"id": province_id},
        {"$set": {"base_temperature": base_temp, "temperature": base_temp}},
        upsert=True,
    )
    flash(f"Temperature reset to {base_temp}.")
    return redirect(url_for("map_routes.province_detail", province_id=province_id))


@map_routes.route("/province/<province_id>/reset-richness", methods=["POST"])
def province_reset_richness(province_id):
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    defaults = load_schema_defaults()
    excluded = {"Metal", "Tools"}
    rules = load_richness_rules()
    if not rules.get("resources"):
        resource_list = defaults.get("resources", [])
        if not isinstance(resource_list, list):
            resource_list = []
        rules["resources"] = [res for res in resource_list if res not in excluded]
    details = mongo.db.province_details.find_one({"id": province_id}) or {}
    if not details:
        abort(404)
    merged = defaults.copy()
    merged.update(details)
    rng = random.Random()
    richness = generate_richness_for_province(merged, rules, rng)
    if details.get("richness") and isinstance(details.get("richness"), dict) and not merged.get("is_sea"):
        for keep in excluded:
            if keep in details["richness"]:
                richness[keep] = details["richness"][keep]
    base_food_richness = int(round(richness.get("Food", merged.get("base_food_richness", 0))))
    base_mounts_richness = 0 if merged.get("is_sea") else int(
        round(richness.get("Mounts", merged.get("base_mounts_richness", 0)))
    )
    mongo.db.province_details.update_one(
        {"id": province_id},
        {
            "$set": {
                "richness": richness,
                "base_food_richness": base_food_richness,
                "base_mounts_richness": base_mounts_richness,
            }
        },
        upsert=True,
    )
    flash("Richness reset.")
    return redirect(url_for("map_routes.province_detail", province_id=province_id))


@map_routes.route("/admin/provinces/assign-temperature", methods=["GET", "POST"])
def assign_province_temperatures():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    vertices = {v.get("id"): v for v in map_doc.get("vertices", []) if isinstance(v, dict) and v.get("id")}
    edges = {e.get("id"): e for e in map_doc.get("edges", []) if isinstance(e, dict) and e.get("id")}
    provinces = [p for p in map_doc.get("provinces", []) if isinstance(p, dict)]
    updates = 0
    for province in provinces:
        pid = province.get("id")
        if not pid:
            continue
        avg_y = province_average_y(province, vertices, edges)
        if avg_y is None:
            continue
        avg_y = clamp(avg_y, 0, 1)
        base_temp = 10 + (60 - 10) * avg_y
        base_temp = int(round(base_temp))
        mongo.db.province_details.update_one(
            {"id": pid},
            {"$set": {"base_temperature": base_temp, "temperature": base_temp}},
            upsert=True,
        )
        updates += 1
    return jsonify({"updated": updates})

@map_routes.route("/buildings")
def buildings_list():
    buildings = load_buildings()
    return render_template("buildings_list.html", buildings=buildings)

@map_routes.route("/units")
def units_list():
    all_unit_defs = load_all_units()
    units = []
    for unit_def in sorted(all_unit_defs.values(), key=lambda u: (u.get("unit_type", ""), u.get("name", ""))):
        unit_size = unit_def.get("unit_size", 1) or 1
        upkeep_per_100 = {
            k: round(float(v) / unit_size * 100, 1)
            for k, v in unit_def.get("upkeep", {}).items()
        }
        training_cost = unit_def.get("training_cost", {})
        units.append({
            "id": unit_def.get("id"),
            "name": unit_def.get("name"),
            "description": unit_def.get("description", ""),
            "unit_type": unit_def.get("unit_type"),
            "weapon": unit_def.get("weapon"),
            "target_enemy_type": unit_def.get("target_enemy_type"),
            "unit_size": unit_size,
            "hp_per_unit": unit_def.get("hp_per_unit"),
            "damage_per_unit": unit_def.get("damage_per_unit"),
            "training_time_ticks": unit_def.get("training_time_ticks"),
            "training_cost": training_cost,
            "upkeep_per_100": upkeep_per_100,
        })
    return render_template("units_list.html", units=units)

@map_routes.route("/admin/provinces/assign-richness", methods=["GET", "POST"])
def assign_province_richness():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    provinces = [p for p in map_doc.get("provinces", []) if isinstance(p, dict)]
    defaults = load_schema_defaults()
    excluded = {"Metal", "Tools"}
    rules = load_richness_rules()
    if not rules.get("resources"):
        resource_list = defaults.get("resources", [])
        if not isinstance(resource_list, list):
            resource_list = []
        rules["resources"] = [res for res in resource_list if res not in excluded]
    rng = random.Random()
    updates = 0
    for province in provinces:
        pid = province.get("id")
        if not pid:
            continue
        details = mongo.db.province_details.find_one({"id": pid}) or {}
        merged = defaults.copy()
        merged.update(details)
        richness = generate_richness_for_province(merged, rules, rng)
        if details.get("richness") and isinstance(details.get("richness"), dict) and not merged.get("is_sea"):
            for keep in excluded:
                if keep in details["richness"]:
                    richness[keep] = details["richness"][keep]
        base_food_richness = int(round(richness.get("Food", merged.get("base_food_richness", 0))))
        base_mounts_richness = 0 if merged.get("is_sea") else int(
            round(richness.get("Mounts", merged.get("base_mounts_richness", 0)))
        )
        mongo.db.province_details.update_one(
            {"id": pid},
            {
                "$set": {
                    "richness": richness,
                    "base_food_richness": base_food_richness,
                    "base_mounts_richness": base_mounts_richness,
                }
            },
            upsert=True,
        )
        updates += 1
    return jsonify({"updated": updates})

@map_routes.route("/admin/provinces/tick-resources", methods=["GET", "POST"])
def tick_province_resources():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    outcome = run_resource_tick()
    flash(
        f"Resource tick complete: {outcome.get('updated', 0)} provinces updated."
    )
    return redirect(request.referrer or url_for("map_routes.map_viewer"))

def calculate_trade_routes(map_doc, provinces):
    defaults = load_schema_defaults()
    rules = load_trade_rules()
    prices_doc = load_trade_prices()
    base_prices = prices_doc.get("prices", {}) if isinstance(prices_doc, dict) else {}
    resources = defaults.get("resources", [])
    if not isinstance(resources, list):
        resources = []

    dist_exp = float(rules.get("dist_exp", 2))
    dist_floor = float(rules.get("dist_floor", 1))
    net_price_slope = float(rules.get("net_price_slope", 0.05))
    stockpile_price_slope = float(rules.get("stockpile_price_slope", 0.02))
    min_price = float(rules.get("min_price", 1))
    max_price = float(rules.get("max_price", 1000))
    stockpile_demand_multiplier = float(rules.get("stockpile_demand_multiplier", 3))
    mounts_cost_per_unit = float(rules.get("mounts_cost_per_unit", 0.1))
    money_cost_per_unit = float(rules.get("money_cost_per_unit", 1))
    mounts_trade_money_cost_per_unit = float(rules.get("mounts_trade_money_cost_per_unit", 0.05))
    trade_chunk_pct = float(rules.get("trade_chunk_pct", 0.05))
    min_trade_amount = int(round(float(rules.get("min_trade_amount", 1))))
    min_net_improvement = float(rules.get("min_net_improvement", 0.01))
    trade_max_iterations = int(round(float(rules.get("max_trade_iterations", 1_000_000))))
    store_trade_deals = str(rules.get("store_trade_deals", "false")).lower() in ("1", "true", "yes")
    max_trade_routes_store = int(round(float(rules.get("max_trade_routes_store", 5000))))
    max_trade_debug_stops = int(round(float(rules.get("max_trade_debug_stops", 50))))
    prosperity_price_multiplier = float(rules.get("prosperity_price_multiplier", 0.001))
    siphon_max = float(rules.get("siphon_max", 0.7))
    siphon_log_scale = float(rules.get("siphon_log_scale", 1))

    sea_map = {p.get("id"): p.get("is_sea", False) for p in provinces if p.get("id")}
    adjacency = build_province_adjacency(map_doc)
    distance_map = build_weighted_distances(adjacency, sea_map)

    local_net_by_province = {}
    stockpiles_by_province = {}
    for details in provinces:
        pid = details.get("id")
        if not pid:
            continue
        building_effects = calculate_building_effects(details)
        resource_flows = calculate_resource_flows(details, building_effects)
        local_net_by_province[pid] = resource_flows.get("local_net_production", {})
        stockpiles_by_province[pid] = details.get("stockpiles") if isinstance(details.get("stockpiles"), dict) else {}

    trades = []
    trade_totals = {}
    prosperity_totals = {}
    money_costs = {}
    money_transfers = {}
    player_trade_totals = build_player_trade_totals()
    debug = {
        "iterations": 0,
        "trades": 0,
        "stops": [],
        "max_buyer_price": None,
        "min_seller_price": None,
        "max_shipping_cost": 0,
        "resources": {},
        "layers": [],
    }

    def get_base_price(resource):
        return float(base_prices.get(resource, 10))

    def compute_local_price(pid, resource, local_net, stockpile):
        base_price = get_base_price(resource)
        price = base_price - (local_net * net_price_slope) - (stockpile * stockpile_price_slope)
        return clamp(price, min_price, max_price)

    resource_order = [res for res in resources if res != "Mounts"] + (["Mounts"] if "Mounts" in resources else [])

    def run_layer(layer_name, province_ids):
        layer_stats = {"name": layer_name, "resources": {}}
        for resource in resource_order:
            iter_count = 0
            max_iterations = max(1, trade_max_iterations)
            debug["resources"].setdefault(
                resource,
                {
                    "iterations": 0,
                    "trades": 0,
                    "stop_reason": None,
                    "max_buyer_price": None,
                    "min_seller_price": None,
                    "max_shipping_cost": 0,
                },
            )
            layer_stats["resources"][resource] = {"iterations": 0, "trades": 0, "stop_reason": None}
            while True:
                iter_count += 1
                if iter_count >= max_iterations:
                    logging.error(
                        "TRADE TICK SAFETY CAP HIT layer=%s resource=%s iterations=%s",
                        layer_name,
                        resource,
                        iter_count,
                    )
                    debug["stops"].append({"resource": resource, "reason": "safety_cap_hit", "layer": layer_name})
                    debug["resources"][resource]["stop_reason"] = "safety_cap_hit"
                    layer_stats["resources"][resource]["stop_reason"] = "safety_cap_hit"
                    break
                price_by_province = {}
                demand_by_province = {}
                supply_by_province = {}

                for pid in province_ids:
                    local_net = local_net_by_province.get(pid, {})
                    trade_delta = trade_totals.get(pid, {}).get(resource, 0) if isinstance(trade_totals.get(pid), dict) else 0
                    player_delta = player_trade_totals.get(pid, {}).get(resource, 0) if isinstance(player_trade_totals.get(pid), dict) else 0
                    local_val = float(local_net.get(resource, 0) or 0) + float(trade_delta or 0) + float(player_delta or 0)
                    stock_val = float(stockpiles_by_province.get(pid, {}).get(resource, 0) or 0)
                    demand = max(0, -local_val) + max(0, -stock_val) * stockpile_demand_multiplier
                    supply = max(0, local_val) + max(0, stock_val)
                    price_by_province[pid] = compute_local_price(pid, resource, local_val, stock_val)
                    demand_by_province[pid] = demand
                    supply_by_province[pid] = supply

                buyer_id = None
                buyer_price = None
                for pid, demand in demand_by_province.items():
                    if demand <= 0:
                        continue
                    price = price_by_province.get(pid)
                    if buyer_price is None or price > buyer_price:
                        buyer_id = pid
                        buyer_price = price

                seller_id = None
                seller_price = None
                for pid, supply in supply_by_province.items():
                    if supply <= 0:
                        continue
                    price = price_by_province.get(pid)
                    if seller_price is None or price < seller_price:
                        seller_id = pid
                        seller_price = price

                if buyer_id is None or seller_id is None:
                    debug["stops"].append({"resource": resource, "reason": "no_buyer_or_seller", "layer": layer_name})
                    debug["resources"][resource]["stop_reason"] = "no_buyer_or_seller"
                    layer_stats["resources"][resource]["stop_reason"] = "no_buyer_or_seller"
                    break

                path = build_shortest_path(adjacency, seller_id, buyer_id, sea_map)
                if not path:
                    debug["stops"].append({"resource": resource, "reason": "no_path", "layer": layer_name})
                    debug["resources"][resource]["stop_reason"] = "no_path"
                    layer_stats["resources"][resource]["stop_reason"] = "no_path"
                    break

                land_edges = 0
                sea_edges = 0
                for idx in range(len(path) - 1):
                    a = path[idx]
                    b = path[idx + 1]
                    if not sea_map.get(a, False) and not sea_map.get(b, False):
                        land_edges += 1
                    else:
                        sea_edges += 1

                mounts_trade_delta = trade_totals.get(buyer_id, {}).get("Mounts", 0) if isinstance(trade_totals.get(buyer_id), dict) else 0
                mounts_player_delta = player_trade_totals.get(buyer_id, {}).get("Mounts", 0) if isinstance(player_trade_totals.get(buyer_id), dict) else 0
                mounts_price = compute_local_price(
                    buyer_id,
                    "Mounts",
                    float(local_net_by_province.get(buyer_id, {}).get("Mounts", 0) or 0) + float(mounts_trade_delta or 0) + float(mounts_player_delta or 0),
                    float(stockpiles_by_province.get(buyer_id, {}).get("Mounts", 0) or 0),
                )
                land_cost_value = 0
                if resource != "Mounts":
                    land_cost_value = land_edges * mounts_cost_per_unit * mounts_price
                sea_cost_value = sea_edges * money_cost_per_unit
                shipping_cost_value = land_cost_value + sea_cost_value
                debug["max_shipping_cost"] = max(debug["max_shipping_cost"], shipping_cost_value)
                debug["resources"][resource]["max_shipping_cost"] = max(
                    debug["resources"][resource]["max_shipping_cost"],
                    shipping_cost_value,
                )

                net_improvement = buyer_price - shipping_cost_value - seller_price
                if net_improvement <= min_net_improvement:
                    debug["stops"].append({"resource": resource, "reason": "price_gap_too_small", "layer": layer_name})
                    debug["resources"][resource]["stop_reason"] = "price_gap_too_small"
                    layer_stats["resources"][resource]["stop_reason"] = "price_gap_too_small"
                    break

                demand = demand_by_province.get(buyer_id, 0)
                supply = supply_by_province.get(seller_id, 0)
                raw_trade_amount = min(demand, supply) * trade_chunk_pct
                if resource == "Mounts":
                    trade_amount = int(round(raw_trade_amount))
                else:
                    trade_amount = max(min_trade_amount, int(round(raw_trade_amount)))
                if trade_amount <= 0:
                    debug["stops"].append({"resource": resource, "reason": "trade_amount_zero", "layer": layer_name})
                    debug["resources"][resource]["stop_reason"] = "trade_amount_zero"
                    layer_stats["resources"][resource]["stop_reason"] = "trade_amount_zero"
                    break


                payment_per_unit = buyer_price - shipping_cost_value
                if payment_per_unit < seller_price:
                    debug["stops"].append({"resource": resource, "reason": "payment_below_seller", "layer": layer_name})
                    debug["resources"][resource]["stop_reason"] = "payment_below_seller"
                    layer_stats["resources"][resource]["stop_reason"] = "payment_below_seller"
                    break

                if resource != "Mounts" and land_edges > 0:
                    trade_totals.setdefault(buyer_id, {}).setdefault("Mounts", 0)
                    trade_totals[buyer_id]["Mounts"] -= trade_amount * mounts_cost_per_unit * land_edges

                money_cost = trade_amount * sea_edges * money_cost_per_unit
                if resource == "Mounts" and mounts_trade_money_cost_per_unit > 0:
                    money_cost += trade_amount * mounts_trade_money_cost_per_unit
                if money_cost > 0:
                    money_costs[buyer_id] = money_costs.get(buyer_id, 0) + money_cost

                payment_total = payment_per_unit * trade_amount
                money_transfers[buyer_id] = money_transfers.get(buyer_id, 0) - payment_total
                money_transfers[seller_id] = money_transfers.get(seller_id, 0) + payment_total

                route_key = (resource, seller_id, buyer_id)
                existing = next((item for item in trades if (item.get("resource"), item.get("from"), item.get("to")) == route_key), None)
                deal = {
                    "amount": trade_amount,
                    "payment_per_unit": payment_per_unit,
                    "payment_total": payment_total,
                    "shipping_cost_value": shipping_cost_value,
                    "money_cost": money_cost,
                }
                if existing:
                    existing["amount"] += trade_amount
                    existing["payment_total"] += payment_total
                    existing["shipping_cost_total"] += shipping_cost_value
                    existing["money_cost_total"] += money_cost
                    if existing["amount"] > 0:
                        existing["payment_per_unit"] = existing["payment_total"] / existing["amount"]
                    existing["deals"].append(deal)
                else:
                    trades.append(
                        {
                            "resource": resource,
                            "from": seller_id,
                            "to": buyer_id,
                            "amount": trade_amount,
                            "path": path,
                            "land_edges": land_edges,
                            "sea_edges": sea_edges,
                            "payment_per_unit": payment_per_unit,
                            "payment_total": payment_total,
                            "shipping_cost_total": shipping_cost_value,
                            "money_cost_total": money_cost,
                            "deals": [deal],
                        }
                    )
                debug["iterations"] += 1
                debug["trades"] += 1
                debug["resources"][resource]["iterations"] += 1
                debug["resources"][resource]["trades"] += 1
                layer_stats["resources"][resource]["iterations"] += 1
                layer_stats["resources"][resource]["trades"] += 1
                debug["max_buyer_price"] = buyer_price if debug["max_buyer_price"] is None else max(debug["max_buyer_price"], buyer_price)
                debug["min_seller_price"] = seller_price if debug["min_seller_price"] is None else min(debug["min_seller_price"], seller_price)
                debug["resources"][resource]["max_buyer_price"] = (
                    buyer_price
                    if debug["resources"][resource]["max_buyer_price"] is None
                    else max(debug["resources"][resource]["max_buyer_price"], buyer_price)
                )
                debug["resources"][resource]["min_seller_price"] = (
                    seller_price
                    if debug["resources"][resource]["min_seller_price"] is None
                    else min(debug["resources"][resource]["min_seller_price"], seller_price)
                )

                trade_totals.setdefault(seller_id, {}).setdefault(resource, 0)
                trade_totals.setdefault(buyer_id, {}).setdefault(resource, 0)
                trade_totals[seller_id][resource] -= trade_amount
                trade_totals[buyer_id][resource] += trade_amount

                prosperity_gain = payment_total * prosperity_price_multiplier
                if prosperity_gain > 0:
                    hops = max(1, len(path) - 1)
                    siphon_fraction = siphon_max * (1 - (1 + hops) ** (-siphon_log_scale))
                    siphon_total = prosperity_gain * siphon_fraction
                    remaining = prosperity_gain - siphon_total
                    prosperity_totals[seller_id] = prosperity_totals.get(seller_id, 0) + (remaining / 2)
                    prosperity_totals[buyer_id] = prosperity_totals.get(buyer_id, 0) + (remaining / 2)
                    siphon_nodes = [pid for pid in path[1:-1] if not sea_map.get(pid, False)]
                    if siphon_nodes:
                        per_node = siphon_total / len(siphon_nodes)
                        for pid in siphon_nodes:
                            prosperity_totals[pid] = prosperity_totals.get(pid, 0) + per_node

        debug["layers"].append(layer_stats)

    houses = list(mongo.db.houses.find({}, {"_id": 0, "id": 1, "name": 1, "overlord_id": 1}))
    house_by_name = {house.get("name"): house for house in houses if house.get("name")}
    house_by_id = {house.get("id"): house for house in houses if house.get("id")}

    def resolve_overlord(house_id):
        visited = set()
        current = house_id
        while current and current not in visited:
            visited.add(current)
            parent = house_by_id.get(current, {}).get("overlord_id")
            if not parent:
                return current
            current = parent
        return house_id

    province_ids_all = [p.get("id") for p in provinces if p.get("id")]
    by_house = {}
    for details in provinces:
        pid = details.get("id")
        house_name = details.get("house")
        house = house_by_name.get(house_name)
        if not pid or not house:
            continue
        by_house.setdefault(house.get("id"), []).append(pid)

    for house_id, house_provinces in by_house.items():
        run_layer(f"house:{house_id}", house_provinces)

    by_market = {}
    for details in provinces:
        pid = details.get("id")
        if not pid:
            continue
        house_name = details.get("house")
        house = house_by_name.get(house_name)
        if house:
            root_id = resolve_overlord(house.get("id"))
            market_id = root_id or house.get("id")
        else:
            market_id = "unassigned"
        by_market.setdefault(market_id, []).append(pid)

    for market_id, market_provinces in by_market.items():
        run_layer(f"market:{market_id}", market_provinces)

    run_layer("global", province_ids_all)

    debug["store_trade_deals"] = store_trade_deals
    debug["max_trade_routes_store"] = max_trade_routes_store
    debug["max_trade_debug_stops"] = max_trade_debug_stops
    return trades, trade_totals, prosperity_totals, money_costs, money_transfers, debug

def compress_trade_debug(debug, max_stops=50):
    if not isinstance(debug, dict):
        return {}
    compact = {
        "iterations": debug.get("iterations"),
        "trades": debug.get("trades"),
        "max_buyer_price": debug.get("max_buyer_price"),
        "min_seller_price": debug.get("min_seller_price"),
        "max_shipping_cost": debug.get("max_shipping_cost"),
        "resources": debug.get("resources"),
        "layers": debug.get("layers"),
    }
    stops = debug.get("stops", [])
    if isinstance(stops, list):
        compact["stops"] = stops[-max_stops:] if max_stops > 0 else []
        compact["stops_truncated"] = max(0, len(stops) - len(compact["stops"]))
    return compact

def build_trade_storage(trades, debug, rules):
    store_deals = str(rules.get("store_trade_deals", "false")).lower() in ("1", "true", "yes")
    max_routes = int(round(float(rules.get("max_trade_routes_store", 5000))))
    max_stops = int(round(float(rules.get("max_trade_debug_stops", 50))))
    trimmed = []
    for route in trades:
        if not isinstance(route, dict):
            continue
        entry = {
            "resource": route.get("resource"),
            "from": route.get("from"),
            "to": route.get("to"),
            "amount": route.get("amount"),
            "land_edges": route.get("land_edges"),
            "sea_edges": route.get("sea_edges"),
            "payment_per_unit": route.get("payment_per_unit"),
            "payment_total": route.get("payment_total"),
            "shipping_cost_total": route.get("shipping_cost_total"),
            "money_cost_total": route.get("money_cost_total"),
        }
        if store_deals and route.get("deals"):
            entry["deals"] = route.get("deals")
        trimmed.append(entry)
    if max_routes > 0 and len(trimmed) > max_routes:
        trimmed.sort(key=lambda item: float(item.get("amount", 0) or 0), reverse=True)
        trimmed = trimmed[:max_routes]
    return trimmed, compress_trade_debug(debug, max_stops)

def run_trade_tick_job(app, job_id, requested_by=None):
    with app.app_context():
        start_time = datetime.datetime.utcnow()
        mongo.db.trade_tick_jobs.update_one(
            {"_id": job_id},
            {"$set": {"status": "running", "started_at": start_time}},
        )
        try:
            provinces = list(mongo.db.province_details.find({}, {"_id": 0}))
            map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
            trades, trade_totals, prosperity_totals, money_costs, money_transfers, trade_debug = calculate_trade_routes(map_doc, provinces)
            rules = load_trade_rules()
            stored_trades, stored_debug = build_trade_storage(trades, trade_debug, rules)
            mongo.db.trade_routes.update_one(
                {"name": "current"},
                {
                    "$set": {
                        "name": "current",
                        "routes": stored_trades,
                        "totals": trade_totals,
                        "prosperity_totals": prosperity_totals,
                        "money_costs": money_costs,
                        "money_transfers": money_transfers,
                        "debug": stored_debug,
                        "updated_at": datetime.datetime.utcnow(),
                    }
                },
                upsert=True,
            )
            finished_at = datetime.datetime.utcnow()
            mongo.db.trade_tick_jobs.update_one(
                {"_id": job_id},
                {
                    "$set": {
                        "status": "finished",
                        "finished_at": finished_at,
                        "duration_seconds": (finished_at - start_time).total_seconds(),
                        "trade_count": len(trades),
                        "province_count": len(trade_totals),
                        "requested_by": requested_by,
                    }
                },
            )
        except Exception as exc:
            logging.exception("Trade tick job failed.")
            finished_at = datetime.datetime.utcnow()
            mongo.db.trade_tick_jobs.update_one(
                {"_id": job_id},
                {
                    "$set": {
                        "status": "failed",
                        "finished_at": finished_at,
                        "duration_seconds": (finished_at - start_time).total_seconds(),
                        "error": str(exc),
                        "requested_by": requested_by,
                    }
                },
            )

@map_routes.route("/admin/provinces/tick-trade", methods=["GET", "POST"])
def tick_trade_routes():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    result = run_trade_tick_sync(g.user.get("id"))
    flash(result.get("message"))
    return redirect(request.referrer or url_for("map_routes.map_viewer"))

@map_routes.route("/admin/provinces/tick-migration", methods=["GET", "POST"])
def tick_migration_routes():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    outcome = run_migration_tick()
    if outcome.get("routes"):
        flash(f"Migration tick complete: {outcome.get('routes', 0)} routes updated.")
    else:
        flash("Migration tick complete: 0 routes.")
    return redirect(request.referrer or url_for("map_routes.map_viewer"))

@map_routes.route("/admin/season")
def season_admin():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    mod_doc = mongo.db.global_modifiers.find_one({"name": "global_modifiers"}) or {}
    current = {
        "temp_offset": round(float(mod_doc.get("season_temp_offset", 0.0)), 2),
        "trend":       round(float(mod_doc.get("season_trend", 0.0)), 4),
        "nudge_dir":   int(mod_doc.get("season_nudge_dir", 1)),
        "breakpoint":  round(float(mod_doc.get("season_breakpoint", BP_MAX)), 2),
    }
    history = list(
        mongo.db.season_history.find({}, {"_id": 0, "temp_offset": 1, "trend": 1, "nudge_dir": 1})
        .sort("created_at", 1)
    )
    return render_template("season_admin.html", current=current, history=history)

@map_routes.route("/admin/trade-routes")
def trade_routes_overview():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    trade_doc = mongo.db.trade_routes.find_one({"name": "current"}) or {}
    auto_routes = trade_doc.get("routes", []) if isinstance(trade_doc.get("routes"), list) else []
    trade_debug = trade_doc.get("debug") if isinstance(trade_doc.get("debug"), dict) else None
    player_routes = list(mongo.db.player_trade_routes.find({}, {"_id": 0})) if "player_trade_routes" in mongo.db.list_collection_names() else []
    jobs = list(mongo.db.trade_tick_jobs.find({}).sort("created_at", -1).limit(10))
    for job in jobs:
        if job.get("_id"):
            job["_id"] = str(job["_id"])
        for key in ("created_at", "started_at", "finished_at"):
            if job.get(key):
                job[key] = job[key].strftime("%Y-%m-%d %H:%M:%S")

    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    map_names = {p.get("id"): p.get("name") for p in map_doc.get("provinces", []) if isinstance(p, dict)}

    def enrich(routes):
        enriched = []
        for route in routes:
            if not isinstance(route, dict):
                continue
            enriched.append(
                {
                    **route,
                    "from_name": map_names.get(route.get("from"), route.get("from")),
                    "to_name": map_names.get(route.get("to"), route.get("to")),
                }
            )
        return enriched

    return render_template(
        "trade_routes.html",
        auto_routes=enrich(auto_routes),
        player_routes=enrich(player_routes),
        trade_debug=trade_debug,
        trade_jobs=jobs,
    )

@map_routes.route("/commands", methods=["GET"])
def house_commands():
    if not g.user:
        abort(403)
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    map_names = {p.get("id"): p.get("name") for p in map_doc.get("provinces", []) if isinstance(p, dict)}

    commands = list(
        mongo.db.house_commands.find({"owner_id": g.user.get("id")}).sort("created_at", -1)
    )
    for cmd in commands:
        if cmd.get("_id"):
            cmd["_id"] = str(cmd["_id"])
        cmd["province_name"] = map_names.get(cmd.get("province_id"), cmd.get("province_id"))
        cmd["detail_summary"] = json.dumps(cmd.get("payload", {}))
        cmd["result_message"] = cmd.get("result_message", "")
        cmd["created_at"] = cmd.get("created_at").strftime("%Y-%m-%d %H:%M") if cmd.get("created_at") else ""
        cmd["processed_at"] = cmd.get("processed_at").strftime("%Y-%m-%d %H:%M") if cmd.get("processed_at") else ""

    return render_template(
        "house_commands.html",
        commands=commands,
    )

@map_routes.route("/commands/<command_id>/cancel", methods=["POST"])
def cancel_command(command_id):
    if not g.user:
        abort(403)
    try:
        command_obj_id = ObjectId(command_id)
    except Exception:
        abort(404)
    command = mongo.db.house_commands.find_one({"_id": command_obj_id})
    if not command or command.get("owner_id") != g.user.get("id"):
        abort(403)
    mongo.db.house_commands.delete_one({"_id": command["_id"]})
    flash("Command cancelled.")
    return redirect(url_for("map_routes.house_commands"))

@map_routes.route("/admin/commands")
def admin_commands():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    map_names = {p.get("id"): p.get("name") for p in map_doc.get("provinces", []) if isinstance(p, dict)}
    commands = list(mongo.db.house_commands.find({}).sort("created_at", -1))
    for cmd in commands:
        cmd["province_name"] = map_names.get(cmd.get("province_id"), cmd.get("province_id"))
        cmd["detail_summary"] = json.dumps(cmd.get("payload", {}))
        cmd["result_message"] = cmd.get("result_message", "")
        cmd["created_at"] = cmd.get("created_at").strftime("%Y-%m-%d %H:%M") if cmd.get("created_at") else ""
        cmd["processed_at"] = cmd.get("processed_at").strftime("%Y-%m-%d %H:%M") if cmd.get("processed_at") else ""
    return render_template("admin_commands.html", commands=commands)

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
    player_trade_totals = build_player_trade_totals()
