"""Check saved CLI replays against the original five-document QA oracle."""

import argparse
import json
from pathlib import Path

from compound_qa.reproduce import HERE, transform


def verify(report, oracle, version, mode):
    remaining = list(report["findings"])
    for case in oracle["cases"]:
        expected = case | ((case["v2_override"] or {}) if version == 2 else {})
        target, index = case["instruction"]
        locator = oracle["quote_locations"][target][index]["quote"]
        doc, section = target.split("/")
        candidates = [f for f in remaining if f["evidence"][0]["doc_id"] == doc.split("-")[0]
                      and f["evidence"][0]["section_id"] == section]
        if len(candidates) > 1:
            word = locator.split()[0].casefold()
            candidates = [f for f in candidates if word in f["evidence"][0]["quote"].casefold()]
        assert len(candidates) == 1, (case["key"], candidates)
        finding, = candidates
        remaining.remove(finding)
        assert (finding["verdict"], finding["expert_review"]["required"]) == (
            expected["verdict"], expected["expert"]), case["key"]
        if expected["recommended_months"] is not None:
            assert str(expected["recommended_months"]) in (finding["proposal"] or ""), case["key"]
        proofs = finding["evidence"][1:]
        for point, position in expected["basis"]:
            norm_quote = oracle["quote_locations"][f"R87-v{version}/{point}"][position]["quote"]
            if mode == "words":
                norm_quote = transform(norm_quote, mode)
            assert any(e["section_id"] == point and str(e["version"]) == str(version) and
                       e["doc_id"] == "R87" and (e["quote"] in norm_quote or norm_quote in e["quote"])
                       for e in proofs), (case["key"], point)
        for evidence in finding["evidence"]:
            name = Path(evidence["source_file"]).name
            if mode == "file_order":
                name = name.split("-", 1)[1]
            source = transform((HERE / "documents" / name).read_text(), mode)
            assert evidence["quote"] in source and evidence.get("scope_quote", "") in source, case["key"]
    assert not remaining, remaining


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    folder = parser.parse_args().observations
    oracle = json.loads((HERE / "oracle.json").read_text())
    for path in sorted(folder.glob("*.json")):
        report = json.loads(path.read_text())
        version = 1 if path.stem in {"first", "repeat"} or path.stem.endswith("-old") else 2
        mode = path.stem.split("-")[0]
        verify(report, oracle, version, mode)
        if path.stem in {"revision", "worker-new"}:
            event, = report["alerts"]
            assert event["reason"] == "decision_changed" and "хран" in event["after"]["evidence"][0]["quote"].casefold()
            assert (report["work"]["checked"], report["work"]["reused_findings"]) == (1, 9)
        if path.stem == "revision":
            assert report["equivalent"]
        print(path.stem, len(report["findings"]), "PASS")
