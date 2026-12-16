"""Keep conclusions until something they depend on changes."""
from .models import ValidationError


def reconcile(state, document):
    """Split cached conclusions into reusable and invalidated, then record new ones.

    "current" maps each dependency (file path, policy, discussion, head) to the
    identifier it has now, such as a blob SHA. A dependency missing from
    "current" counts as changed: unknown is not the same as unchanged.
    """
    current = document.get("current")
    if not isinstance(current, dict):
        raise ValidationError("current must be an object")
    cache = state.setdefault("evidence_cache", {})
    reusable, invalidated = [], []
    for key, entry in sorted(cache.items()):
        changed = sorted(name for name, value in entry["depends"].items() if current.get(name) != value)
        if changed:
            invalidated.append({"key": key, "changed": changed})
        else:
            reusable.append({"key": key, "conclusion": entry["conclusion"]})
    for item in invalidated:
        del cache[item["key"]]
    for item in document.get("record", []):
        names = item.get("depends")
        if names and "policy" in current:
            names = sorted(set(names) | {"policy"})
        if not names or any(name not in current for name in names):
            raise ValidationError("each record needs depends entries that appear in current")
        cache[item["key"]] = {"conclusion": item["conclusion"],
                              "depends": {name: current[name] for name in names}}
    return {"schema_version": 1, "reusable": reusable, "invalidated": invalidated}
