from collections import Counter
from statistics import median

from agent import run
from fixtures import AS_OF, CASES, USER, select


def evaluate():
    totals = Counter(unsupported=0)
    times = []
    for query, ids, expected in CASES:
        result = run(query, select(ids), AS_OF, USER)
        p = result["profile"]
        times.append(result["latency_ms"])
        totals["routes"] += 1
        totals["correct_routes"] += int(p.keys() == expected.keys())
        for field, value in expected.items():
            totals["decisions"] += 1
            totals["correct_decisions"] += int(
                field in p and p[field].get("value") == value
            )
        for field, entry in p.items():
            if "value" in entry:
                totals["unsupported"] += int(
                    expected.get(field) != entry["value"] or not entry.get("evidence")
                )
    return {**totals, "median_ms": round(median(times), 4), "api_calls": 0}


if __name__ == "__main__":
    print(evaluate())
