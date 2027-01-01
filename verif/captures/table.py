"""The counts of the README's table, from the results in sim_build/results of the last runs.

A capture is equal when every wire of it that was played is equal. A wire that never moves is not played. What was
found and skipped comes from `catalogue.py CLONE`.
"""
import json

import catalogue
import fetch

result, order = {}, []
for case in catalogue.cases():
    file = fetch.BUILD / "results" / (fetch.stem(case) + ".json")       # the negative controls have a suffix
    if file.exists():
        one = json.loads(file.read_text())
        key = one["protocol"], one["path"]
        result[key] = result.get(key, True) and not one["differences"]
        if one["protocol"] not in order:
            order.append(one["protocol"])

print("| protocol | played | equal | different |")
print("|---|--:|--:|--:|")
for protocol in order:
    mine = [equal for (name, _), equal in result.items() if name == protocol]
    print(f"| {protocol} | {len(mine)} | {sum(mine)} | {len(mine) - sum(mine)} |")
