"""Fresh layout/identity variants of independently labelled cases. No product imports."""
from copy import deepcopy
import re


def variant(original, seed):
    case = deepcopy(original)
    case["id"] += f"-variant-{seed}"
    revision = case.get("revision")
    names = list(case["documents"])
    if revision:
        names.append(revision["name"])
    renamed = {name: f"пакет-{seed}-{name}" for name in names}
    def rewrite(text):
        # Only header layout changes. Body text and all original evidence anchors stay intact.
        text = re.sub(r"(?m)^Объект:", ["Объект контроля:", "Изделие:", "Объект проверки:"][seed % 3], text)
        text = re.sub(r"(?m)^Основание:", ["Нормативное основание:", "Ссылочный документ:", "Основание:"][seed % 3], text)
        text = text.replace("\r\n", "\n")
        text = text.replace("\n", "\r\n" if seed % 2 else "\n")
        return text + ("\n" * (1 + seed % 3))

    def relabel(rows):
        for row in rows:
            row["file"] = renamed[row["file"]]
            for evidence in row.get("evidence", []):
                evidence[0] = renamed[evidence[0]]

    case["documents"] = {renamed[n]: rewrite(t) for n, t in reversed(case["documents"].items())}
    relabel(case["expected"])
    if revision:
        revision["name"] = renamed[revision["name"]]
        if revision.get("replace"):
            revision["replace"] = renamed[revision["replace"]]
        revision["text"] = rewrite(revision["text"])
        relabel(revision["expected"])
        for event in revision["alerts"]:
            event[0] = renamed[event[0]]
    return case
