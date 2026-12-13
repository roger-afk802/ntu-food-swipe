"""Explainable, static public-pedestrian policy for raw OSM tags."""

from collections.abc import Mapping
from dataclasses import dataclass

POLICY_VERSION = "pedestrian-public-v1"
ALLOWED = frozenset({"yes", "designated", "permissive", "official"})
RESTRICTED = frozenset({
    "no", "private", "customers", "destination", "permit", "delivery",
    "agricultural", "forestry", "use_sidepath", "dismount",
})
PASSABLE_BARRIERS = frozenset({"no", "entrance", "bollard", "kerb", "stile", "cycle_barrier"})
SOLID_BARRIERS = frozenset({"wall", "fence", "hedge"})
DIRECTIONS = ("forward", "backward")
CONDITIONAL_KEYS = frozenset({
    "access:conditional", "foot:conditional", "oneway:foot:conditional",
    "foot:forward:conditional", "foot:backward:conditional",
    "access:forward:conditional", "access:backward:conditional",
    "locked:conditional", "barrier:conditional", "opening_hours",
})


@dataclass(frozen=True)
class Decision:
    forward: bool
    backward: bool
    unknown: bool
    reasons: tuple[str, ...]

    @property
    def public_passage(self) -> bool:
        return self.forward or self.backward


def _permission(key: str, value: str) -> Decision:
    allowed = value in ALLOWED
    return Decision(allowed, allowed, not allowed and value not in RESTRICTED, (f"{key}={value}",))


def _conditional(tags: Mapping[str, str]) -> Decision | None:
    keys = sorted(CONDITIONAL_KEYS.intersection(tags))
    if keys:
        return Decision(False, False, True, tuple(f"conditional:{key}" for key in keys))
    return None


def way_policy(tags: Mapping[str, str]) -> Decision:
    """Orient against original OSM way order. Conflicting explicit bans win."""
    conditional = _conditional(tags)
    if conditional:
        return conditional
    if tags.get("foot") == "no":
        return Decision(False, False, False, ("foot=no",))

    oneway = tags.get("oneway:foot", "no")
    if oneway not in {"yes", "no", "-1"}:
        return Decision(False, False, True, (f"oneway:foot={oneway}",))

    permissions = []
    reasons = set()
    for direction in DIRECTIONS:
        key = next((key for key in (f"foot:{direction}", "foot",
                                    f"access:{direction}", "access") if key in tags), None)
        if key:
            decision = _permission(key, tags[key])
        elif tags.get("service") == "driveway":
            decision = Decision(False, False, True, ("driveway_access_unknown",))
        else:
            decision = Decision(True, True, False, ("walk_preset_assumed",))
        permissions.append(decision)
        reasons.update(decision.reasons)

    if "oneway:foot" in tags:
        reasons.add(f"oneway:foot={oneway}")
    if tags.get("oneway") not in (None, "no") or tags.get("junction") == "roundabout":
        reasons.add("generic_direction_ignored")
    return Decision(
        permissions[0].forward and oneway != "-1",
        permissions[1].backward and oneway != "yes",
        any(decision.unknown for decision in permissions),
        tuple(sorted(reasons)),
    )


def node_policy(tags: Mapping[str, str]) -> Decision:
    """An explicitly restricted or uncertain barrier blocks incident segments."""
    conditional = _conditional(tags)
    if conditional:
        return conditional
    if tags.get("locked") not in (None, "no", "false", "0"):
        return Decision(False, False, tags["locked"] != "yes", (f"locked={tags['locked']}",))
    if any(key in tags for key in ("foot:forward", "foot:backward", "oneway:foot",
                                   "access:forward", "access:backward")):
        # A node has no original way orientation, so its direction is ambiguous.
        return Decision(False, False, True, ("node_direction_unknown",))
    for key in ("foot", "access"):
        if key in tags:
            return _permission(key, tags[key])
    barrier = tags.get("barrier", "no")
    if barrier in SOLID_BARRIERS:
        return Decision(False, False, False, (f"barrier={barrier}",))
    if barrier not in PASSABLE_BARRIERS:
        return Decision(False, False, True, (f"barrier_unknown:{barrier}",))
    if barrier != "no":
        return Decision(True, True, False, (f"barrier={barrier}",))
    reason = "crossing_node" if tags.get("highway") == "crossing" else "node_no_restriction"
    return Decision(True, True, False, (reason,))
