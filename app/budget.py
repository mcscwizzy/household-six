"""Adult-only manual budgets backed by exact integer cents."""
from calendar import monthrange
import base64
import binascii
from datetime import date, timedelta
import csv
import io
import json
import re
import uuid

from app import notifications, permissions
from app.mutations import DomainError, Mutation, clean, expected_version, row, statement

MAX_CENTS = 999_999_999
MAX_RANGE_MONTHS = 60
ADULT_ROLES = {"owner", "admin", "adult"}


def amount_in_cents(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", value):
        raise DomainError(422, "Enter an amount with up to two decimal places.")
    whole, _, fraction = value.partition(".")
    cents = int(whole) * 100 + int((fraction + "00")[:2])
    if not 0 < cents <= MAX_CENTS:
        raise DomainError(422, "Enter an amount within the supported range.")
    return cents


def validate_month(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        raise DomainError(422, "Choose a valid budget month.")
    try:
        date.fromisoformat(value + "-01")
    except ValueError:
        raise DomainError(422, "Choose a valid budget month.") from None
    return value


def validate_date(value, field="date"):
    if not isinstance(value, str):
        raise DomainError(422, f"Choose a valid {field}.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise DomainError(422, f"Choose a valid {field}.") from None
    if parsed.isoformat() != value:
        raise DomainError(422, f"Choose a valid {field}.")
    return parsed


def _next_month(period):
    year, month = map(int, period.split("-"))
    return f"{year + (month == 12):04d}-{1 if month == 12 else month + 1:02d}"


def _month_for_day(day):
    return day[:7]


def validate_month_range(start_month, end_month):
    start = validate_month(start_month)
    end = validate_month(end_month)
    start_year, start_number = map(int, start.split("-"))
    end_year, end_number = map(int, end.split("-"))
    count = (end_year - start_year) * 12 + end_number - start_number + 1
    if count < 1:
        raise DomainError(422, "Choose an end month that is not before the start month.")
    if count > MAX_RANGE_MONTHS:
        raise DomainError(422, "Choose a date range of no more than 60 months.")
    months = []
    cursor = start
    for _ in range(count):
        months.append(cursor)
        cursor = _next_month(cursor)
    return start, end, months


def _add_period(day, frequency):
    current = validate_date(day)
    months = 1 if frequency == "monthly" else 12
    absolute = current.year * 12 + current.month - 1 + months
    year, month0 = divmod(absolute, 12)
    month = month0 + 1
    return current.replace(year=year, month=month, day=min(current.day, monthrange(year, month)[1])).isoformat()


def _adult(user):
    if not permissions.allowed(user["role"], "budget.read"):
        raise DomainError(403, "This account cannot access household budget records.")


def _summary(connection, user, period):
    household = user["household_id"]
    next_period = _next_month(period)
    income = row(connection, "SELECT COALESCE(SUM(amount_cents),0) total FROM budget_income WHERE household_id=:h AND month=:month AND active=1",
                 h=household, month=period)["total"]
    expenses = row(connection, """SELECT COALESCE(SUM(amount_cents),0) total FROM budget_expenses
        WHERE household_id=:h AND active=1 AND expense_on>=:start AND expense_on<:end""",
                   h=household, start=period + "-01", end=next_period + "-01")["total"]
    bills = [dict(item) for item in statement(connection, "SELECT * FROM budget_bills WHERE household_id=:h AND active=1",
                                             h=household).mappings()]
    planned_bills = 0
    for bill in bills:
        if bill["frequency"] == "monthly":
            planned_bills += bill["amount_cents"]
        elif _month_for_day(bill["due_on"]) == period:
            planned_bills += bill["amount_cents"]
    payments = row(connection, """SELECT COALESCE(SUM(amount_cents),0) total FROM budget_bill_payments
        WHERE household_id=:h AND paid_on>=:start AND paid_on<:end""",
                   h=household, start=period + "-01", end=next_period + "-01")["total"]
    return {"incomeCents": income, "billCents": planned_bills, "paidBillCents": payments,
            "expenseCents": expenses, "surplusCents": income - planned_bills - expenses}


def load(database, user, month=None):
    _adult(user)
    period = validate_month(month or date.today().strftime("%Y-%m"))
    start, end = period + "-01", _next_month(period) + "-01"
    with database.connect() as connection:
        summary = _summary(connection, user, period)
        income = [dict(record) for record in statement(connection, """SELECT id,month,source,amount_cents AS amountCents,
            version,active,created_at AS createdAt FROM budget_income WHERE household_id=:h AND month=:month AND active=1
            ORDER BY created_at DESC,id""",
            h=user["household_id"], month=period).mappings()]
        archived_income = [dict(record) for record in statement(connection, """SELECT id,month,source,amount_cents AS amountCents,
            version,active FROM budget_income WHERE household_id=:h AND month=:month AND active=0
            ORDER BY created_at DESC,id LIMIT 500""",
            h=user["household_id"], month=period).mappings()]
        bills = [dict(record) for record in statement(connection, """SELECT id,title,category,amount_cents AS amountCents,due_on AS dueOn,
            frequency,version,active FROM budget_bills WHERE household_id=:h AND active=1 ORDER BY due_on,title,id""",
            h=user["household_id"]).mappings()]
        payments = [dict(record) for record in statement(connection, """SELECT p.id,p.bill_id AS billId,b.title,p.due_on AS dueOn,
            p.paid_on AS paidOn,p.amount_cents AS amountCents FROM budget_bill_payments p JOIN budget_bills b
            ON b.id=p.bill_id AND b.household_id=p.household_id WHERE p.household_id=:h AND p.paid_on>=:start AND p.paid_on<:end
            ORDER BY p.paid_on DESC,p.id""", h=user["household_id"], start=start, end=end).mappings()]
        expenses = [dict(record) for record in statement(connection, """SELECT id,expense_on AS date,category,description,
            amount_cents AS amountCents,version,active FROM budget_expenses WHERE household_id=:h AND active=1
            AND expense_on>=:start AND expense_on<:end
            ORDER BY expense_on DESC,created_at DESC,id LIMIT 500""",
            h=user["household_id"], start=start, end=end).mappings()]
        archived_expenses = [dict(record) for record in statement(connection, """SELECT id,expense_on AS date,category,description,
            amount_cents AS amountCents,version,active FROM budget_expenses WHERE household_id=:h AND active=0
            AND expense_on>=:start AND expense_on<:end
            ORDER BY expense_on DESC,created_at DESC,id LIMIT 500""",
            h=user["household_id"], start=start, end=end).mappings()]
        targets = [dict(record) for record in statement(connection, """SELECT id,month,category,amount_cents AS amountCents,version
            FROM budget_targets WHERE household_id=:h AND month=:month AND active=1 ORDER BY category,id""",
            h=user["household_id"], month=period).mappings()]
        spent_by_category = {record["category"]: record["amountCents"] for record in statement(connection, """SELECT category,
            SUM(amount_cents) AS amountCents FROM budget_expenses WHERE household_id=:h AND active=1 AND expense_on>=:start
            AND expense_on<:end GROUP BY category""", h=user["household_id"], start=start, end=end).mappings()}
        target_by_category = {record["category"]: record["amountCents"] for record in targets}
        category_summaries = [{"category": category, "expenseCents": spent_by_category.get(category, 0),
                               "targetCents": target_by_category.get(category),
                               "remainingCents": target_by_category[category] - spent_by_category.get(category, 0)
                               if category in target_by_category else None}
                              for category in sorted(set(spent_by_category) | set(target_by_category), key=str.casefold)]
        goals = [dict(record) for record in statement(connection, """SELECT id,title,target_cents AS targetCents,
            saved_cents AS savedCents,target_date AS targetDate,notes,version FROM budget_goals
            WHERE household_id=:h AND active=1 ORDER BY target_date,title,id""", h=user["household_id"]).mappings()]
        today = date.today()
        upcoming = [bill for bill in bills if today <= validate_date(bill["dueOn"]) <= today + timedelta(days=30)]
        history_periods = []
        cursor = period
        for _ in range(12):
            current_summary = summary if cursor == period else _summary(connection, user, cursor)
            paid_bills = current_summary["paidBillCents"]
            history_periods.append({"month": cursor,
                "incomeCents": current_summary["incomeCents"], "paidBillCents": paid_bills,
                "expenseCents": current_summary["expenseCents"],
                "surplusCents": current_summary["incomeCents"] - paid_bills - current_summary["expenseCents"]})
            year, month_number = map(int, cursor.split("-"))
            cursor = f"{year - (month_number == 1):04d}-{12 if month_number == 1 else month_number - 1:02d}"
        history = list(reversed(history_periods))
        trend_rows = statement(connection, """WITH top_categories AS (
                SELECT category FROM budget_expenses WHERE household_id=:h AND active=1 AND expense_on>=:start AND expense_on<:end
                GROUP BY category ORDER BY SUM(amount_cents) DESC,lower(category),category LIMIT 24
            )
            SELECT substr(e.expense_on,1,7) AS month,e.category,SUM(e.amount_cents) AS expenseCents
            FROM budget_expenses e WHERE e.household_id=:h AND e.active=1 AND e.expense_on>=:start AND e.expense_on<:end
                AND e.category IN (SELECT category FROM top_categories)
            GROUP BY substr(e.expense_on,1,7),e.category ORDER BY lower(e.category),e.category,month""",
            h=user["household_id"], start=history[0]["month"] + "-01", end=_next_month(period) + "-01").mappings()
        monthly_spending = {}
        for record in trend_rows:
            monthly_spending.setdefault(record["category"], {})[record["month"]] = record["expenseCents"]
        category_trends = [{"category": category, "totalCents": sum(months.values()),
                            "periods": [{"month": entry["month"], "expenseCents": months.get(entry["month"], 0)}
                                        for entry in history]}
                           for category, months in monthly_spending.items()]
        category_trends.sort(key=lambda item: (-item["totalCents"], item["category"].casefold(), item["category"]))
        return {"month": period, "summary": summary, "income": income, "archivedIncome": archived_income,
                "bills": bills, "billPayments": payments, "expenses": expenses,
                "archivedExpenses": archived_expenses, "targets": targets, "goals": goals,
                "categorySummaries": category_summaries,
                "categoryTrends": category_trends,
                "upcoming": upcoming, "history": history}


def _archive_cursor(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", value):
        raise DomainError(422, "Choose a valid archive search cursor.")
    try:
        padding = "=" * (-len(value) % 4)
        decoded = json.loads(base64.b64decode(value + padding, altchars=b"-_", validate=True))
    except (ValueError, TypeError, binascii.Error, RecursionError):
        raise DomainError(422, "Choose a valid archive search cursor.") from None
    if not isinstance(decoded, dict) or set(decoded) != {"date", "kind", "id"}:
        raise DomainError(422, "Choose a valid archive search cursor.")
    if decoded["kind"] not in {"income", "expense"}:
        raise DomainError(422, "Choose a valid archive search cursor.")
    try:
        cursor_date = validate_date(decoded["date"], "archive cursor").isoformat()
    except DomainError:
        raise DomainError(422, "Choose a valid archive search cursor.") from None
    identifier = decoded["id"]
    if not isinstance(identifier, str) or not 1 <= len(identifier) <= 128 or "\x00" in identifier:
        raise DomainError(422, "Choose a valid archive search cursor.")
    return {"date": cursor_date, "kind": decoded["kind"], "id": identifier}


def _archive_cursor_token(record):
    encoded = json.dumps({"date": record["date"], "kind": record["kind"], "id": record["id"]},
                         separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(encoded).decode().rstrip("=")


def search_archives(database, user, *, query="", kind="all", start_month=None, end_month=None,
                    limit=50, cursor=None):
    """Search archived entries with adult-only scope and stable bounded keyset paging."""
    _adult(user)
    if not isinstance(query, str):
        raise DomainError(422, "Check the archive search filters and try again.")
    query = clean(query, 120)
    if kind not in {"all", "income", "expense"}:
        raise DomainError(422, "Choose a valid archived record type.")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise DomainError(422, "Choose an archive page size from 1 to 100.")
    if start_month == "":
        start_month = None
    if end_month == "":
        end_month = None
    if (start_month is None) != (end_month is None):
        raise DomainError(422, "Choose both a start and end month, or leave both blank.")
    start_date = end_date = None
    if start_month is not None:
        start, end, _ = validate_month_range(start_month, end_month)
        start_date = start + "-01"
        end_date = _next_month(end) + "-01"
    before = _archive_cursor(cursor)
    parameters = {"h": user["household_id"], "kind": kind, "query": query.casefold(),
                  "start_date": start_date, "end_date": end_date, "limit": limit + 1}
    clauses = ["(:kind='all' OR archived.kind=:kind)",
               "(:start_date IS NULL OR archived.date>=:start_date)",
               "(:end_date IS NULL OR archived.date<:end_date)",
               "(:query='' OR instr(lower(archived.label),lower(:query))>0 OR instr(lower(archived.category),lower(:query))>0)"]
    if before:
        clauses.append("(archived.date<:cursor_date OR (archived.date=:cursor_date AND "
                       "(archived.kind>:cursor_kind OR (archived.kind=:cursor_kind AND archived.id<:cursor_id))))")
        parameters.update(cursor_date=before["date"], cursor_kind=before["kind"], cursor_id=before["id"])
    query_sql = """SELECT archived.kind,archived.id,archived.date,archived.month,archived.label,
        archived.category,archived.amountCents,archived.version FROM (
        SELECT 'income' kind,id,month || '-01' date,month,source label,'' category,
            amount_cents amountCents,version FROM budget_income WHERE household_id=:h AND active=0
        UNION ALL
        SELECT 'expense' kind,id,expense_on date,substr(expense_on,1,7) month,description label,category,
            amount_cents amountCents,version FROM budget_expenses WHERE household_id=:h AND active=0
        ) archived WHERE """ + " AND ".join(clauses) + " ORDER BY archived.date DESC,archived.kind ASC,archived.id DESC LIMIT :limit"
    with database.connect() as connection:
        records = [dict(record) for record in statement(connection, query_sql, **parameters).mappings().all()]
    has_more = len(records) > limit
    entries = records[:limit]
    next_cursor = _archive_cursor_token(entries[-1]) if has_more and entries else None
    return {"entries": entries, "nextCursor": next_cursor, "hasMore": has_more,
            "filters": {"query": query, "kind": kind, "startMonth": start_month or "", "endMonth": end_month or ""}}


def range_report(database, user, start_month, end_month):
    """Return an adult-only, household-scoped recorded cash-flow comparison."""
    _adult(user)
    start, end, months = validate_month_range(start_month, end_month)
    household = user["household_id"]
    first_day, after_last_day = start + "-01", _next_month(end) + "-01"
    with database.connect() as connection:
        income_rows = list(statement(connection, """SELECT month,SUM(amount_cents) AS amountCents FROM budget_income
            WHERE household_id=:h AND active=1 AND month>=:start AND month<=:end GROUP BY month""",
            h=household, start=start, end=end).mappings())
        payment_rows = list(statement(connection, """SELECT substr(paid_on,1,7) AS month,SUM(amount_cents) AS amountCents
            FROM budget_bill_payments WHERE household_id=:h AND paid_on>=:start AND paid_on<:end
            GROUP BY substr(paid_on,1,7)""", h=household, start=first_day, end=after_last_day).mappings())
        expense_rows = list(statement(connection, """SELECT substr(expense_on,1,7) AS month,SUM(amount_cents) AS amountCents
            FROM budget_expenses WHERE household_id=:h AND active=1 AND expense_on>=:start AND expense_on<:end
            GROUP BY substr(expense_on,1,7)""", h=household, start=first_day, end=after_last_day).mappings())
        category_rows = list(statement(connection, """SELECT category,SUM(amount_cents) AS expenseCents
            FROM budget_expenses WHERE household_id=:h AND active=1 AND expense_on>=:start AND expense_on<:end
            GROUP BY category ORDER BY lower(category),category""",
            h=household, start=first_day, end=after_last_day).mappings())
    income = {item["month"]: item["amountCents"] for item in income_rows}
    paid = {item["month"]: item["amountCents"] for item in payment_rows}
    expenses = {item["month"]: item["amountCents"] for item in expense_rows}
    periods = [{"month": month, "incomeCents": income.get(month, 0),
                "paidBillCents": paid.get(month, 0), "expenseCents": expenses.get(month, 0),
                "surplusCents": income.get(month, 0) - paid.get(month, 0) - expenses.get(month, 0)}
               for month in months]
    categories = [{"category": item["category"], "expenseCents": item["expenseCents"]}
                  for item in category_rows]
    totals = {key: sum(item[key] for item in periods)
              for key in ("incomeCents", "paidBillCents", "expenseCents", "surplusCents")}
    return {"startMonth": start, "endMonth": end, "periods": periods,
            "totals": totals, "categories": categories}


def _bill(connection, user, identifier, *, active=True):
    query = "SELECT * FROM budget_bills WHERE id=:id AND household_id=:h"
    if active:
        query += " AND active=1"
    record = row(connection, query, id=identifier, h=user["household_id"])
    if not record:
        raise DomainError(404, "This budget bill was not found.")
    return dict(record)


def _goal(connection, user, identifier, *, active=True):
    query = "SELECT * FROM budget_goals WHERE id=:id AND household_id=:h"
    if active:
        query += " AND active=1"
    record = row(connection, query, id=identifier, h=user["household_id"])
    if not record:
        raise DomainError(404, "This savings goal was not found.")
    return dict(record)


def _bill_json(record):
    return {"id": record["id"], "title": record["title"], "category": record["category"],
            "amountCents": record["amount_cents"], "dueOn": record["due_on"],
            "frequency": record["frequency"], "version": record["version"], "active": bool(record["active"])}


def _sync_bill_reminder(connection, user, bill):
    household = row(connection, "SELECT timezone FROM households WHERE id=:household",
                     household=user["household_id"])
    if not household:
        raise DomainError(404, "This household profile was not found.")
    actor = {"id": user["id"], "household_id": user["household_id"], "timezone": household["timezone"]}
    # The v020 reminder category CHECK predates budget alerts; the public category is
    # derived from this source key without rebuilding the reminder/notification tables.
    notifications.sync_date_reminder(
        connection, actor, key=f"budget.bill:{bill['id']}", category="maintenance",
        title=f"Bill due: {bill['title']}",
        body="A household bill is due. Review the obligation in Budget.",
        local_date=bill["due_on"] if bill["active"] else None,
        recipient_roles=ADULT_ROLES,
    )


def reconcile_bill_reminders(database):
    """Backfill and refresh source reminders for active bills during app startup."""
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        bills = statement(connection, """SELECT b.*,b.created_by actor_id,h.timezone
            FROM budget_bills b JOIN households h ON h.id=b.household_id
            WHERE b.active=1 ORDER BY b.household_id,b.id""").mappings().all()
        for bill in bills:
            actor = {"id": bill["actor_id"], "household_id": bill["household_id"], "role": "owner"}
            _sync_bill_reminder(connection, actor, dict(bill))
        connection.commit()
    return len(bills)


def _goal_json(record):
    return {"id": record["id"], "title": record["title"], "targetCents": record["target_cents"],
            "savedCents": record["saved_cents"], "targetDate": record["target_date"],
            "notes": record["notes"], "version": record["version"]}


def _category(value):
    return clean(value, 60, required=True)


def _target(connection, user, identifier, *, active=True):
    query = "SELECT * FROM budget_targets WHERE id=:id AND household_id=:h"
    if active:
        query += " AND active=1"
    record = row(connection, query, id=identifier, h=user["household_id"])
    if not record:
        raise DomainError(404, "This monthly category target was not found.")
    return dict(record)


def _income(connection, user, identifier, *, active=True):
    query = "SELECT * FROM budget_income WHERE id=:id AND household_id=:h"
    if active:
        query += " AND active=1"
    record = row(connection, query, id=identifier, h=user["household_id"])
    if not record:
        raise DomainError(404, "This income record was not found.")
    return dict(record)


def _income_json(record):
    return {"id": record["id"], "month": record["month"], "source": record["source"],
            "amountCents": record["amount_cents"], "version": record["version"],
            "active": bool(record["active"])}


def _expense(connection, user, identifier, *, active=True):
    query = "SELECT * FROM budget_expenses WHERE id=:id AND household_id=:h"
    if active:
        query += " AND active=1"
    record = row(connection, query, id=identifier, h=user["household_id"])
    if not record:
        raise DomainError(404, "This expense record was not found.")
    return dict(record)


def _expense_json(record):
    return {"id": record["id"], "date": record["expense_on"], "category": record["category"],
            "description": record["description"], "amountCents": record["amount_cents"],
            "version": record["version"], "active": bool(record["active"])}


def write(database, user, operation, target, data):
    _adult(user)
    if not permissions.allowed(user["role"], "budget.manage"):
        raise DomainError(403, "This account cannot change household budget records.")
    household, actor = user["household_id"], user["id"]
    with database.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        mutation = Mutation(connection, user, operation, data, target)
        entity = mutation.replay_id or target or str(uuid.uuid4())
        if operation == "budget.income.record":
            if mutation.replay_id:
                record = row(connection, "SELECT * FROM budget_income WHERE id=:id AND household_id=:h", id=entity, h=household)
                return 201, _income_json(dict(record)), None
            month = validate_month(data.get("month"))
            record = {"month": month, "source": clean(data.get("source"), 100, required=True),
                      "amount": amount_in_cents(data.get("amount"))}
            statement(connection, """INSERT INTO budget_income(id,household_id,month,source,amount_cents,recorded_by)
                VALUES(:id,:h,:month,:source,:amount,:actor)""", id=entity, h=household, actor=actor, **record)
            mutation.finish(entity, 1)
            connection.commit()
            return 201, {"id": entity, "month": month, "source": record["source"],
                         "amountCents": record["amount"], "version": 1, "active": True}, entity

        if operation.startswith("budget.income."):
            if operation == "budget.income.record":
                raise DomainError(404, "This budget operation was not found.")
            record = _income(connection, user, target,
                             active=not mutation.replay_id and operation not in {"budget.income.archive", "budget.income.restore"})
            if mutation.replay_id:
                return 200, _income_json(record), None
            if operation == "budget.income.restore" and record["active"]:
                raise DomainError(409, "This income record is already active.")
            version = expected_version(data)
            if version != record["version"]:
                raise DomainError(409, "This income record changed. Refresh and try again.")
            if operation == "budget.income.update":
                fields = {"month": validate_month(data.get("month")),
                          "source": clean(data.get("source"), 100, required=True),
                          "amount": amount_in_cents(data.get("amount"))}
                version += 1
                statement(connection, """UPDATE budget_income SET month=:month,source=:source,amount_cents=:amount,
                    version=:version WHERE household_id=:h AND id=:id""",
                    **fields, version=version, h=household, id=target)
            elif operation == "budget.income.archive":
                version += 1
                statement(connection, "UPDATE budget_income SET active=0,version=:version WHERE household_id=:h AND id=:id",
                          version=version, h=household, id=target)
            elif operation == "budget.income.restore":
                version += 1
                statement(connection, "UPDATE budget_income SET active=1,version=:version WHERE household_id=:h AND id=:id",
                          version=version, h=household, id=target)
            else:
                raise DomainError(404, "This budget operation was not found.")
            current = _income(connection, user, target, active=False)
            mutation.finish(target, version)
            connection.commit()
            return 200, _income_json(current), target

        if operation.startswith("budget.bill."):
            if operation == "budget.bill.create":
                if mutation.replay_id:
                    return 201, _bill_json(_bill(connection, user, entity, active=False)), None
                fields = {"title": clean(data.get("title"), 100, required=True),
                          "category": _category(data.get("category")),
                          "amount": amount_in_cents(data.get("amount")),
                          "due": validate_date(data.get("dueOn"), "due date").isoformat(),
                          "frequency": data.get("frequency")}
                if fields["frequency"] not in {"once", "monthly", "yearly"}:
                    raise DomainError(422, "Choose a supported bill frequency.")
                statement(connection, """INSERT INTO budget_bills(id,household_id,title,category,amount_cents,due_on,
                    frequency,created_by) VALUES(:id,:h,:title,:category,:amount,:due,:frequency,:actor)""",
                    id=entity, h=household, actor=actor, **fields)
                current = row(connection, "SELECT * FROM budget_bills WHERE id=:id AND household_id=:h",
                              id=entity, h=household)
                _sync_bill_reminder(connection, user, dict(current))
                mutation.finish(entity, 1)
                connection.commit()
                return 201, _bill_json(dict(current)), entity
            bill = _bill(connection, user, target, active=operation != "budget.bill.archive" and not mutation.replay_id)
            if mutation.replay_id:
                return 200, _bill_json(bill), None
            version = expected_version(data)
            if version != bill["version"]:
                raise DomainError(409, "This bill changed. Refresh and try again.")
            if operation == "budget.bill.update":
                fields = {"title": clean(data.get("title"), 100, required=True),
                          "category": _category(data.get("category")),
                          "amount": amount_in_cents(data.get("amount")),
                          "due": validate_date(data.get("dueOn"), "due date").isoformat(),
                          "frequency": data.get("frequency")}
                if fields["frequency"] not in {"once", "monthly", "yearly"}:
                    raise DomainError(422, "Choose a supported bill frequency.")
                version += 1
                statement(connection, """UPDATE budget_bills SET title=:title,category=:category,amount_cents=:amount,
                    due_on=:due,frequency=:frequency,version=:version WHERE household_id=:h AND id=:id""",
                    **fields, version=version, h=household, id=target)
            elif operation == "budget.bill.archive":
                version += 1
                statement(connection, "UPDATE budget_bills SET active=0,version=:version WHERE household_id=:h AND id=:id",
                          version=version, h=household, id=target)
            elif operation == "budget.bill.pay":
                paid_on = validate_date(data.get("paidOn"), "payment date").isoformat()
                paid_amount = amount_in_cents(data.get("amount"))
                statement(connection, """INSERT INTO budget_bill_payments(id,household_id,bill_id,due_on,paid_on,
                    amount_cents,mutation_id,recorded_by) VALUES(:payment,:h,:bill,:due,:paid,:amount,:mutation,:actor)""",
                    payment=str(uuid.uuid4()), h=household, bill=target, due=bill["due_on"], paid=paid_on,
                    amount=paid_amount, mutation=mutation.values["mutation"], actor=actor)
                version += 1
                if bill["frequency"] == "once":
                    statement(connection, "UPDATE budget_bills SET active=0,version=:version WHERE household_id=:h AND id=:id",
                              version=version, h=household, id=target)
                else:
                    next_due = _add_period(bill["due_on"], bill["frequency"])
                    statement(connection, "UPDATE budget_bills SET due_on=:due,version=:version WHERE household_id=:h AND id=:id",
                              due=next_due, version=version, h=household, id=target)
            else:
                raise DomainError(404, "This budget operation was not found.")
            current = dict(row(connection, "SELECT * FROM budget_bills WHERE id=:id AND household_id=:h",
                               id=target, h=household))
            _sync_bill_reminder(connection, user, current)
            mutation.finish(target, version)
            connection.commit()
            return 200, _bill_json(current), target

        if operation == "budget.expense.create":
            if mutation.replay_id:
                record = row(connection, "SELECT * FROM budget_expenses WHERE id=:id AND household_id=:h", id=entity, h=household)
                return 201, _expense_json(dict(record)), None
            fields = {"day": validate_date(data.get("date")).isoformat(), "category": _category(data.get("category")),
                      "description": clean(data.get("description"), 180, required=True),
                      "amount": amount_in_cents(data.get("amount"))}
            statement(connection, """INSERT INTO budget_expenses(id,household_id,expense_on,category,description,
                amount_cents,mutation_id,recorded_by) VALUES(:id,:h,:day,:category,:description,:amount,:mutation,:actor)""",
                id=entity, h=household, actor=actor, mutation=mutation.values["mutation"], **fields)
            mutation.finish(entity, 1)
            connection.commit()
            return 201, {"id": entity, "date": fields["day"], "category": fields["category"],
                         "description": fields["description"], "amountCents": fields["amount"],
                         "version": 1, "active": True}, entity

        if operation.startswith("budget.expense."):
            if operation == "budget.expense.create":
                raise DomainError(404, "This budget operation was not found.")
            record = _expense(connection, user, target,
                              active=not mutation.replay_id and operation not in {"budget.expense.archive", "budget.expense.restore"})
            if mutation.replay_id:
                return 200, _expense_json(record), None
            if operation == "budget.expense.restore" and record["active"]:
                raise DomainError(409, "This expense record is already active.")
            version = expected_version(data)
            if version != record["version"]:
                raise DomainError(409, "This expense record changed. Refresh and try again.")
            if operation == "budget.expense.update":
                fields = {"day": validate_date(data.get("date")).isoformat(),
                          "category": _category(data.get("category")),
                          "description": clean(data.get("description"), 180, required=True),
                          "amount": amount_in_cents(data.get("amount"))}
                version += 1
                statement(connection, """UPDATE budget_expenses SET expense_on=:day,category=:category,
                    description=:description,amount_cents=:amount,version=:version
                    WHERE household_id=:h AND id=:id""", **fields, version=version, h=household, id=target)
            elif operation == "budget.expense.archive":
                version += 1
                statement(connection, "UPDATE budget_expenses SET active=0,version=:version WHERE household_id=:h AND id=:id",
                          version=version, h=household, id=target)
            elif operation == "budget.expense.restore":
                version += 1
                statement(connection, "UPDATE budget_expenses SET active=1,version=:version WHERE household_id=:h AND id=:id",
                          version=version, h=household, id=target)
            else:
                raise DomainError(404, "This budget operation was not found.")
            current = _expense(connection, user, target, active=False)
            mutation.finish(target, version)
            connection.commit()
            return 200, _expense_json(current), target

        if operation.startswith("budget.target."):
            if operation == "budget.target.create":
                if mutation.replay_id:
                    record = _target(connection, user, entity)
                    return 201, {"id": entity, "month": record["month"], "category": record["category"],
                                 "amountCents": record["amount_cents"], "version": record["version"]}, None
                fields = {"month": validate_month(data.get("month")), "category": _category(data.get("category")),
                          "amount": amount_in_cents(data.get("amount"))}
                if row(connection, "SELECT 1 FROM budget_targets WHERE household_id=:h AND month=:month AND category=:category",
                       h=household, month=fields["month"], category=fields["category"]):
                    raise DomainError(409, "A target already exists for this category and month.")
                statement(connection, """INSERT INTO budget_targets(id,household_id,month,category,amount_cents,created_by)
                    VALUES(:id,:h,:month,:category,:amount,:actor)""", id=entity, h=household, actor=actor, **fields)
                mutation.finish(entity, 1)
                connection.commit()
                return 201, {"id": entity, "month": fields["month"], "category": fields["category"],
                             "amountCents": fields["amount"], "version": 1}, entity
            record = _target(connection, user, target, active=not mutation.replay_id and operation != "budget.target.archive")
            if mutation.replay_id:
                return 200, {"id": target, "month": record["month"], "category": record["category"],
                             "amountCents": record["amount_cents"], "version": record["version"]}, None
            if expected_version(data) != record["version"]:
                raise DomainError(409, "This monthly target changed. Refresh and try again.")
            version = record["version"] + 1
            if operation == "budget.target.update":
                amount = amount_in_cents(data.get("amount"))
                statement(connection, "UPDATE budget_targets SET amount_cents=:amount,version=:version WHERE household_id=:h AND id=:id",
                          amount=amount, version=version, h=household, id=target)
            elif operation == "budget.target.archive":
                statement(connection, "UPDATE budget_targets SET active=0,version=:version WHERE household_id=:h AND id=:id",
                          version=version, h=household, id=target)
            else:
                raise DomainError(404, "This budget operation was not found.")
            mutation.finish(target, version)
            connection.commit()
            return 200, {"id": target, "month": record["month"], "category": record["category"],
                         "amountCents": amount if operation == "budget.target.update" else record["amount_cents"],
                         "version": version}, target

        if operation.startswith("budget.goal."):
            if operation == "budget.goal.create":
                if mutation.replay_id:
                    return 201, _goal_json(_goal(connection, user, entity)), None
                fields = {"title": clean(data.get("title"), 100, required=True),
                          "target": amount_in_cents(data.get("targetAmount")),
                          "saved": amount_in_cents(data["savedAmount"]) if data.get("savedAmount") else 0,
                          "target_date": validate_date(data["targetDate"], "goal date").isoformat() if data.get("targetDate") else None,
                          "notes": clean(data.get("notes", ""), 500)}
                statement(connection, """INSERT INTO budget_goals(id,household_id,title,target_cents,saved_cents,
                    target_date,notes,created_by) VALUES(:id,:h,:title,:target,:saved,:target_date,:notes,:actor)""",
                    id=entity, h=household, actor=actor, **fields)
                mutation.finish(entity, 1)
                connection.commit()
                return 201, _goal_json(_goal(connection, user, entity)), entity
            goal = _goal(connection, user, target, active=operation != "budget.goal.archive")
            if mutation.replay_id:
                return 200, _goal_json(goal), None
            if expected_version(data) != goal["version"]:
                raise DomainError(409, "This savings goal changed. Refresh and try again.")
            version = goal["version"] + 1
            if operation == "budget.goal.update":
                title = clean(data.get("title"), 100, required=True)
                target_cents = amount_in_cents(data.get("targetAmount"))
                target_date = validate_date(data["targetDate"], "goal date").isoformat() if data.get("targetDate") else None
                notes = clean(data.get("notes", ""), 500)
                statement(connection, """UPDATE budget_goals SET title=:title,target_cents=:target,target_date=:target_date,
                    notes=:notes,version=:version WHERE household_id=:h AND id=:id""",
                    title=title, target=target_cents, target_date=target_date, notes=notes, version=version, h=household, id=target)
            elif operation == "budget.goal.deposit":
                deposit = amount_in_cents(data.get("amount"))
                saved = goal["saved_cents"] + deposit
                if saved > MAX_CENTS:
                    raise DomainError(422, "This savings balance is outside the supported range.")
                statement(connection, "UPDATE budget_goals SET saved_cents=:saved,version=:version WHERE household_id=:h AND id=:id",
                          saved=saved, version=version, h=household, id=target)
            elif operation == "budget.goal.archive":
                statement(connection, "UPDATE budget_goals SET active=0,version=:version WHERE household_id=:h AND id=:id",
                          version=version, h=household, id=target)
            else:
                raise DomainError(404, "This budget operation was not found.")
            mutation.finish(target, version)
            connection.commit()
            return 200, _goal_json(_goal(connection, user, target, active=False)), target

        raise DomainError(404, "This budget operation was not found.")


def csv_export(database, user, month):
    data = load(database, user, month)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["Household Six budget", data["month"]])
    writer.writerow(["Section", "Date or month", "Description", "Category", "Frequency", "Amount USD"])
    for income in data["income"]:
        writer.writerow(["Income", income["month"], _csv_text(income["source"]), "", "", _usd(income["amountCents"])])
    for bill in data["bills"]:
        writer.writerow(["Bill", bill["dueOn"], _csv_text(bill["title"]), _csv_text(bill["category"]), bill["frequency"], _usd(bill["amountCents"])])
    for payment in data["billPayments"]:
        writer.writerow(["Bill payment", payment["paidOn"], _csv_text(payment["title"]),
                         _csv_text(f"Due {payment['dueOn']}"), "", _usd(payment["amountCents"])])
    for expense in data["expenses"]:
        writer.writerow(["Expense", expense["date"], _csv_text(expense["description"]), _csv_text(expense["category"]), "", _usd(expense["amountCents"])])
    for target in data["targets"]:
        writer.writerow(["Target", target["month"], "", _csv_text(target["category"]), "", _usd(target["amountCents"])])
    for goal in data["goals"]:
        writer.writerow(["Savings goal", goal["targetDate"] or "", _csv_text(goal["title"]), "", "", _usd(goal["targetCents"])])
    writer.writerow(["Summary", data["month"], "Income", "", "", _usd(data["summary"]["incomeCents"])])
    writer.writerow(["Summary", data["month"], "Surplus or deficit", "", "", _usd(data["summary"]["surplusCents"])])
    return output.getvalue()


def csv_range_export(database, user, start_month, end_month):
    report = range_report(database, user, start_month, end_month)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["Household Six budget range", report["startMonth"], report["endMonth"]])
    writer.writerow(["Month", "Income USD", "Bills paid USD", "Expenses USD", "Surplus or deficit USD"])
    for period in report["periods"]:
        writer.writerow([period["month"], _usd(period["incomeCents"]), _usd(period["paidBillCents"]),
                         _usd(period["expenseCents"]), _usd(period["surplusCents"])])
    totals = report["totals"]
    writer.writerow(["Totals", _usd(totals["incomeCents"]), _usd(totals["paidBillCents"]),
                     _usd(totals["expenseCents"]), _usd(totals["surplusCents"])])
    writer.writerow([])
    writer.writerow(["Expense category", "Expenses USD"])
    for category in report["categories"]:
        writer.writerow([_csv_text(category["category"]), _usd(category["expenseCents"])])
    return output.getvalue()


def _usd(cents):
    sign = "-" if cents < 0 else ""
    absolute = abs(cents)
    return f"{sign}{absolute // 100}.{absolute % 100:02d}"


def _csv_text(value):
    text = str(value or "")
    return "'" + text if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text
