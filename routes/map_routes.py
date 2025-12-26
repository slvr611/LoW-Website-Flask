from flask import Blueprint, render_template, session, redirect, url_for, g, send_from_directory, after_this_request, request, jsonify, abort, flash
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
import logging
import heapq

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
    if "population_change" in details:
        try:
            return float(details.get("population_change") or 0)
        except (TypeError, ValueError):
            return 0
    return calculate_population_growth(details)

def calculate_population_capacity(details):
    effects = calculate_building_effects(details)
    return effects.get("benefits", {}).get("population_capacity", 0)

def calculate_migration_attraction(details):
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
    base = details.get("base_temperature", 50)
    return base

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

def calculate_resource_flows(details, building_effects):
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
        return {"Food": int(clamp(round(value, 0), 0, 100))}

    temperature = details.get("base_temperature", 50)
    vegetation = details.get("vegetation", 50)
    rockiness = details.get("rockiness", 50)
    resources = rules.get("resources", [])
    stddev = rules.get("stddev", 5)
    richness = {}
    for resource in resources:
        mean = calculate_richness_mean(temperature, vegetation, rockiness, resource, rules)
        value = rng.gauss(mean, stddev)
        richness[resource] = int(clamp(round(value, 0), 0, 100))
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
    ids = [pid for pid in population.keys()]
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
    resource_flows = calculate_resource_flows(details, building_effects)

    resource_names = details.get("resources") if isinstance(details.get("resources"), list) else defaults["resources"]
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
                "richness": get_int_value(richness_map.get(name)),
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
    prosperity_bar = {
        "segments": build_center_meter(prosperity_value, prosperity_delta),
        "label": f"{format_decimal_value(prosperity_value, 3)} ({prosperity_delta:+.3f})",
    }

    return render_template(
        "province_detail.html",
        province_id=province_id,
        province_name=details.get("name") or province.get("name") or province_id,
        house=details.get("house", defaults["house"]),
        house_capital=capital.get("name") if capital else None,
        distance_to_capital=distance_to_capital,
        political_control=details.get("political_control", defaults["political_control"]),
        stability=stability_value,
        tax_rate=parse_tax_rate(details.get("tax_rate", defaults["tax_rate"])),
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
        units=details.get("units") if isinstance(details.get("units"), list) else defaults["units"],
    )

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
        units = [item.strip() for item in request.form.get("units", "").splitlines() if item.strip()]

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
            "units": units,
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
        units="\n".join(details.get("units", defaults.get("units", []))),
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
                richness_val = int(round(calculated.get("food", richness_map.get(name, 0))))
            elif name == "Mounts":
                richness_val = int(round(calculated.get("mounts", richness_map.get(name, 0))))
            else:
                richness_val = int(round(richness_map.get(name, 0)))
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
                    "richness": int(round(richness_val)),
                    "net": int(round(net_val)),
                    "stockpiles": int(round(stock_val or 0)),
                    "net_class": net_change_class(net_val, stock_val),
                }
            )
        provinces.append({"id": pid, "name": province_name, "resources": resources})
    provinces.sort(key=lambda item: item.get("name", item.get("id", "")))
    return render_template("house_detail.html", house=house, provinces=provinces, capital=capital)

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
        mongo.db.houses.update_one(
            {"id": house_id},
            {
                "$set": {
                    "description": description,
                    "color": color,
                    "crest_url": crest_url,
                    "crest_key": crest_key,
                    "capital_province_id": capital_id,
                }
            },
        )
        return redirect(url_for("map_routes.house_detail", house_id=house_id))
    controlled = list(mongo.db.province_details.find({"house": house.get("name", "")}, {"_id": 0, "id": 1, "name": 1}))
    controlled.sort(key=lambda item: item.get("name", item.get("id", "")))
    house["crest_display_url"] = get_house_crest_url(house)
    return render_template("house_edit.html", house=house, controlled_provinces=controlled)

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
    defaults = load_schema_defaults()
    updated = 0
    all_details = list(mongo.db.province_details.find({}, {"_id": 0}))
    map_doc = mongo.db.map_data.find_one({"name": "map"}) or {}
    sea_map = {doc.get("id"): doc.get("is_sea", False) for doc in all_details if doc.get("id")}
    house_caps = {
        house.get("name"): house.get("capital_province_id")
        for house in mongo.db.houses.find({}, {"_id": 0, "name": 1, "capital_province_id": 1})
        if house.get("name")
    }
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
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        population_change = calculate_population_growth(details)
        migration_change = 0
        if isinstance(migration_totals, dict):
            try:
                migration_change = float(migration_totals.get(pid, 0))
            except (TypeError, ValueError):
                migration_change = 0
        net_population_change = population_change + migration_change
        population = details.get("population", 0)
        try:
            population = float(population)
        except (TypeError, ValueError):
            population = 0
        next_population = population + net_population_change
        building_effects = calculate_building_effects(details)
        resource_flows = calculate_resource_flows(details, building_effects)
        net = resource_flows.get("total_net_production", {})
        trade_doc = mongo.db.trade_routes.find_one({"name": "current"}) or {}
        trade_totals = trade_doc.get("totals", {})
        trade_for_province = trade_totals.get(pid, {}) if isinstance(trade_totals, dict) else {}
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
        house_name = details.get("house")
        capital_id = house_caps.get(house_name)
        distance_to_capital = find_province_distance(map_doc, pid, capital_id, sea_map) if capital_id else 0
        stability_value = calculate_stability(details, distance_to_capital, net)
        prosperity_gain = calculate_prosperity_gain_per_tick(details, stability_value, resource_flows, next_stockpiles)
        current_prosperity = details.get("prosperity", 0)
        try:
            current_prosperity = float(current_prosperity)
        except (TypeError, ValueError):
            current_prosperity = 0
        next_prosperity = current_prosperity + prosperity_gain
        mongo.db.province_details.update_one(
            {"id": pid},
            {
                "$set": {
                    "stockpiles": next_stockpiles,
                    "population": int(round(next_population)),
                    "population_change": int(round(net_population_change)),
                    "prosperity": next_prosperity,
                    "prosperity_gain_per_tick": prosperity_gain,
                }
            },
            upsert=True,
        )
        updated += 1
    flash(
        f"Resource tick complete: {updated} provinces updated. "
        f"Migration routes: {len(migration_routes)}."
    )
    return redirect(request.referrer or url_for("map_routes.map_viewer"))

