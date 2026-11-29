from django.conf import settings
from django.db.models import Count
from django.db.models.functions import TruncDate

from .models import PPERule, Violation

DEFAULT_RULES = {
    "zone_min": 5,              # нарушений одного вида в зоне за период = проблемная зона
    "dangerous_zone_min": 1,    # в опасной зоне хватает одного
    "systemic_people_min": 3,   # разных людей с одним нарушением в зоне = системная проблема
    "repeat_min": 3,            # нарушений одного вида у одного сотрудника = повтор
    "code_share_min": 0.5,      # доля одного типа СИЗ во всех нарушениях
}
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
CODE_NAMES = dict(PPERule.Code.choices)


def get_rules():
    return {**DEFAULT_RULES, **getattr(settings, "RECOMMENDATION_RULES", {})}


def _base(since, until=None, zone=None):
    qs = Violation.objects.exclude(status=Violation.Status.FALSE_POSITIVE).filter(timestamp__gte=since)
    if until:
        qs = qs.filter(timestamp__lte=until)
    if zone:
        qs = qs.filter(zone_id=zone)
    return qs


def _item(key, type_, severity, title, text, **extra):
    return {"key": key, "type": type_, "severity": severity, "title": title, "text": text,
            "zone": extra.pop("zone", None), "code": extra.pop("code", None),
            "employee": extra.pop("employee", None), "evidence": extra}


def _sorted(items):
    return sorted(items, key=lambda i: (SEVERITY_ORDER[i["severity"]], -i["evidence"].get("count", 0)))


def manager_recommendations(since, until=None, zone=None):
    rules, qs, items = get_rules(), _base(since, until, zone), []

    # 1. Зона + тип СИЗ: опасная зона / нехватка СИЗ / нужен инструктаж
    groups = (qs.order_by().values("zone", "zone__name", "zone__is_dangerous", "code")
                .annotate(count=Count("id"), people=Count("track_id", distinct=True),
                          days=Count(TruncDate("timestamp"), distinct=True)))
    for g in groups:
        name, code, n = g["zone__name"] or "без зоны", g["code"], g["count"]
        code_name = CODE_NAMES.get(code, code)
        ev = {"count": n, "people": g["people"], "days": g["days"]}
        base = dict(zone=g["zone"], code=code, **ev)
        if g["zone__is_dangerous"] and n >= rules["dangerous_zone_min"]:
            items.append(_item(f"danger:{g['zone']}:{code}", "dangerous_zone", "high",
                               f"Опасная зона «{name}»: {code_name.lower()}",
                               f"В опасной зоне «{name}» зафиксировано нарушений: {n} ({code_name.lower()}). "
                               f"Проверьте зону и проведите внеплановый инструктаж.", **base))
        elif g["people"] >= rules["systemic_people_min"]:
            items.append(_item(f"ppe:{g['zone']}:{code}", "check_ppe", "high" if n >= 2 * rules["zone_min"] else "medium",
                               f"Зона «{name}»: проверить СИЗ",
                               f"«{code_name}» у {g['people']} разных людей ({n} нарушений). "
                               f"Похоже на системную проблему: проверьте наличие, размер и состояние СИЗ, "
                               f"при необходимости замените.", **base))
        elif n >= rules["zone_min"]:
            items.append(_item(f"instr:{g['zone']}:{code}", "instruction", "medium",
                               f"Зона «{name}»: нужен инструктаж",
                               f"В зоне «{name}» {n} нарушений ({code_name.lower()}), "
                               f"в основном у одних и тех же людей. Проведите инструктаж.", **base))

    # 2. Повторяющиеся нарушения конкретного сотрудника (если есть привязка)
    for r in (qs.exclude(employee=None).order_by().values("employee", "employee__full_name", "code")
                .annotate(count=Count("id")).filter(count__gte=rules["repeat_min"])):
        items.append(_item(f"repeat:{r['employee']}:{r['code']}", "repeat_employee", "high",
                           f"Повторные нарушения: {r['employee__full_name']}",
                           f"{r['employee__full_name']}: {r['count']} раз «{CODE_NAMES.get(r['code'])}» за период. "
                           f"Назначьте повторный инструктаж.",
                           employee=r["employee"], code=r["code"], count=r["count"]))

    # 3. Проблемный тип СИЗ в целом
    total = qs.count()
    if total >= rules["zone_min"]:
        for r in qs.order_by().values("code").annotate(count=Count("id")):
            if r["count"] / total >= rules["code_share_min"]:
                items.append(_item(f"type:{r['code']}", "problem_ppe_type", "medium",
                                   f"Проблемный тип СИЗ: {CODE_NAMES.get(r['code'])}",
                                   f"На «{CODE_NAMES.get(r['code'])}» приходится {round(100 * r['count'] / total)}% "
                                   f"всех нарушений. Проверьте выдачу и качество этих СИЗ.",
                                   code=r["code"], count=r["count"], share_percent=round(100 * r["count"] / total, 1)))
    return _sorted(items)


def employee_recommendations(employee, since, until=None):
    """Персональные рекомендации: только если есть привязка пользователя к сотруднику."""
    rules, items = get_rules(), []
    qs = _base(since, until).filter(employee=employee)
    for r in qs.order_by().values("code").annotate(count=Count("id")):
        code_name = CODE_NAMES.get(r["code"], r["code"])
        if r["count"] >= rules["repeat_min"]:
            items.append(_item(f"me:{r['code']}", "instruction", "high",
                               f"Повторное нарушение: {code_name.lower()}",
                               f"За период зафиксировано нарушений: {r['count']} ({code_name.lower()}). "
                               f"Пройдите повторный инструктаж и проверьте своё СИЗ.",
                               code=r["code"], count=r["count"]))
        elif r["count"] >= 2:
            items.append(_item(f"me:{r['code']}", "reminder", "low",
                               f"Напоминание: {code_name.lower()}",
                               f"Нарушений за период: {r['count']} ({code_name.lower()}). "
                               f"Используйте СИЗ в течение всей смены.",
                               code=r["code"], count=r["count"]))
    return _sorted(items)