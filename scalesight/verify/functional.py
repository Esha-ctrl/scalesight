"""Functional check of a fixed app: every endpoint still answers as the original did.

An answer passes when it has the same status and its JSON keeps the original's structure: fields may be
dropped (that is what a fix for over-fetching does) but none added, renamed or retyped, and a list the
original returned with items is not empty.
"""

import json


def shape(body: bytes) -> object:
    """The structure of a JSON answer: keys and value types, a list by its first item; "text" if not JSON."""
    try:
        value = json.loads(body)
    except ValueError:
        return "text"

    def of(value: object) -> object:
        if isinstance(value, dict):
            return {key: of(item) for key, item in value.items()}
        if isinstance(value, list):
            return [of(value[0])] if value else []
        return type(value).__name__

    return of(value)


def fits(new: object, old: object) -> bool:
    """Does the fixed app's structure keep the original's (fields may be dropped, nothing else changes)?"""
    if isinstance(old, dict):
        return isinstance(new, dict) and all(key in old and fits(item, old[key]) for key, item in new.items())
    if isinstance(old, list):
        return isinstance(new, list) and bool(new) == bool(old) and (not new or fits(new[0], old[0]))
    return new == old or "NoneType" in (new, old)


def differences(fixed: dict[str, list], original: dict[str, list]) -> list[str]:
    """Endpoints whose answer (status, shape) does not pass, with the reason."""
    found = []
    for endpoint, (status, structure) in original.items():
        if endpoint not in fixed:
            found.append(f"{endpoint}: no longer answered")
            continue
        new_status, new_structure = fixed[endpoint]
        if new_status != status:
            found.append(f"{endpoint}: status {new_status}, was {status}")
        elif not fits(new_structure, structure):
            found.append(f"{endpoint}: the answer's structure changed")
    return found
