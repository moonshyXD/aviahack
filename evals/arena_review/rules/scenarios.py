"""Synthetic TXT inputs and QA expectations, independent of production modules."""

from dataclasses import dataclass

WEIGHTS = {"units": .15, "revision": .25, "numeric": .40, "dates": .45,
           "terminology": .65, "modality": .75}


@dataclass(frozen=True)
class Case:
    name: str
    documents: tuple[str, ...]
    verdict: str
    category: str | None
    score: float
    human: bool
    roles: tuple[tuple[str, str], ...] = ()


def doc(title, clause, headers=""):
    if "Редакция" not in headers:
        headers = "Редакция 1. Действует с 2025-01-01.\n" + headers
    return f"{title}\ncreated_for_testing: true\nОбъект: кассета\n{headers}\n1. {clause}\n"


def instruction(clause, headers=""):
    return doc("Инструкция I11", clause, headers)


def norm(clause, title="Регламент R21", headers=""):
    return doc(title, clause, headers)


def pair(label, target, source, verdict, category, score, human):
    return Case(label, (instruction(target), norm(source)), verdict, category, score, human,
                (("I11", "target_instruction"), ("R21", "general_requirement")))


M = "compatible"
C = "conflict"
U = "needs_expert"
NUM = "numeric"
MOD = "modality"
DATE = "dates"
TERM = "terminology"
MASS = "Масса 10 г."
BAN = "Запрещается проверять метку."
MAY = "Разрешается проверять метку."
GAP = "Зазор 10 мм."
POSITIVE = "Объект Кассета. Для исполнения Б интервал контроля: 24 месяца."
NEGATIVE = "Объект Кассета. Исключение не распространяется на исполнение Б."
RULE = "Объект Кассета. Интервал контроля: 12 месяцев. Исключения: приложение P31."
TARGET = "Объект Кассета. Исполнение Б. Интервал контроля: 12 месяцев. Основание: регламент R21."


def ranked(label, target, upper, lower, second_title, verdict, score, human):
    docs = instruction(target), norm(upper, "Стандарт S31"), norm(lower, second_title)
    return Case(label, docs, verdict, NUM, score, human)


def revision(label, version, verdict, score, human):
    docs = (instruction(f"Применять регламент R21 редакции {version}."),
            norm(MASS, headers="Редакция 1. Действует с 2025-01-01."),
            norm(MASS, headers="Редакция 2. Действует с 2026-01-01."))
    return Case(label, docs, verdict, "revision", score, human, (("I11", "target_instruction"),))


def appendix(label, clause, verdict, score, human):
    docs = instruction(TARGET), norm(RULE), doc("Приложение P31", clause)
    return Case(label, docs, verdict, DATE, score, human,
                (("P31", "exception"), ("R21", "general_requirement")))


CASES = (
    pair("length_equal", "Зазор 30 мм.", "Зазор не более 3 см.", M, "units", 0, False),
    pair("length_over", "Зазор 31 мм.", "Зазор не более 3 см.", C, "units", .15, False),
    pair("mass_equal", "Масса 1 кг.", "Масса 1000 г.", M, "units", 0, False),
    pair("mass_incompatible_dimension", MASS, "Масса 10 мм.", U, "units", .70, True),
    pair("strict_boundary", GAP, "Зазор менее 10 мм.", C, NUM, .40, False),
    pair("closed_boundary", GAP, "Зазор не более 10 мм.", M, NUM, 0, False),
    pair("interval_conflict", "Интервал контроля 18 месяцев.", "Интервал контроля 12 месяцев.",
         C, DATE, .45, False),
    pair("term_equal", "«Проба» означает осмотр метки.", "«Проба» означает осмотр метки.",
         M, TERM, 0, False),
    pair("term_reworded", "«Проба» означает осмотр метки.", "«Проба» означает проверку метки.",
         U, TERM, .65, True),
    pair("prohibition", MAY, BAN, C, MOD, .75, True),
    pair("prohibition_equal", BAN, BAN, M, MOD, 0, False),
    pair("negated_prohibition", "Не запрещается проверять метку.", BAN, C, MOD, .75, True),
    pair("negated_permission", "Не разрешается проверять метку.", BAN, M, MOD, 0, False),
    ranked("overlap_equal_rank", GAP, "Зазор не более 12 мм.", "Зазор не менее 8 мм.",
           "Стандарт S32", M, 0, False),
    ranked("overlap_diff_rank", GAP, "Зазор не более 12 мм.", "Зазор не менее 8 мм.",
           "Регламент R21", M, 0, False),
    ranked("overlap_rank_decides", GAP, "Зазор не более 12 мм.", "Зазор не менее 11 мм.",
           "Регламент R21", M, .70, True),
    ranked("disjoint_diff_rank", GAP, "Зазор 10 мм.", "Зазор 8 мм.", "Регламент R21", M, .70, True),
    ranked("disjoint_equal_rank", GAP, "Зазор 10 мм.", "Зазор 8 мм.", "Стандарт S32", U, .70, True),
    ranked("disjoint_unknown_rank", GAP, "Зазор 10 мм.", "Зазор 8 мм.", "Положение P31", U, .70, True),
    ranked("touching_open_boundary", GAP, "Зазор менее 10 мм.", "Зазор не менее 10 мм.",
           "Стандарт S32", U, .70, True),
    ranked("touching_closed_boundary", GAP, "Зазор не более 10 мм.", "Зазор не менее 10 мм.",
           "Стандарт S32", M, 0, False),
    Case("basis_absent", (instruction(MASS, "Основание: регламент R22"),), U, NUM, .70, True),
    Case("one_of_two_absent", (instruction(MASS, "Основание: регламент R21 и регламент R22"), norm(MASS)),
         U, NUM, .70, True),
    Case("both_present", (instruction(MASS, "Основание: регламент R21 и регламент R22"),
                          norm(MASS), norm(MASS, "Регламент R22")), M, NUM, 0, False,
         (("R21", "general_requirement"), ("R22", "general_requirement"))),
    Case("explicit_source_over_decoy",
         (instruction(MASS, "Основание: регламент R21"), norm(MASS), norm("Масса 20 г.", "Стандарт S31")),
         M, NUM, 0, False, (("I11", "target_instruction"), ("R21", "general_requirement"))),
    Case("missing_variant", (instruction(MASS), norm(MASS, headers="Исполнение: Б")), U, NUM, .70, True),
    Case("conditional_source_with_known_base", (instruction(MASS), norm(MASS), norm(
         "Если крышка закрыта, масса 20 г.", "Стандарт S31")), U, None, .70, True),
    revision("revision_unknown", "9", U, .70, True),
    revision("revision_current", "2", M, 0, False),
    revision("revision_obsolete", "1", C, .25, False),
    Case("obsolete_with_changed_limit",
         (instruction("Применять регламент R21 редакции 1."),
          norm("Зазор не более 20 мм.", headers="Редакция 1. Действует с 2025-01-01."),
          norm("Зазор не более 8 мм.", headers="Редакция 2. Действует с 2026-01-01.")),
         C, "revision", .25, True),
    appendix("denial_only", NEGATIVE, M, 0, False),
    appendix("positive_only", POSITIVE, C, .45, False),
    appendix("opposed_clauses", POSITIVE + "\n2. " + NEGATIVE, U, .70, True),
    appendix("opposed_clauses_swapped", NEGATIVE + "\n2. " + POSITIVE, U, .70, True),
)
