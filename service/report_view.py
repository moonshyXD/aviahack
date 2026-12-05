"""Outbound report projection. Original documents and the internal review journal stay local."""
import json
import re
from collections import defaultdict
from pathlib import Path

from agent.disclosure import DOC, OBJECTS, SECTION, technical_text

HIDDEN = "[Фрагмент скрыт при выгрузке]"
RULES = {
    "peer_bound": "Сопоставление формулировок предела в инструкциях",
    "peer_instructions": "Несовместимые требования инструкций в одной области применения",
    "general_interval": "Общий срок из применимого регламента",
    "applicable_requirement": "Применимое требование к тому же объекту и параметру",
    "explicit_exception": "Явное исключение для того же объекта и исполнения",
    "missing_evidence": "Недостаточно оснований для однозначного выбора",
    "norm_limits": "Проверка совместимости ограничений к одному объекту",
    "norm_priority": "Иерархия документов по установленному приоритету нормы",
    "current_reference": "Проверка ссылки по действующей редакции",
    "obsolete_reference": "Ссылка на заменённую редакцию",
}
TYPES = dict(numeric="числовое значение", units="единицы измерения", dates="даты и сроки",
             terminology="терминология", modality="обязательность", revision="редакция")
CODES = set(RULES) | set(TYPES) | set("""
compatible conflict needs_expert review low medium high info deepseek template
decision_changed instruction_removed new_finding evidence_lost norm_comparison_removed
accepted rejected modified referred user corpus unknown
""".split())
ORIGINALS = json.loads(Path(__file__).with_name("easa_originals.json").read_text())
PUBLIC_METADATA = {r[k] for r in ORIGINALS.values() for k in ("source_url", "title")}
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?", re.ASCII)


# Fields used by paragraphs(). Drop the search trace, raw model output and other
# internal data before walking the saved run, including for large corpus searches.
READABLE_FIELDS = frozenset("""
report run_id parent_run_id analysis_date files decisions name pages documents doc_id section_id version source_file
title source_url observed_at provenance_kind sha256 findings case_id type severity confidence reason rule_id
verdict proposal recommended_months expert_review required question evidence quote scope_quote alerts before after
action created_at editor original_text before_text after_text analysis_mode llm_extraction provider model calls verified
coverage total_sections recognized empty_reason description condition unprocessed page warnings snapshot
comparison uploads publication corpus_files key
""".split())


def matched(pattern, value):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


