"""Comparison of scalar physical limits expressed in compatible units."""

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import TYPE_CHECKING
from datetime import date

if TYPE_CHECKING:
    from .domain import Claim


_UNITS = {}
for dimension, unit, scale, aliases in (
    ("speed", "м/с", 1, ("mps",)),
    ("speed", "км/ч", Fraction(5, 18), ("kmh",)),
    ("length", "мм", 1, ("mm", "мм")),
    ("length", "см", 10, ("cm", "см")),
    ("length", "м", 1000, ("m", "м")),
    ("mass", "г", 1, ("g", "г")),
    ("mass", "кг", 1000, ("kg", "кг")),
    ("time", "мс", Fraction(1, 60000), ("ms", "мс")),
    ("ticks", "такт", 1, ("tick", "такт")),
    ("time", "с", Fraction(1, 60), ("s", "с", "сек")),
    ("volume", "мл", 1, ("ml", "мл")),
    ("volume", "л", 1000, ("l", "л")),
    ("time", "мин", 1, ("min", "мин")),
    ("time", "ч", 60, ("h", "ч")),
    ("calendar", "мес.", 1, ("calendar_month", "month", "мес", "месяц")),
    ("calendar", "г.", 12, ("year", "год")),
    ("days", "сут.", 1, ("day", "день", "сутки", "дн")),
    ("cycles", "цикл", 1, ("cycle", "цикл")),
    ("count", "шт.", 1, ("count", "шт")),
    ("percent", "%", 1, ("%", "percent")),
):
    for alias in aliases:
        _UNITS[alias] = (dimension, unit, scale)

_SIGNS = {"eq": "=", "le": "≤", "lt": "<", "ge": "≥", "gt": ">"}


@dataclass(frozen=True)
class Limit:
    dimension: str
    value: Fraction
    operator: str
    label: str
    unit: str

    @classmethod
    def of(cls, claim: "Claim") -> "Limit":
        raw = claim.amount or (str(claim.months) if claim.months is not None else "")
        if claim.parameter == "deadline" and claim.operator in _SIGNS:
            day = date.fromisoformat(raw)
            return cls("date", Fraction(day.toordinal()), claim.operator,
                       f"{_SIGNS[claim.operator]} {day:%d.%m.%Y}", "date")
        unit = claim.unit or ("calendar_month" if claim.months is not None else "")
        spec = _UNITS.get(unit.casefold().strip().rstrip("."))
        if claim.operator == "unknown":
            raise ValueError("Не определено, задаёт ли число точное значение, верхнюю или нижнюю границу.")
        if not spec or claim.operator not in _SIGNS or len(raw) > 80:
            raise ValueError("Неизвестны единица измерения или оператор ограничения.")
        dimension, display, scale = spec
        if dimension == "percent" and "/" in raw:
            try:
                ratio = Fraction(raw)
            except (ValueError, ZeroDivisionError) as error:
                raise ValueError("Некорректная доля.") from error
            return cls(dimension, ratio, claim.operator, f"{_SIGNS[claim.operator]} {ratio} %", display)
        try:
            value = Decimal(raw.replace(",", "."))
        except InvalidOperation as error:
            raise ValueError("Не удалось определить числовое значение.") from error
        if not value.is_finite() or abs(value.as_tuple().exponent) > 80:
            raise ValueError("Число выходит за поддерживаемую точность.")
        return cls(dimension, Fraction(value) * scale, claim.operator,
                   f"{_SIGNS[claim.operator]} {raw} {display}", display)

    def permits(self, other: "Limit") -> bool:
        if self.operator == "eq":
            return other.operator == "eq" and self.value == other.value
        lower = self.operator in {"ge", "gt"}
        side = {"ge", "gt"} if lower else {"le", "lt"}
        if other.operator != "eq" and other.operator not in side:
            return False
        if self.value == other.value:
            return self.operator in {"ge", "le"} or self.operator == other.operator
        return other.value > self.value if lower else other.value < self.value


def consistent(limits: tuple[Limit, ...]) -> bool:
    exacts = [x for x in limits if x.operator == "eq"]
    if exacts:
        return all(limit.permits(exacts[0]) for limit in limits)
    lower = [x for x in limits if x.operator in {"ge", "gt"}]
    upper = [x for x in limits if x.operator in {"le", "lt"}]
    return all(lo.value < hi.value or (lo.value == hi.value and lo.operator == "ge" and hi.operator == "le")
               for lo in lower for hi in upper)


def equivalent_unspecified_limits(claims) -> bool:
    """Compare the same stated boundary without assigning it a direction."""
    if len(claims) < 2 or not claims[0].limit_wording:
        return False
    if any(c.operator != "unknown" or c.limit_wording != claims[0].limit_wording for c in claims):
        return False
    try:
        # The temporary equality compares the boundary numbers only.
        values = [Limit.of(replace(c, operator="eq")) for c in claims]
    except ValueError:
        return False
    return len({(v.dimension, v.value) for v in values}) == 1