def calculate_trade_routes():
    defaults = load_schema_defaults()
    provinces = list(mongo.db.province_details.find({}, {"_id": 0}))
    resources = defaults.get("resources", [])
    if not isinstance(resources, list):
        resources = []

    supply = {res: [] for res in resources}
    demand = {res: [] for res in resources}

    for details in provinces:
        pid = details.get("id")
        if not pid:
            continue
        building_effects = calculate_building_effects(details)
        resource_flows = calculate_resource_flows(details, building_effects)
        local_net = resource_flows.get("local_net_production", {})
        stockpiles = details.get("stockpiles") if isinstance(details.get("stockpiles"), dict) else {}
        for resource in resources:
            amount = local_net.get(resource, 0)
            try:
                amount = float(amount)
            except (TypeError, ValueError):
                amount = 0
            stock_val = stockpiles.get(resource, 0)
            try:
                stock_val = float(stock_val)
            except (TypeError, ValueError):
                stock_val = 0
            stock_deficit = abs(stock_val) if stock_val < 0 else 0
            if amount > 0:
                supply[resource].append({"id": pid, "available": amount})
            if amount < 0 or stock_deficit > 0:
                demand[resource].append({"id": pid, "need": max(0, -amount) + stock_deficit})

    trades = []
    trade_totals = {}
    for resource in resources:
        supply_list = supply.get(resource, [])
        demand_list = demand.get(resource, [])
        s_idx = 0
        d_idx = 0
        while s_idx < len(supply_list) and d_idx < len(demand_list):
            supplier = supply_list[s_idx]
            consumer = demand_list[d_idx]
            shipped = min(supplier["available"], consumer["need"])
            if shipped <= 0:
                break
            trades.append(
                {
                    "resource": resource,
                    "from": supplier["id"],
                    "to": consumer["id"],
                    "amount": shipped,
                }
            )
            trade_totals.setdefault(supplier["id"], {}).setdefault(resource, 0)
            trade_totals.setdefault(consumer["id"], {}).setdefault(resource, 0)
            trade_totals[supplier["id"]][resource] -= shipped
            trade_totals[consumer["id"]][resource] += shipped
            supplier["available"] -= shipped
            consumer["need"] -= shipped
            if supplier["available"] <= 0:
                s_idx += 1
            if consumer["need"] <= 0:
                d_idx += 1

    return trades, trade_totals

@map_routes.route("/admin/provinces/tick-trade", methods=["GET", "POST"])
def tick_trade_routes():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
    trades, trade_totals = calculate_trade_routes()
    mongo.db.trade_routes.update_one(
        {"name": "current"},
        {"$set": {"name": "current", "routes": trades, "totals": trade_totals, "updated_at": datetime.datetime.utcnow()}},
        upsert=True,
    )
    flash(f"Trade tick complete: {len(trades)} routes across {len(trade_totals)} provinces.")
    return redirect(request.referrer or url_for("map_routes.map_viewer"))

@map_routes.route("/admin/provinces/tick-migration", methods=["GET", "POST"])
def tick_migration_routes():
    if not g.user or not g.user.get("is_admin"):
        abort(403)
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
    for details in all_details:
        pid = details.get("id")
        if not pid:
            continue
        growth_change = calculate_population_growth(details)
        try:
            migration_change = float(migration_totals.get(pid, 0))
        except (TypeError, ValueError):
            migration_change = 0
        net_change = growth_change + migration_change
        mongo.db.province_details.update_one(
            {"id": pid},
            {"$set": {"population_change": int(round(net_change))}},
            upsert=True,
        )
    if migration_routes:
        flash(f"Migration tick complete: {len(migration_routes)} routes updated.")
    else:
        flash(
            "Migration tick complete: 0 routes. "
            f"Max base flow {migration_debug.get('max_abs_base_flow', 0):.4f}, "
            f"max flow {migration_debug.get('max_abs_flow', 0):.4f}, "
            f"max delta attraction {migration_debug.get('max_abs_delta_attraction', 0)}, "
            f"max avg pop {migration_debug.get('max_avg_pop', 0):.0f}, "
            f"max distance {migration_debug.get('max_distance', 0)}."
        )
    return redirect(request.referrer or url_for("map_routes.map_viewer"))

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
