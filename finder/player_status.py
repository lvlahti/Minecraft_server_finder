"""Shared PlayerStatus categories, units, and Bridge requests for desktop and Android."""

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from math import isfinite

from .images import load_png
from .operator_bridge import fetch_textures, request_json, skin_head


@dataclass(frozen=True)
class Category:
    metrics: dict[str, str]
    breakdowns: dict[str, str] | None = None
    charts: bool = False
    history: tuple[str, ...] = ()
    notice: str = ""


PERIODS = {"Today": "today", "Last 7 Days": "week", "Last 30 Days": "month", "All Time": "all"}
SECURITY = {
    "tntplace": "TNT Placed", "tntprime": "TNT Activated", "tntexplode": "TNT Exploded",
    "flintuse": "Flint and Steel Uses", "fireignite": "Successful Fire Ignitions", "lavaplace": "Lava Placed",
    "waterplace": "Water Placed", "bucketfill": "Bucket Filled", "explosiondamage": "Explosion Block Damage",
    "bedexplode": "Bed Explosions", "anchorexplode": "Respawn Anchor Explosions", "crystalplace": "End Crystals Placed",
    "crystalexplode": "End Crystals Exploded", "petkill": "Other Players’ Pets Killed",
    "protectedattempt": "Cancelled Block Actions",
}
CONTAINERS = {
    "chestopen": "Chests Opened", "shulkeropen": "Shulker Boxes Opened", "enderchestopen": "Ender Chests Opened",
    "containerdeposit": "Items Deposited", "containerwithdraw": "Items Withdrawn", "dooropen": "Doors Opened",
    "leveruse": "Levers Used", "buttonpress": "Buttons Pressed", "beduse": "Beds Used", "nametaguse": "Name Tags Used",
}
SESSIONS = {"playtime_ms": "Total Playtime", "active_ms": "Active Time", "afk_ms": "AFK Time",
            "joins": "Number of Joins", "longest_session_ms": "Longest Session", "worldentry": "World Entries"}
