"""Resolve only eligible, unambiguous response graphs; no recursive traversal."""


def resolve_responses(effective, unverified_targets):
    times = {key: entry["event_time"] for key, entry in effective.items()}
    # These targets passed time/identity/lifecycle validation but are UNVERIFIED.
    # They never enter directional aggregation themselves.
    times.update({key: value for key, value in unverified_targets.items() if key not in times})
    edges, adjacent, incoming = {}, {}, {}
    unresolved = set()
    for key, entry in effective.items():
        claim = entry["claim"]
        if claim.relationship == "NONE":
            continue
        target = claim.target_event_id
        if target not in times:
            unresolved.add(key)
            continue
        edges[key] = target
        adjacent.setdefault(key, set()).add(target)
        adjacent.setdefault(target, set()).add(key)
        incoming.setdefault(target, set()).add(key)

    ambiguous = {target for target, responses in incoming.items()
                 if sum(times[response] > times[target] for response in responses) > 1}
    cyclic, visited = set(), set()
    for start in sorted(edges):
        path, positions, current = [], {}, start
        while current in edges and current not in visited:
            if current in positions:
                cyclic.update(path[positions[current]:])
                break
            positions[current] = len(path)
            path.append(current)
            current = edges[current]
        visited.update(path)

    components, blocked, seen = [], set(), set()
    for start in sorted(ambiguous | cyclic):
        if start in seen:
            continue
        pending, component = [start], set()
        while pending:
            node = pending.pop()
            if node in component:
                continue
            component.add(node)
            pending.extend(adjacent.get(node, ()))
        seen.update(component)
        blocked.update(component)
        components.append({"event_ids": sorted(component),
                           "reasons": (["CYCLIC_RESPONSE_COMPONENT"] if component & cyclic else [])
                           + (["COMPETING_RESPONSE_COMPONENT"] if component & ambiguous else [])})
    unresolved.update(blocked)
    for response, target in edges.items():
        if times[response] <= times[target]:
            unresolved.add(response)
    # An invalid response cannot ground a later response chain. Its valid
    # original remains effective unless independently replaced by an eligible edge.
    pending = list(unresolved)
    while pending:
        for dependent in incoming.get(pending.pop(), ()):
            if dependent not in unresolved:
                unresolved.add(dependent)
                pending.append(dependent)
    replaced = {target for response, target in edges.items()
                if response not in unresolved and target not in unresolved}
    return replaced, unresolved, components
