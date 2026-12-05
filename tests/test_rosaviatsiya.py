"""Russian AD citations, conditional scope and comparison through the document pipeline."""
import tempfile
import unittest
from pathlib import Path

from agent.adapters import GrammarExtractor, LocalSnapshot, ScopeSearch, read_knowledge
from agent.document_input import document_record
from agent.disclosure import SECTION
from agent.rosaviatsiya_pdf import rosaviatsiya_record
from agent.usecases import Analyzer
from service.analyze_worker import load_run, save_run

PAGES = [
    "ДИРЕКТИВА ЛЕТНОЙ ГОДНОСТИ\n22 мая 2019 года № 2019-322-03\nПрименимость - самолеты RRJ-95\nПРЕДЛАГАЕМ:\n"
    "1. Начиная с 15.06.2019, на еженедельных формах ТО WY-Check/8 DY\n"
    "на ВС RRJ-95 зав. № 95030, 95037 и с № 95116 по № 95220 выполнять осмотры\n"
    "серёг рельсов и подшипников навески секций 2, 3 и 4 предкрылка левой и правой ОЧК "
    "в соответствии с положениями п. 4. Б. (2) и (6) работ РЭ № 57-43-00-220-802 до "
    "внедрения сервисного бюллетеня № 57-00451-БД «Крыло - Замена серёг навески предкрылка».\n"
    "2. В случае обнаружения трещины\n1\n",
    "продолжение пункта 2.\n1) В случае частичной замены\n2) В случае полной замены\n"
    "Таблица 1.\n3 деталь\n3 другая деталь\n2\n",
]
PROGRAMME = """Выписка из учебной программы технического обслуживания
Тип воздушного судна: RRJ-95
Заводской номер: 95030
Дата программы: 15 июня 2019 года
Основание для сверки: директива Росавиации № 2019-322-03 от 22 мая 2019 года, пункт 1.
Состояние на дату программы: сервисный бюллетень по замене серёг навески предкрылка ещё не внедрён.

1. Осмотр серёг рельсов и подшипников навески секций 2, 3 и 4 предкрылка левой и правой ОЧК проводить на каждой еженедельной форме ТО WY-Check/8 DY.
"""


class RussianDirective(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "Программа.txt"
        self.directive = rosaviatsiya_record(PAGES, "Оригинал.pdf")
        self.engine = Analyzer(read_knowledge(Path("docs/agent")), GrammarExtractor(), ScopeSearch)

    def analyze(self, instruction, previous=None):
        self.path.write_text(instruction, encoding="utf-8")
        programme, _ = document_record(self.path)
        source = LocalSnapshot({"sections": programme["sections"] + self.directive["sections"]}, natural=True)
        return self.engine.analyze(source, previous)

    def test_scoped_addresses_keep_verbatim_text_and_physical_pages(self):
        rows = self.directive["sections"]
        for page, original in enumerate(PAGES, 1):
            blocks = [r["text"] for r in rows if r["physical_page"] == page]
            self.assertEqual(" ".join(" ".join(blocks).split()), " ".join(original.split()))
        by_id = {r["section_id"]: r for r in rows}
        self.assertEqual(len(by_id), len(rows))
        for locator in ("1", "2", "page-2-p2", "2.1", "2.2"):
            self.assertTrue(SECTION.fullmatch(locator))
            self.assertEqual(by_id[locator]["physical_page"], 1 if locator in {"1", "2"} else 2)
        self.assertFalse(SECTION.fullmatch("page-1-private"))
        self.assertNotIn("Таблица", by_id["2.2"]["text"])
        self.assertEqual(by_id["page-2"]["text"], "Таблица 1.\n3 деталь\n3 другая деталь")

    def test_applicability_at_programme_date_and_scope_boundaries(self):
        for number in (95030, 95037, 95116, 95170, 95220):
            with self.subTest(number=number):
                finding, = self.analyze(PROGRAMME.replace("95030", str(number))).findings()
                self.assertEqual(finding.verdict, "compatible")
                self.assertIn(finding.evidence[0].quote, PROGRAMME)
                self.assertIn(finding.evidence[1].quote, PAGES[0])
        for old, new, detail in (
            ("95030", "95029", "вне области"), ("95030", "95115", "вне области"),
            ("95030", "95221", "вне области"), ("95030", "не указан", "не указан"),
            ("RRJ-95", "RRJ-90", "другую модель"), ("15 июня", "14 июня", "предшествует"),
            ("15 июня", "до 15 июня", "дату программы"), ("15 июня", "после 15 июня", "дату программы"),
            ("22 мая", "21 мая", "Дата директивы"), ("15 июня", "35 июня", "дату программы"),
            ("ещё не внедрён", "внедрён", "уже внедрён"), ("ещё не внедрён", "статус неизвестен", "Не подтверждено"),
        ):
            with self.subTest(new=new):
                finding, = self.analyze(PROGRAMME.replace(old, new)).findings()
                self.assertEqual(finding.verdict, "needs_expert")
                self.assertIn(detail, finding.reason)
                self.assertIsNone(finding.proposal)

    def test_additional_scope_conditions_require_review(self):
        note = "ПРИМЕЧАНИЕ: Для заводского номера 95030 требуется другое основание."
        changed = [PAGES[0].replace("2. В случае", note + "\n2. В случае"), PAGES[1]]
        self.directive = rosaviatsiya_record(changed, "Оригинал.pdf")
        finding, = self.analyze(PROGRAMME).findings()
        self.assertEqual(finding.verdict, "needs_expert")
        self.assertTrue(any(note == e.quote for e in finding.evidence))
        self.directive = rosaviatsiya_record(PAGES, "Оригинал.pdf")
        finding, = self.analyze(PROGRAMME.replace("1. Осмотр", "Ограничение: другая форма ТО.\n1. Осмотр")).findings()
        self.assertEqual(finding.verdict, "needs_expert")

    def test_directive_header_restricts_numbered_clause(self):
        for restriction in (" кроме ВС зав. № 95030", "\nкроме ВС зав. № 95030", " или другие модели"):
            with self.subTest(restriction=restriction):
                pages = [PAGES[0].replace("самолеты RRJ-95", "самолеты RRJ-95" + restriction), PAGES[1]]
                self.directive = rosaviatsiya_record(pages, "Оригинал.pdf")
                finding, = self.analyze(PROGRAMME).findings()
                self.assertEqual(finding.verdict, "needs_expert")
                self.assertTrue(any(restriction in e.quote for e in finding.evidence))
                self.assertIsNone(finding.proposal)

    def test_changed_schedule_after_service_state_roundtrip(self):
        old = self.analyze(PROGRAMME)
        saved = self.path.with_suffix(".json")
        save_run(old, saved)
        new = PROGRAMME.replace("на каждой еженедельной форме ТО WY-Check/8 DY", "один раз в 30 календарных дней")
        revised = self.analyze(new, load_run(saved))
        self.assertEqual(revised.findings(), self.analyze(new).findings())
        finding, = revised.findings()
        self.assertEqual(finding.verdict, "conflict")
        self.assertIn("WY-Check/8 DY", finding.proposal)
        for ambiguous in (new.replace("в 30", "в 7"),
                          PROGRAMME.replace("и правой ОЧК", "ОЧК"),
                          PROGRAMME.replace("проводить", "не проводить")):
            finding, = self.analyze(ambiguous).findings()
            self.assertEqual(finding.verdict, "needs_expert")