HISTORY_LABELS = SECURITY | CONTAINERS | {"kill": "Player Kill", "worldchange": "World Changes", "dimensionchange": "Dimension Changes"}
MOB_DETAILS = frozenset({"mobkill", "bosskill", "breed", "tame", "spawnermobkill", "naturalmobkill"})
ORE_TYPES = {
    "diamond": "Diamond Ore", "iron": "Iron", "gold": "Gold", "copper": "Copper", "emerald": "Emerald",
    "coal": "Coal", "redstone": "Redstone", "lapis": "Lapis Lazuli", "nether_quartz": "Nether Quartz",
    "ancient_debris": "Ancient Debris",
}
CATEGORIES = {
    "Overview": Category({**{k: SESSIONS[k] for k in ("playtime_ms", "active_ms", "afk_ms")},
                          "kill": "Kills", "death": "Deaths", "kd": "K/D Ratio", "mobkill": "Mob Kills",
                          "diamonds": "Diamonds Mined", "treegrown": "Trees Grown", "blockplace": "Blocks Placed",
                          "blockbreak": "Blocks Broken", "dimensionchange": "Dimension Changes",
                          "longest_session_ms": "Longest Session"}, charts=True, history=tuple(HISTORY_LABELS)),
    "Combat": Category({
        "kill": "Player Kills", "death": "Deaths", "qualifiedkill": "Qualified Kills", "kd": "K/D Ratio",
        "killstreak": "Kill Streak", "damagedealt": "Damage Dealt", "damagetaken": "Damage Taken",
        "arrowshot": "Arrows Shot", "arrowhit": "Arrows Hit", "accuracy": "Accuracy", "shieldblock": "Shield Blocks",
        "shieldbreak": "Shield Breaks", "totemuse": "Totems Used", "tridentthrow": "Tridents Thrown",
        "potionuse": "Potions Used", "deathcause": "Death Causes", "bosskill": "Boss Kills", "mobkill": "Mob Kills",
        "spawnermobkill": "Spawner Mob Kills", "naturalmobkill": "Non-spawner Mob Kills",
    }, {"mobkill": "Mobs by type", "bosskill": "Bosses by type", "deathcause": "Death causes",
        "spawnermobkill": "Spawner mobs", "naturalmobkill": "Non-spawner mobs"},
        history=("kill",), notice="Non-spawner means the plugin did not tag the mob as spawned. Accuracy is approximate across date boundaries."),
    "Mining": Category({"mine": "Total Ores Mined", "naturalore": "Natural / Unmarked Ores Mined", "diamonds": "Unmarked Diamond Ore",
                        "diamonddrops": "Diamond Drops"},
                       {"mine": "Ores by type", "naturalore": "Unmarked ores by type"},
                       notice="Unmarked ores can include blocks placed before tracking began."),
    "Farming & Animals": Category({
        "saplingplant": "Saplings Planted", "treegrown": "Successfully Grown Trees", "cropplant": "Crops Planted",
        "cropharvest": "Crops Harvested", "cropdrops": "Crop Drops", "breed": "Animals Bred", "tame": "Animals Tamed",
        "fishcatch": "Fishing", "fishingloot": "Fishing Loot", "fishingtreasure": "Fishing Treasure",
    }, {"treegrown": "Tree species", "saplingplant": "Saplings", "cropplant": "Crops planted",
        "cropharvest": "Crops harvested", "cropdrops": "Crop drops", "breed": "Animals bred", "tame": "Animals tamed",
        "fishcatch": "Catch", "fishingloot": "Fishing loot", "fishingtreasure": "Fishing treasure"},
        notice="Fishing treasure classification is approximate. Tree growth credits one recorded planter."),
    "Building": Category({"blockplace": "Blocks Placed", "blockbreak": "Blocks Broken"},
                         {"blockplace": "Blocks placed", "blockbreak": "Blocks broken"}),
    "Security & Griefing": Category(SECURITY, history=tuple(SECURITY),
                                   notice="Explosions are attributed only when the plugin has evidence. Bed and anchor attribution is approximate."),
    "Containers & Interactions": Category(CONTAINERS, {"containerdeposit": "Deposits by item",
                                                       "containerwithdraw": "Withdrawals by item"},
                                          history=tuple(CONTAINERS),
                                          notice="Transfer counts cover simple cursor actions and omit several bulk transfer methods."),
    "Items & Equipment": Category({
        "craft": "Items Crafted", "smelt": "Items Smelted", "itempickup": "Items Picked Up", "itemdrop": "Items Dropped",
        "itembreak": "Tools Broken", "itemrepair": "Items Repaired", "enchant": "Enchantments", "anviluse": "Anvil Uses",
        "grindstoneuse": "Grindstone Uses", "smithing": "Netherite Upgrades", "brew": "Potions Brewed",
        "xpgained": "XP Gained", "xpspent": "XP Spent",
    }, {"craft": "Crafted items", "smelt": "Furnace items", "itempickup": "Picked-up items", "itemdrop": "Dropped items",
        "itembreak": "Broken tools", "itemrepair": "Repaired items", "smithing": "Smithing results", "brew": "Brewed potions"},
        notice="XP Spent counts reported negative XP events. Smithing counts recorded result pickups."),
    "Survival": Category({"foodeaten": "Foods Eaten", "goldenapple": "Golden Apples Eaten", "healthregain": "Health Regained",
                          "sleep": "Successful Sleep Events", "survivalstreak": "Longest Survival Streak", "poisoned": "Poison Events",
                          "caughtfire": "Fire Events", "drowning": "Drowning Damage Events"}, {"foodeaten": "Foods by type"}),
    "Travel & Exploration": Category({
        "walk_cm": "Walking Distance", "sprint_cm": "Sprinting Distance", "crouch_cm": "Crouching Distance",
        "swim_cm": "Swimming Distance", "fly_cm": "Flying Distance", "elytra_cm": "Elytra Distance",
        "boat_cm": "Boat Distance", "ride_cm": "Riding Distance", "jump": "Jumps", "teleport": "Teleports",
        "pearlthrow": "Ender Pearls Thrown", "fireworkuse": "Firework Boosts", "netherportal": "Nether Portal Uses",
        "endportal": "End Portal Uses", "worldchange": "World Changes", "dimensionchange": "Dimension Changes",
        "chunkvisited": "Unique Chunks Visited", "biomediscovered": "Biomes Discovered", "maxheight": "Maximum Height",
        "minheight": "Minimum Height", "maxdistance": "Maximum Distance From Spawn", "longestflight": "Longest Elytra Flight",
    }, {"worldchange": "World routes", "dimensionchange": "Dimension routes", "worldentry": "World entries"},
        history=("worldchange", "dimensionchange"), notice="Exploration and movement records are sampled. Brief visits can be missed."),
    "Economy & Trading": Category({"villagertrade": "Villager Trades", "emeraldspent": "Emeralds Spent",
                                   "emeraldearned": "Emeralds Earned", "moneyearned": "Money Earned",
                                   "moneyspent": "Money Spent", "transactions": "Transactions", "maxbalance": "Maximum Balance"}),
    "Activity & Sessions": Category(SESSIONS, {"worldentry": "World entries"}, charts=True,
                                   notice="AFK and active time are estimated from sampled movement and interactions."),
    "Activity Timeline": Category({}, history=tuple(HISTORY_LABELS)),
    "Live Status": Category({}),
}
LIVE_FIELDS = {"health": "Health", "hunger": "Hunger", "armor": "Armor", "xpLevel": "XP Level",
               "gameMode": "Game Mode", "ping": "Ping", "afk": "AFK Status", "world": "Current World",
               "position": "Current Position"}
STATUS_LABELS = {"not-connected": "Not Connected", "disabled": "Disabled", "not-supported": "Not Supported",
                 "ready": "Ready"}
