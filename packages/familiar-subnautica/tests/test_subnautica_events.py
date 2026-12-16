"""Tests for the Subnautica event detector."""

from dataclasses import replace

from familiar_subnautica.events import EventDetector
from familiar_subnautica.telemetry import (
    BaseState,
    CyclopsState,
    EquipmentState,
    QuietState,
    SubnauticaEvent,
    SubnauticaState,
    VehicleState,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_state(**overrides) -> SubnauticaState:
    values = {
        "connected": True,
        "session_id": "s1",
        "game_mode": "Survival",
        "hp": 100.0,
        "max_hp": 100.0,
        "o2": 45.0,
        "max_o2": 45.0,
        "food": 80.0,
        "water": 80.0,
        "biome": "safeShallows_Grass",
        "underwater": True,
        "motor_mode": "Dive",
    }
    values.update(overrides)
    return SubnauticaState(**values)


def raw(kind: str, *fields: str, seq: int = 1) -> SubnauticaEvent:
    return SubnauticaEvent(seq=seq, timestamp="t", kind=kind, fields=fields)


def make_vehicle(**overrides) -> VehicleState:
    values = {
        "kind": "seamoth",
        "name": "Moth",
        "hp": 100.0,
        "max_hp": 100.0,
        "power": 100.0,
        "max_power": 100.0,
        "depth_m": 50.0,
        "crush_depth_m": 200.0,
        "docked": False,
    }
    values.update(overrides)
    return VehicleState(**values)


def make_cyclops(**overrides) -> CyclopsState:
    values = {
        "speed_mode": "Slow",
        "silent": False,
        "noise": 0.0,
        "fires": 0,
        "leaks": 0,
        "fire_suppression": False,
        "shield": False,
        "sonar": False,
        "engine_on": True,
    }
    values.update(overrides)
    return CyclopsState(**values)


def seeded(**overrides) -> tuple[EventDetector, Clock]:
    clock = Clock()
    detector = EventDetector(clock=clock)
    assert detector.update(make_state(**overrides)) == []
    return detector, clock


def kinds(events) -> list[str]:
    return [event.kind for event in events]


def test_seed_is_silent_and_session_change_reseeds():
    detector, _ = seeded()
    assert detector.update(make_state(hp=10.0)) != []
    detector.update(SubnauticaState(connected=False))
    # Reconnecting into a bad situation seeds silently, and a quickload does too.
    assert detector.update(make_state(hp=10.0)) == []
    assert detector.update(make_state(hp=10.0, session_id="s2", food=1.0)) == []


def test_seeded_trouble_does_not_repeat():
    detector, _ = seeded(hp=10.0)
    assert detector.update(make_state(hp=10.0)) == []


def test_low_health_hysteresis():
    detector, _ = seeded()
    assert detector.update(make_state(hp=36.0)) == []
    events = detector.update(make_state(hp=35.0))
    assert kinds(events) == ["low_health"]
    assert events[0].priority == "critical"
    assert detector.update(make_state(hp=20.0)) == []
    assert detector.update(make_state(hp=59.0)) == []
    assert detector.update(make_state(hp=60.0)) == []
    assert kinds(detector.update(make_state(hp=30.0))) == ["low_health"]


def test_oxygen_low_then_critical_underwater_only():
    detector, _ = seeded()
    low = detector.update(make_state(o2=24.0))
    assert kinds(low) == ["low_oxygen"]
    assert low[0].priority == "notable"
    critical = detector.update(make_state(o2=11.0))
    assert critical[0].priority == "critical"
    assert detector.update(make_state(o2=10.0)) == []


def test_oxygen_ignored_when_in_base_vehicle_or_creative():
    detector, _ = seeded()
    assert detector.update(make_state(o2=5.0, base=BaseState(inside=True))) == []
    assert detector.update(make_state(o2=5.0, vehicle=make_vehicle())) == []
    creative, _ = seeded(game_mode="Creative")
    assert creative.update(make_state(game_mode="Creative", o2=5.0, hp=5.0, food=0.0)) == []


def test_hunger_thirst_skipped_in_freedom_but_hp_still_fires():
    detector, _ = seeded(game_mode="Freedom")
    events = detector.update(make_state(game_mode="Freedom", food=5.0, water=5.0, hp=10.0))
    assert kinds(events) == ["low_health"]


def test_low_food_and_water_latch():
    detector, _ = seeded()
    events = detector.update(make_state(food=25.0, water=24.0))
    assert kinds(events) == ["low_food", "low_water"]
    assert detector.update(make_state(food=20.0, water=20.0)) == []
    assert detector.update(make_state(food=50.0, water=50.0)) == []
    assert kinds(detector.update(make_state(food=10.0))) == ["low_food"]


def test_leviathan_damage_is_critical_with_cooldown():
    detector, clock = seeded()
    hit = raw("damage", "seamoth", "ReaperLeviathan", "Normal", "40", "1")
    events = detector.update(make_state(), (hit,))
    assert kinds(events) == ["leviathan_attack"]
    assert events[0].priority == "critical"
    assert "Reaper Leviathan" in events[0].data["summary"]
    assert detector.update(make_state(), (hit,)) == []
    clock.now += 21
    assert kinds(detector.update(make_state(), (hit,))) == ["leviathan_attack"]


def test_creature_attack_vs_vehicle_bump():
    detector, clock = seeded()
    bite = raw("damage", "player", "Stalker", "Normal", "10", "2")
    events = detector.update(make_state(), (bite,))
    assert kinds(events) == ["creature_attack"]
    assert events[0].priority == "notable"

    scrape = raw("damage", "seamoth", "none", "Collide", "6", "1")
    events = detector.update(make_state(), (scrape,))
    assert kinds(events) == ["vehicle_bump"]
    assert "scraped terrain" in events[0].data["summary"]
    assert events[0].data["ttl_s"] == 20

    clock.now += 50
    fish = raw("damage", "exosuit", "Boneshark", "Collide", "4", "1")
    events = detector.update(make_state(), (fish,))
    assert kinds(events) == ["vehicle_bump"]
    assert "Boneshark" in events[0].data["summary"]


def test_small_bumps_and_environmental_damage_are_ignored():
    detector, _ = seeded()
    soft = raw("damage", "seamoth", "none", "Collide", "0.5", "1")
    acid = raw("damage", "player", "none", "Acid", "5", "1")
    player_collide = raw("damage", "player", "none", "Collide", "9", "1")
    assert detector.update(make_state(), (soft, acid, player_collide)) == []


def test_cyclops_welcome_variants_and_cooldown():
    detector, clock = seeded()
    welcome = raw("voice", "Welcome aboard, Captain.", "cyclops_welcome_issue")
    events = detector.update(make_state(), (welcome,))
    assert kinds(events) == ["cyclops_welcome"]
    assert "Welcome aboard, Captain." in events[0].data["facts"][0]
    assert "problem" in events[0].data["facts"][0]
    assert events[0].data["ttl_s"] == 20
    assert detector.update(make_state(), (welcome,)) == []
    clock.now += 121
    assert kinds(detector.update(make_state(), (welcome,))) == ["cyclops_welcome"]


def test_bridge_voice_is_not_a_welcome():
    detector, _ = seeded()
    assert detector.update(make_state(), (raw("voice", "Hull integrity low", "bridge"),)) == []


def test_cyclops_welcome_deferred_while_voice_plays():
    detector, _ = seeded()
    welcome = raw("voice", "Welcome aboard, Captain.", "cyclops_welcome")
    busy = QuietState(voice_playing=True)
    assert detector.update(make_state(quiet=busy), (welcome,)) == []
    flushed = detector.update(make_state())
    assert kinds(flushed) == ["cyclops_welcome"]
    assert detector.update(make_state()) == []


def test_quiet_defers_noncritical_and_passes_critical():
    detector, _ = seeded()
    paused = QuietState(paused=True)
    events = detector.update(
        make_state(quiet=paused, hp=10.0, food=5.0),
    )
    assert kinds(events) == ["low_health"]
    still_quiet = make_state(quiet=QuietState(subtitles_queued=True), hp=10.0, food=5.0)
    assert detector.update(still_quiet) == []
    flushed = detector.update(make_state(hp=10.0, food=5.0))
    assert kinds(flushed) == ["low_food"]


def test_pda_open_does_not_defer():
    detector, _ = seeded()
    events = detector.update(make_state(food=5.0, quiet=QuietState(pda_open=True)))
    assert kinds(events) == ["low_food"]


def test_deferred_events_expire():
    detector, clock = seeded()
    detector.update(make_state(food=5.0, quiet=QuietState(paused=True)))
    clock.now += 600
    assert detector.update(make_state(food=5.0)) == []


def land_state(**overrides) -> SubnauticaState:
    values = {
        "underwater": False,
        "motor_mode": "Walk",
        "equipment": EquipmentState(foots="Fins"),
    }
    values.update(overrides)
    return make_state(**values)


def test_fins_on_land_settles_then_respects_repeat():
    detector, clock = seeded()
    assert detector.update(land_state()) == []
    clock.now += 5
    assert detector.update(land_state()) == []
    clock.now += 2
    events = detector.update(land_state())
    assert kinds(events) == ["fins_on_land"]
    assert events[0].priority == "ambient"
    assert events[0].data["ttl_s"] == 25
    clock.now += 100
    assert detector.update(land_state()) == []
    # Leaving land and returning restarts the settle timer but not the repeat cooldown.
    detector.update(make_state())
    clock.now += 1
    detector.update(land_state())
    clock.now += 10
    assert detector.update(land_state()) == []
    clock.now += 1800
    assert kinds(detector.update(land_state())) == ["fins_on_land"]


def test_fins_not_on_land_when_in_base_vehicle_or_wrong_gear():
    detector, clock = seeded()
    for state in (
        land_state(base=BaseState(inside=True)),
        land_state(vehicle=make_vehicle()),
        land_state(equipment=EquipmentState(foots="None")),
        land_state(motor_mode="Dive"),
    ):
        detector.update(state)
        clock.now += 10
        assert detector.update(state) == []


def test_eating_rotten_and_reclaimed_water_are_normal_priority():
    detector, _ = seeded()
    water = raw("eat", "WaterFiltrationSuitWater", "Water", "0", "10", "0")
    events = detector.update(make_state(), (water,))
    assert kinds(events) == ["ate_food"]
    assert events[0].priority == "notable"
    assert "reclaimed water recycled by the stillsuit" in events[0].data["summary"]
    assert events[0].data["summary"].startswith("The captain drank")

    rotten = raw("eat", "CookedReginald", "Reginald", "10", "-2", "1")
    events = detector.update(make_state(), (rotten,))
    assert events[0].priority == "notable"
    assert events[0].data["rotten"] is True
    assert "rotten" in events[0].data["summary"]


def test_cooked_fish_is_notable_and_shares_cooldown_with_ambient_water():
    detector, clock = seeded()
    meal = raw("eat", "CookedBoomerang", "Boomerang", "21", "3", "0")
    water = raw("eat", "FilteredWater", "Filtered Water", "0", "20", "0")
    events = detector.update(make_state(), (meal,))
    assert kinds(events) == ["ate_food"]
    assert events[0].priority == "notable"
    assert events[0].data["summary"] == "The captain ate cooked boomerang."
    assert events[0].data["ttl_s"] == 15

    clock.now += 179
    assert detector.update(make_state(), (meal, water)) == []
    clock.now += 1
    events = detector.update(make_state(), (water,))
    assert kinds(events) == ["ate_food"]
    assert events[0].priority == "ambient"
    assert detector.update(make_state(), (meal,)) == []

    raw_fish = raw("eat", "Reginald", "Reginald", "25", "-8", "0")
    rotten = raw("eat", "CookedBoomerang", "Boomerang", "3", "-2", "1")
    reclaimed = raw("eat", "WaterFiltrationSuitWater", "Water", "0", "10", "0")
    events = detector.update(make_state(), (raw_fish, rotten, reclaimed))
    assert kinds(events) == ["ate_food"] * 3
    assert [event.priority for event in events] == ["notable"] * 3


def test_scan_dedupe_and_cooldown():
    detector, clock = seeded()
    scan = raw("scan", "Peeper", "Peeper", "0", "0", "1")
    events = detector.update(make_state(), (scan,))
    assert kinds(events) == ["scanned"]
    assert events[0].priority == "notable"
    assert events[0].data["ttl_s"] == 18
    assert detector.update(make_state(), (scan,)) == []
    clock.now += 6
    other = raw("scan", "Boomerang", "Boomerang", "0", "0", "1")
    assert detector.update(make_state(), (other,)) == []  # inside scan_cooldown_s
    clock.now += 20
    assert kinds(detector.update(make_state(), (other,))) == ["scanned"]


def test_leviathan_scan_is_high_and_ignores_cooldown():
    detector, _ = seeded()
    first = raw("scan", "Peeper", "Peeper", "0", "0", "1")
    detector.update(make_state(), (first,))
    reaper = raw("scan", "ReaperLeviathan", "Reaper Leviathan", "1", "3", "0")
    events = detector.update(make_state(), (reaper,))
    assert kinds(events) == ["scanned"]
    assert events[0].data["creature_tier"] == "leviathan"
    assert "Fragments unlocked: 1 of 3." in events[0].data["facts"]


def test_encyclopedia_unlock():
    detector, _ = seeded()
    events = detector.update(make_state(), (raw("encyclopedia", "Aurora", "The Aurora"),))
    assert kinds(events) == ["scanned"]
    assert "Databank entry unlocked: The Aurora." in events[0].data["facts"]


def test_invalid_encyclopedia_unlocks_do_not_consume_scan_cooldown():
    detector, _ = seeded()
    invalid = (
        raw("encyclopedia", "", "Ency_"),
        raw("encyclopedia", "", "Missing key"),
        raw("encyclopedia", "Aurora", "Ency_"),
        raw("encyclopedia", "Aurora", "Ency_Aurora"),
    )
    assert detector.update(make_state(), invalid) == []
    valid = raw("encyclopedia", "Aurora", "The Aurora")
    assert kinds(detector.update(make_state(), (valid,))) == ["scanned"]


def test_passive_leviathan_damage_is_ignored_and_scans_bypass_cooldown():
    detector, _ = seeded()
    first = raw("scan", "Peeper", "Peeper", "0", "0", "1")
    assert kinds(detector.update(make_state(), (first,))) == ["scanned"]
    for creature in ("Reefback", "SeaTreader"):
        collision = raw("damage", "seamoth", creature, "Collide", "8", "1")
        damage = raw("damage", "player", creature, "Normal", "10", "1")
        assert detector.update(make_state(), (collision, damage)) == []

        scan = raw("scan", creature, "", "0", "0", "1")
        events = detector.update(make_state(), (scan,))
        assert kinds(events) == ["scanned"]
        assert events[0].priority == "notable"
        assert events[0].data["creature_tier"] == "passive_leviathan"
        assert detector.update(make_state(), (scan,)) == []


def test_crush_depth_warning_and_exceeded():
    detector, _ = seeded(vehicle=make_vehicle())
    warn = detector.update(make_state(vehicle=make_vehicle(depth_m=176.0)))
    assert kinds(warn) == ["crush_depth"]
    assert warn[0].priority == "notable"
    boom = detector.update(make_state(vehicle=make_vehicle(depth_m=205.0)))
    assert boom[0].priority == "critical"
    assert boom[0].data["exceeded"] is True
    assert detector.update(make_state(vehicle=make_vehicle(depth_m=210.0))) == []
    assert detector.update(make_state(vehicle=make_vehicle(depth_m=100.0))) == []
    assert kinds(detector.update(make_state(vehicle=make_vehicle(depth_m=180.0)))) == [
        "crush_depth"
    ]


def test_cyclops_crush_depth_warns_when_known():
    detector, _ = seeded(cyclops=make_cyclops())
    # crush_depth_m defaults to 0.0 (unknown), so nothing fires.
    assert detector.update(make_state(cyclops=make_cyclops(), depth_m=400.0)) == []

    deep = make_cyclops(crush_depth_m=500.0)
    events = detector.update(make_state(cyclops=deep, depth_m=490.0))
    assert kinds(events) == ["crush_depth"]
    assert events[0].data["hull"] == "cyclops"


def test_cyclops_fire_and_leak_are_critical():
    detector, _ = seeded(cyclops=make_cyclops())
    events = detector.update(make_state(cyclops=make_cyclops(fires=2, leaks=1)))
    assert kinds(events) == ["cyclops_fire", "cyclops_leak"]
    assert {event.priority for event in events} == {"critical"}
    assert detector.update(make_state(cyclops=make_cyclops(fires=1, leaks=1))) == []
    assert detector.update(make_state(cyclops=make_cyclops())) == []
    assert kinds(detector.update(make_state(cyclops=make_cyclops(fires=1)))) == ["cyclops_fire"]


def test_low_vehicle_and_cyclops_power():
    detector, _ = seeded(vehicle=make_vehicle())
    events = detector.update(make_state(vehicle=make_vehicle(power=19.0)))
    assert kinds(events) == ["low_vehicle_power"]
    assert detector.update(make_state(vehicle=make_vehicle(power=30.0))) == []
    assert detector.update(make_state(vehicle=make_vehicle(power=45.0))) == []
    assert kinds(detector.update(make_state(vehicle=make_vehicle(power=10.0)))) == [
        "low_vehicle_power"
    ]

    cyclops_base = BaseState(inside=True, is_cyclops=True, power=100.0, max_power=1000.0)
    other, _ = seeded()
    events = other.update(make_state(base=cyclops_base))
    assert events[0].data["hull"] == "cyclops"


def test_biome_debounce_cooldown_and_priority():
    detector, clock = seeded()
    kelp = make_state(biome="Kelp_Forest")
    assert detector.update(kelp) == []
    clock.now += 3
    assert detector.update(kelp) == []
    clock.now += 2
    events = detector.update(kelp)
    assert kinds(events) == ["biome_entered"]
    assert events[0].priority == "notable"
    assert events[0].data["biome"] == "Kelp Forest"
    assert events[0].data["ttl_s"] == 20

    # Flicker back to the starting biome inside its repeat window: no event.
    shallows = make_state(biome="safeShallows_Grass")
    detector.update(shallows)
    clock.now += 5
    assert detector.update(shallows) == []


def test_lifepod_is_ignored_during_kelp_forest_transition():
    detector, clock = seeded()
    lifepod = make_state(biome="Lifepod")
    kelp = make_state(biome="kelpForest")
    assert detector.update(lifepod) == []
    clock.now += 5
    assert detector.update(lifepod) == []

    assert detector.update(kelp) == []
    clock.now += 2
    assert detector.update(lifepod) == []
    clock.now += 2
    events = detector.update(kelp)
    assert kinds(events) == ["biome_entered"]
    assert events[0].data["biome"] == "Kelp Forest"

    clock.now += 601
    assert detector.update(lifepod) == []
    clock.now += 5
    assert detector.update(lifepod) == []
    assert detector.update(kelp) == []
    clock.now += 5
    assert detector.update(kelp) == []


def test_biome_flicker_is_debounced():
    detector, clock = seeded()
    detector.update(make_state(biome="kelp"))
    clock.now += 1
    detector.update(make_state(biome="safeShallows"))
    clock.now += 10
    assert detector.update(make_state(biome="safeShallows")) == []


def test_void_and_extreme_biomes_are_high_priority():
    detector, clock = seeded()
    for biome in ("void", "lostRiver_Corridor"):
        detector.update(make_state(biome=biome))
        clock.now += 5
        events = detector.update(make_state(biome=biome))
        assert kinds(events) == ["biome_entered"]
        assert events[0].priority == "notable"
        assert events[0].data["danger"] == "extreme"
        clock.now += 1


def test_unknown_biome_still_reported():
    detector, clock = seeded()
    detector.update(make_state(biome="MysteryZone"))
    clock.now += 5
    events = detector.update(make_state(biome="MysteryZone"))
    assert events[0].data["biome"] == "MysteryZone"
    assert events[0].data["danger"] == "unknown"


def test_event_shape_has_stable_unique_ids():
    detector, _ = seeded()
    events = detector.update(make_state(food=5.0, water=5.0))
    ids = [event.data["id"] for event in events]
    assert len(set(ids)) == 2
    assert all(isinstance(event.data["ttl_s"], int | float) for event in events)
    assert all(event.data["facts"] for event in events)
    assert events[0].timestamp.tzinfo is not None
    assert replace(make_state(), connected=True).connected
