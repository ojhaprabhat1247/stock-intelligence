"""Execution buckets use final actions; legacy ranking remains an explicit audit."""


def execution_buckets(records, upstream_blocks=()):
    buckets={key:[] for key in ("ready","wait","avoid","no_setup","blocked")}
    seen=set()
    for record in records:
        symbol=record.get("symbol")
        if symbol in seen:
            continue
        seen.add(symbol)
        state=record.get("decision_state", "BLOCK")
        key=("ready" if state=="BUY_READY" else "blocked" if state=="BLOCK" else
             "avoid" if state=="AVOID" else "no_setup" if state=="NO_VALID_SETUP" else "wait")
        buckets[key].append(record)
    for block in upstream_blocks:
        if block.get("symbol") not in seen:
            buckets["blocked"].append({**block,"decision_state":"BLOCK","execution_status":"BLOCK"})
            seen.add(block.get("symbol"))
    return buckets