EVENT_ITEMS = {"tntplace": "tnt", "tntprime": "tnt", "tntexplode": "tnt", "flintuse": "flint_and_steel",
               "fireignite": "flint_and_steel", "lavaplace": "lava_bucket", "waterplace": "water_bucket",
               "bucketfill": "bucket", "crystalplace": "end_crystal", "crystalexplode": "end_crystal",
               "bedexplode": "red_bed", "anchorexplode": "respawn_anchor", "chestopen": "chest",
               "shulkeropen": "shulker_box", "enderchestopen": "ender_chest", "worldchange": "compass",
               "dimensionchange": "ender_eye", "protectedattempt": "barrier", "petkill": "bone",
               "explosiondamage": "tnt"}


def fetch_status(connection, request):
    return request_json(connection, "/v1/player-status", 192 * 1024, request, protocol=2)


PLAYER_PAGE_SIZE = 40
COMPARISON_COLUMN_LIMIT = 16


def comparison_options(capability):
    supported = set(capability.get("metrics", ()))
    groups = {name: {key: label for key, label in category.metrics.items() if key in supported}
              for name, category in CATEGORIES.items() if category.metrics}
    if "mine" in supported:
        groups["Mining"].update({f"ore/{key}": label for key, label in ORE_TYPES.items()})
    shown = {key for metrics in groups.values() for key in metrics}
    if other := sorted(supported - shown):
        groups["Other Metrics"] = {key: key for key in other}
    return {name: metrics for name, metrics in groups.items() if metrics}


def comparison_rows(data, columns):
    disabled = set(data.get("disabledMetrics", ()))
    external = set(data.get("externalProviderMetrics", ()))
    values = data.get("values", {})
    output = []
    for player in data.get("players", ()):
        stats = values.get(player["uuid"], {})
        row = [player["name"] or player["uuid"], "Online" if player["online"] else "Offline"]
        for key in columns:
            base = "mine" if key.startswith("ore/") else key.split(":", 1)[0]
            if key in stats:
                row.append(display_counter(base, stats[key]))
            elif base in disabled:
                row.append("Disabled")
            elif base in external:
                row.append("Not Connected")
            else:
                row.append("No Data")
        output.append(row)
    return output


def category_view(name, data, capability):
    category = CATEGORIES[name]
    supported = set(capability.get("metrics", ()))
    disabled = set(data.get("disabledMetrics", ()))
    external = set(data.get("externalProviderMetrics", ()))
    counters = data.get("stats", {})
    output = []
    for key, label in category.metrics.items():
        if key in disabled:
            display = "Disabled"
        elif key not in supported:
            display = "Not Supported"
        elif key not in counters:
            display = "Not Connected" if key in external else "No Data"
        else:
            display = display_counter(key, counters[key])
        output.append([label, display])
    if name == "Mining" and "ores" in data:
        ores = data["ores"]
        for key, label in ORE_TYPES.items():
            variants = (("nether_quartz_ore",) if key == "nether_quartz" else (key,) if key == "ancient_debris"
                        else (f"{key}_ore", f"deepslate_{key}_ore"))
            if key == "gold":
                variants += ("nether_gold_ore",)
            output.append([label, f"{sum(ores.get(variant, 0) for variant in variants):,}"])
    return output


def display_counter(key, value):
    if type(value) not in (int, float) or not isfinite(value):
        return "No Data"
    if key.endswith("_ms") or key in ("survivalstreak", "longestflight"):
        hours, remainder = divmod(max(0, int(value)) // 1000, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:,} h {minutes:02} min" if hours else f"{minutes} min {seconds:02} s"
    if key.endswith("_cm"):
        return f"{value / 100:,.2f} blocks"
    if key in ("damagedealt", "damagetaken", "healthregain"):
        return f"{value / 1000:,.2f} HP"
    if key in ("moneyearned", "moneyspent", "maxbalance"):
        return f"{value / 100:,.2f} currency units"
    if key == "accuracy":
        return f"{value:.1f}%"
    if key == "kd":
        return f"{value:.2f}"
    if key in ("minheight", "maxheight", "maxdistance"):
        return f"{value:,} blocks"
    return f"{value:,}"


def ui_time(ms):
    if ms is None:
        return "No Data"
    return datetime.fromtimestamp(ms / 1000).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


@lru_cache(maxsize=64)
def skin_images(texture):
    def decode(raw):
        image = load_png(raw, ((64, 64), (64, 32)))
        return (image, skin_head(raw)) if image is not None else (None, None)

    return fetch_textures((texture,), decode).get(texture) or (None, None)


def coordinates(point):
    return ", ".join(f"{point[axis]:.2f}".rstrip("0").rstrip(".") for axis in ("x", "y", "z"))


def live_view(live, audit_allowed):
    return [
        [label, ("Disabled" if key == "position" and not audit_allowed else "No Data") if key not in live
         else ("AFK" if live[key] else "Active") if key == "afk"
         else coordinates(live[key]) if key == "position"
         else (f"{live[key]} ms" if key == "ping" else str(live[key]))]
        for key, label in LIVE_FIELDS.items()
    ]


def minecraft_items(metric, keys):
    images = []
    for key in keys:
        name = EVENT_ITEMS.get(key, "") if metric == "events" else key.replace("minecraft:", "")
        if metric in MOB_DETAILS:
            name += "_spawn_egg"
        images.append("minecraft:" + name)
    return tuple(images)
