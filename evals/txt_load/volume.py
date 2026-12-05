"""Generate reproducible, numerically labelled TXT packs for larger HTTP requests."""
from hashlib import sha256


def volume_case(seed, manuals=16, points_per_manual=12):
    reference = f"R{7000 + seed}"
    target_limit = 3 + seed % 9
    clause = f"Между проверками журнала должно пройти не более {target_limit} календарных месяцев."
    docs = {"регламент.txt": f"Регламент {reference}\nОбъект: журнал архива\n1.4. {clause}"}
    expected = []
    for manual in range(manuals):
        name = f"инструкция-{manual:02}.txt"
        lines = [f"Инструкция I{seed * 100 + manual}", "Объект: журнал архива", f"Основание: регламент {reference}"]
        for point in range(1, points_per_manual + 1):
            sample = sha256(f"{seed}/{manual}/{point}".encode()).digest()
            value = target_limit + sample[0] % 3 - 1
            clause_id = f"{manual+1}.{point}"
            phrasing = (
                f"Проверяйте журнал каждые {value} мес.",
                f"Периодичность проверки журнала составляет {value} календарных месяцев.",
                f"Интервал между проверками журнала составляет {value} мес.",
            )[sample[1] % 3]
            lines.append(f"{clause_id}. {phrasing}")
            expected.append(dict(file=name, point=clause_id,
                                 verdict="compatible" if value <= target_limit else "conflict",
                                 evidence=[["регламент.txt", "1.4", clause]]))
        if manual % 2:
            lines[3:] = reversed(lines[3:])
        docs[name] = ("\r\n" if manual % 3 == 0 else "\n").join(lines)
    return dict(id=f"volume-{seed}", date="2026-10-19", documents=docs, expected=expected)