class ReportView:
    def __init__(self, saved):
        self.aliases = {}
        # The registry returns events in sequence order for this run.
        self.latest = {event["case_id"]: event for event in saved.get("decisions", ())}
        by_file = defaultdict(set)
        report = saved["report"]
        sources = [*saved.get("files", ()), *report.get("documents", ())]
        sources.extend(e for f in report.get("findings", ()) for e in f.get("evidence", ()))
        ids = set()
        for source in sources:
            doc = source.get("doc_id")
            if isinstance(doc, str) and doc:
                ids.add(doc)
                if name := source.get("source_file") or source.get("name"):
                    by_file[name].add(doc)
        for doc in sorted(ids):
            self.document(doc)
        self.file_ids = {name: next(iter(docs)) for name, docs in by_file.items() if len(docs) == 1}

    def document(self, value):
        if not isinstance(value, str) or not value:
            return None
        if matched(DOC, value):
            return value
        return self.aliases.setdefault(value, f"Документ {len(self.aliases) + 1}")

    def file(self, value):
        if not isinstance(value, str) or not value:
            return None
        stem, dot, ext = value.rpartition(".")
        public_id = self.file_ids.get(value)
        if dot and ext.lower() in {"pdf", "docx", "txt"}:
            return self.document(public_id or stem) + "." + ext.lower()
        return self.document(public_id or value)

    def case(self, value):
        doc, _, section = value.partition("/")
        if SECTION.fullmatch(section):
            return self.document(doc) + "/" + section
        return matched(SECTION, value) or self.document(value)

    def readable(self, value, key=""):
        """Only scalar fields consumed by the readable report may release strings."""
        if key == "editor":
            return "Редактор"
        if isinstance(value, dict):
            if key == "pages":
                return {k: v for k, v in value.items() if matched(SECTION, k) and type(v) is int and v > 0}
            return {k: self.readable(v, k) for k, v in value.items() if k in READABLE_FIELDS}
        if isinstance(value, list) and key in {"verified", "uploads"}:
            return [None] * len(value)
        if isinstance(value, list):
            return [self.readable(v, key) for v in value]
        if value is None or value == "":
            return value
        if not isinstance(value, str):
            if key == "required" and type(value) is bool:
                return value
            if key in {"calls", "page", "total_sections", "recommended_months"} and type(value) is int and 0 <= value <= 1_000_000:
                return value
            return HIDDEN
        if key in {"name", "source_file", "key"}:
            return self.file(value)
        if key == "doc_id":
            return self.document(value)
        if key == "case_id":
            return self.case(value)
        if key == "section_id":
            return matched(SECTION, value) or HIDDEN
        if key == "version":
            return value if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3})?|[0-9]{4}-[0-9]{2}-[0-9]{2}", value) else HIDDEN
        if key in {"analysis_date", "created_at", "observed_at"}:
            return matched(DATE, value)
        if key in {"run_id", "parent_run_id"}:
            return value if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value) else None
        if key == "sha256":
            return value if re.fullmatch(r"[0-9a-f]{64}", value) else None
        if key in {"source_url", "title"}:
            return value if value in PUBLIC_METADATA else None
        if key in {"type", "rule_id", "severity", "confidence", "action", "provenance_kind",
                   "analysis_mode", "provider", "verdict", "reason"} and value in CODES:
            return value
        return technical_text(value) or HIDDEN

    def rows(self, finding):
        if finding.get("rule_id") in {"peer_instructions", "peer_bound"}:
            evidence = finding["evidence"]
            for i, j in finding["comparison_pairs"]:
                yield from self.pair_rows(finding, [evidence[i], evidence[j]], (1,))
        else:
            yield from self.pair_rows(finding, finding.get("evidence") or [], finding.get("basis_indices"))

    def pair_rows(self, finding, evidence, basis_indices):
        first = evidence[0] if evidence else {}
        rule = finding.get("rule_id")
        rule_label = RULES.get(rule)
        priority = [self.document(doc) for doc in finding.get("priority_documents", ()) if doc]
        if priority and rule_label:
            rule_label += ". Приоритет: " + ", ".join(priority)
        rest = evidence[1:]
        if basis_indices:
            others = [evidence[i] for i in dict.fromkeys(basis_indices) if 0 < i < len(evidence)]
        elif rule in {"norm_limits", "norm_priority"}:
            others = [e for e in rest if e.get("doc_id") != first.get("doc_id")]
        else:
            roles = {"explicit_exception": {"exception"}, "obsolete_reference": {"edition"},
                     "current_reference": {"edition", "general_requirement"}}.get(rule, {"general_requirement"})
            others = [e for e in rest if e.get("role") in roles]
            if rule == "missing_evidence" and any(e.get("role") == "different_parameter" for e in rest):
                others = []
            # Old reports may list several norms without identifying which one won.
            if len(others) > 1 and rule not in {"current_reference", "obsolete_reference"}:
                others = []
        obj = finding.get("object_id")
        if not obj:
            m = re.search(r"\bобъект\s*[: ]\s*([^.!?\n]+)", first.get("quote", ""), re.I)
            obj = m[1].strip() if m else None
        obj = obj if isinstance(obj, str) and obj.lower() in OBJECTS else None
        verdict = finding.get("verdict")
        proposal = technical_text(finding.get("proposal"))
        months = finding.get("recommended_months")
        if not proposal and verdict == "conflict" and type(months) is int and 0 <= months <= 9999:
            proposal = f"Указать срок {months} мес."
        review = finding.get("expert_review") or {}
        if verdict == "compatible":
            proposal = "Совместимо." if review.get("required") else "Совместимо. Изменения не требуются."
        elif verdict == "needs_expert":
            proposal = ""
        elif not proposal:
            proposal = "Расхождение."
            if finding.get("proposal"):
                proposal += " Формулировка правки скрыта при выгрузке."
        if review.get("required") or verdict == "needs_expert":
            instruction = ("Эксперту нужно подтвердить приоритет документов." if review.get("reason_code") == "uncertain_authority"
                           else "Требуется решение эксперта.")
            proposal = (proposal + " " + instruction).strip()
        decision = self.latest.get(finding.get("case_id"), {})
        action = decision.get("action")
        if action in {"accepted", "modified"}:
            latest = technical_text(decision.get("after_text")) or HIDDEN
            proposal = ("Редактор принял правку. " if action == "accepted" else "Редактор изменил формулировку. ") + latest
        elif action == "rejected":
            proposal = "Редактор отклонил правку."
        elif action == "referred":
            proposal = "Редактор передал пункт эксперту."
        if action in {"accepted", "modified", "rejected", "referred"} and review.get("required"):
            proposal += " Правило сверки требует решения эксперта."
        if len(others) > 1 or (len(rest) > 1 and (not others or rule in {"norm_limits", "norm_priority"})):
            proposal = "Решение по совокупности оснований. " + proposal
        for other in others or [{}]:
            yield dict(doc_a=self.document(first.get("doc_id")), section_a=matched(SECTION, first.get("section_id")),
                       doc_b=self.document(other.get("doc_id")), section_b=matched(SECTION, other.get("section_id")),
                       object=obj, type=TYPES.get(finding.get("type")), rule_applied=rule_label,
                       unification=proposal, quote_a=technical_text(first.get("quote")) or (HIDDEN if first.get("quote") else None),
                       quote_b=technical_text(other.get("quote")) or (HIDDEN if other.get("quote") else None))
