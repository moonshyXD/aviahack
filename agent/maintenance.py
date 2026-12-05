"""Applicability of a maintenance requirement at the date of the submitted programme."""
from dataclasses import dataclass

MAINTENANCE_FORM = "interval:maintenance_form"


@dataclass(frozen=True)
class AircraftScope:
    model: str
    serial_ranges: tuple[tuple[int, int], ...]
    date: str
    bulletin: str
    bulletin_state: str
    directive_date: str = ""
    uncertain_context: bool = False

    def applicability_issue(self, programme: "AircraftScope") -> str:
        if self.uncertain_context or programme.uncertain_context:
            return "В исходном тексте есть дополнительные условия. Их применимость требует проверки."
        if programme.directive_date and programme.directive_date != self.directive_date:
            return "Дата директивы в ссылке программы расходится с датой исходного документа."
        if not programme.model:
            return "В программе не указана модель воздушного судна."
        if self.model != programme.model:
            return "Пункт директивы распространяется на другую модель воздушного судна."
        if not programme.serial_ranges:
            return "В программе не указан заводской номер воздушного судна."
        number = programme.serial_ranges[0][0]
        if not any(low <= number <= high for low, high in self.serial_ranges):
            return "Заводской номер воздушного судна вне области действия пункта директивы."
        if not programme.date:
            return "Не удалось установить дату программы."
        if programme.date < self.date:
            return "Дата программы предшествует началу действия требования."
        if self.bulletin != programme.bulletin or not programme.bulletin_state:
            return "Не подтверждено состояние указанного сервисного бюллетеня на дату программы."
        if programme.bulletin_state != self.bulletin_state:
            return "На дату программы бюллетень уже внедрён. Для сравнения требуется последующее требование."
        return ""
