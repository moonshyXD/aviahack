import argparse
import csv
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
from time import perf_counter

from agent.mcp_corpus import CorpusClient
from corpus_mcp.ranking import CONFIGS, DIAGNOSTICS


ROOT = Path(__file__).resolve().parent


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def measure(client, snapshot, variant, query, **kwargs):
    started = perf_counter()
    hits = client.call("search_fragments", snapshot=snapshot, variant=variant, query=query, limit=10, **kwargs)["hits"]
    return [h["id"] for h in hits], (perf_counter() - started) * 1000


def summarize(records, expected):
    positive = [r for r in records if expected[r["q"]] and not r["exact"]]
    result = {}
    for k in (5, 10):
        result[f"all{k}"] = sum(expected[r["q"]] <= set(r["ids"][:k]) for r in positive) / len(positive)
    result["p5"] = sum(len(expected[r["q"]] & set(r["ids"][:5])) / 5 for r in positive) / len(positive)
    result["first"] = sum(bool(set(r["ids"][:1]) & expected[r["q"]]) for r in positive) / len(positive)
    times = sorted(r["ms"] for r in positive)
    result["p95_ms"] = times[math.ceil(.95 * len(times)) - 1]
    result["exact_ok"] = all(set(r["ids"]) == expected[r["q"]] for r in records if r["exact"])
    negative = [r for r in records if not expected[r["q"]] and not r["exact"]]
    result["empty_free"] = sum(not r["ids"] for r in negative) / len(negative)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--diagnostic-grid", action="store_true", help="Run historical controls separately from the locked selection.")
    args = parser.parse_args()
    configs = DIAGNOSTICS if args.diagnostic_grid else CONFIGS
    prefix = "supplement-" if args.diagnostic_grid else ""
    args.out.mkdir(exist_ok=True, parents=True)
    os.environ["CORPUS_MCP_ALIAS"] = "aviation-corpus-benchmark"
    labels = list(csv.DictReader((ROOT / "labels.tsv").open(), delimiter="\t"))
    manifest = json.loads((args.out / "manifest.json").read_text())
    ids = {f"{r['doc_id']}:{r['address']['page']}": r["id"] for r in manifest["fragments"] if r["latest_observed"]}
    expected = [{ids[a] for a in row["required"].split(",") if a} for row in labels]
    summary = {"labels_sha256": sha(ROOT / "labels.tsv"), "manifest_sha256": sha(args.out / "manifest.json"),
               "repeats": 2, "variants": list(configs), "splits": {}}
    rng = random.Random(13871)
    with CorpusClient() as client:
        pin = client.call("open_snapshot")
        if pin["snapshot"] != manifest["benchmark"] or pin["fragments"] != manifest["fragments"]:
            raise ValueError("Benchmark generation or members changed")
        for split in ("dev", "holdout"):
            indices = [i for i, row in enumerate(labels) if row["split"] == split]
            names = list(configs)
            rng.shuffle(names)
            results = {}
            with (args.out / (prefix + split + ".jsonl")).open("w") as stream:
                for pos, name in enumerate(names):
                    measure(client, pin["snapshot"], name, "aviation document publication")
                    trials = []
                    for repeat in range(2):
                        order = indices.copy()
                        rng.shuffle(order)
                        for i in order:
                            row = labels[i]
                            hits, elapsed = measure(client, pin["snapshot"], name, row["query"])
                            trials.append({"q": i, "exact": row["family"].startswith("exact"), "repeat": repeat,
                                           "ids": hits, "ms": elapsed})
                    result = summarize(trials, expected)
                    results[name] = result
                    stream.write(json.dumps({"variant": name, "trials": trials}) + "\n")
                    stream.flush()
                    print(split, pos + 1, len(names), name, round(result["all10"], 3), flush=True)
            summary["splits"][split] = results
            if split == "dev" and not args.diagnostic_grid:
                admissible = [n for n in names if results[n]["exact_ok"]]
                winner = min(admissible, key=lambda n: (-results[n]["all10"], results[n]["p95_ms"], n))
                summary["dev_winner"] = winner
                (args.out / "dev-selection.json").write_text(json.dumps({"winner": winner, "dev_sha256": sha(args.out / "dev.jsonl")}))
    if args.diagnostic_grid:
        (args.out / "supplement-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        return
    holdout = summary["splits"]["holdout"]
    passed = holdout[winner]["exact_ok"] and holdout[winner]["all10"] >= holdout["bm25"]["all10"]
    summary["selected"] = winner if passed else "bm25"
    summary["holdout_gate_passed"] = passed
    summary["raw_sha256"] = {s: sha(args.out / (s + ".jsonl")) for s in ("dev", "holdout")}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
