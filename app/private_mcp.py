"""Local, stdio-only MCP server with scoped credentials and proposal review."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import uuid
from zoneinfo import ZoneInfo

from app import assistant, calendar_service, chores, database, inventory, meals, mcp_rate_limits, property_care, rewards, shopping
from app.ledger import ADULT_ROLES
from app.mutations import DomainError, clean, row, statement

READ_SCOPES = {"calendar", "chores", "shopping", "meals", "rewards", "recipes", "inventory",
               "maintenance", "vehicles"}
PROPOSAL_SCOPES = {
    "grocery": "shopping", "calendar": "calendar", "chore": "chores",
    "meal": "meals", "recipe": "recipes", "inventory": "inventory", "maintenance": "maintenance",
}


def enabled():
    return os.environ.get("MCP_ENABLED", "false").lower() == "true"


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def audit(connection, actor, action, object_id=None):
    statement(connection, """INSERT INTO audit_log(id,household_id,actor_id,action,object_id)
        VALUES(:id,:household,:actor,:action,:object)""", id=str(uuid.uuid4()), household=actor["household_id"],
              actor=actor["id"], action=action, object=object_id)


def issue(engine, username, scopes, proposals=False, days=30):
    if proposals is True:
        requested_proposals = {"grocery"}
    elif proposals is False or proposals is None:
        requested_proposals = set()
    elif isinstance(proposals, (set, frozenset)):
        requested_proposals = set(proposals)
    else:
        requested_proposals = {"invalid"}
    if (not scopes or not scopes <= READ_SCOPES or not 1 <= days <= 90
            or not requested_proposals <= set(PROPOSAL_SCOPES)
            or any(PROPOSAL_SCOPES[action] not in scopes for action in requested_proposals)):
        raise DomainError(422, "Choose valid scopes and a credential lifetime of 1 to 90 days.")
    raw = secrets.token_urlsafe(40)
    grant_id = str(uuid.uuid4())
    expiry = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    with engine.begin() as connection:
        actor = row(connection, """SELECT id,household_id,role FROM users WHERE username=:name COLLATE NOCASE
                AND disabled_at IS NULL""", name=username)
        if not actor or actor["role"] not in ADULT_ROLES:
            raise DomainError(403, "Choose an enabled adult account.")
        result = scopes | {f"propose_{action}" for action in requested_proposals}
        statement(connection, """INSERT INTO mcp_grants(token_hash,id,household_id,actor_id,scopes,expires_at)
            VALUES(:hash,:id,:household,:actor,:scopes,:expiry)""", hash=token_hash(raw), id=grant_id,
                  household=actor["household_id"], actor=actor["id"], scopes=",".join(sorted(result)), expiry=expiry)
        audit(connection, actor, "mcp.grant.issue", grant_id)
    return grant_id, raw


def revoke(engine, username, grant_id):
    with engine.begin() as connection:
        actor = row(connection, """SELECT u.id,u.household_id,u.role FROM users u JOIN mcp_grants g
            ON g.actor_id=u.id AND g.household_id=u.household_id WHERE g.id=:id AND u.username=:name COLLATE NOCASE""",
                    id=grant_id, name=username)
        if not actor:
            raise DomainError(404, "This credential was not found.")
        statement(connection, """UPDATE mcp_grants SET revoked_at=CURRENT_TIMESTAMP
            WHERE id=:id AND household_id=:h AND actor_id=:actor AND revoked_at IS NULL""",
                  id=grant_id, h=actor["household_id"], actor=actor["id"])
        audit(connection, actor, "mcp.grant.revoke", grant_id)


def grant(connection, raw, scope=None):
    if not 30 <= len(raw) <= 120:
        raise DomainError(403, "This MCP credential was not accepted.")
    actor = row(connection, """SELECT u.id,u.role,u.household_id,h.timezone,g.scopes,g.id AS grant_id
        FROM mcp_grants g JOIN users u ON u.id=g.actor_id AND u.household_id=g.household_id
        JOIN households h ON h.id=g.household_id WHERE g.token_hash=:hash
        AND g.revoked_at IS NULL AND g.expires_at>CURRENT_TIMESTAMP AND u.disabled_at IS NULL""", hash=token_hash(raw))
    if not actor or actor["role"] not in ADULT_ROLES:
        raise DomainError(403, "This MCP credential was not accepted.")
    authorized = set(actor["scopes"].split(","))
    if scope and scope not in authorized:
        raise DomainError(403, "This MCP credential does not allow that action.")
    return dict(actor, authorized=authorized)


def proposed_grocery(engine, raw, title, quantity, category):
    return proposed_groceries(engine, raw, [{"title": title, "quantity": quantity, "category": category}])


def proposed_groceries(engine, raw, items):
    if not isinstance(items, list) or not 1 <= len(items) <= 10:
        raise DomainError(422, "Choose between one and ten grocery items.")
    fields = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {"title", "quantity", "category"}:
            raise DomainError(422, "Check the grocery items and try again.")
        fields.append({
            "title": clean(item.get("title"), 120, required=True),
            "quantity": clean(item.get("quantity", ""), 40),
            "category": clean(item.get("category", ""), 60),
        })
    return _submit_proposal(engine, raw, "grocery", "propose_grocery", {"items": fields})


def grocery_items_json(raw):
    if not isinstance(raw, str) or len(raw) > 12000:
        raise DomainError(422, "Check the grocery items and try again.")
    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        raise DomainError(422, "Check the grocery items and try again.") from None
    if not isinstance(items, list):
        raise DomainError(422, "Check the grocery items and try again.")
    return items


def _submit_proposal(engine, raw, kind, scope, data):
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        actor = grant(connection, raw, scope)
        assistant.admit(connection, actor["household_id"], False)
        proposal_id = str(uuid.uuid4())
        result = {"kind": kind, "data": data}
        statement(connection, """INSERT INTO assistant_jobs(id,household_id,actor_id,kind,state,result,expires_at)
            VALUES(:id,:h,:actor,:kind,'proposal',:result,datetime('now','+1 day'))""", id=proposal_id,
                  h=actor["household_id"], actor=actor["id"], kind=kind, result=json.dumps(result))
        audit(connection, actor, "mcp.proposal.create", proposal_id)
        connection.commit()
    return {"status": "awaiting_confirmation", "proposal": proposal_id}


def proposed_event(engine, raw, title, start, end, *, all_day=False, details="", category="general", calendar_id=""):
    title = clean(title, 120, required=True)
    details = clean(details, 1000)
    start = clean(start, 32, required=True)
    end = clean(end, 32, required=True)
    calendar_id = clean(calendar_id, 64) or None
    event = {"title": title, "details": details, "start": start, "end": end, "allDay": all_day,
             "category": category, "calendarId": calendar_id}
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        actor = grant(connection, raw, "propose_calendar")
        calendar_service.validate(connection, actor["household_id"], event, ZoneInfo(actor["timezone"]))
        assistant.admit(connection, actor["household_id"], False)
        proposal_id = str(uuid.uuid4())
        result = {"kind": "calendar", "data": {"events": [event]}}
        statement(connection, """INSERT INTO assistant_jobs(id,household_id,actor_id,kind,state,result,expires_at)
            VALUES(:id,:h,:actor,'calendar','proposal',:result,datetime('now','+1 day'))""", id=proposal_id,
                  h=actor["household_id"], actor=actor["id"], result=json.dumps(result))
        audit(connection, actor, "mcp.proposal.create", proposal_id)
        connection.commit()
    return {"status": "awaiting_confirmation", "proposal": proposal_id}


def proposed_chore(engine, raw, title, start, *, assignee="", repeat="once", routine="anytime", details=""):
    title = clean(title, 120, required=True)
    start = calendar_service.parse_date(start).isoformat()
    details = clean(details, 1000)
    if repeat not in ("once", "daily", "weekly") or routine not in ("anytime", "morning", "bedtime"):
        raise DomainError(422, "Choose an available routine and repeat schedule.")
    assignee = clean(assignee, 120)
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        actor = grant(connection, raw, "propose_chore")
        assignees = []
        if assignee:
            matches = list(statement(connection, """SELECT id FROM users WHERE household_id=:h
                AND disabled_at IS NULL AND role<>'display' AND display_name=:name COLLATE NOCASE
                ORDER BY id LIMIT 2""", h=actor["household_id"], name=assignee).mappings())
            if len(matches) != 1:
                raise DomainError(422, "Choose one active member of this household by display name.")
            assignees = [matches[0]["id"]]
        assistant.admit(connection, actor["household_id"], False)
        proposal_id = str(uuid.uuid4())
        data = {"title": title, "details": details, "start": start, "repeat": repeat, "routine": routine,
                "points": 0, "approvalRequired": True, "assignees": assignees}
        result = {"kind": "chore", "data": data}
        statement(connection, """INSERT INTO assistant_jobs(id,household_id,actor_id,kind,state,result,expires_at)
            VALUES(:id,:h,:actor,'chore','proposal',:result,datetime('now','+1 day'))""", id=proposal_id,
                  h=actor["household_id"], actor=actor["id"], result=json.dumps(result))
        audit(connection, actor, "mcp.proposal.create", proposal_id)
        connection.commit()
    return {"status": "awaiting_confirmation", "proposal": proposal_id}


def proposed_meal(engine, raw, title, day, slot, *, recipe_id="", servings=2, details=""):
    title = clean(title, 120)
    day = calendar_service.parse_date(day).isoformat()
    if slot not in meals.SLOTS:
        raise DomainError(422, "Choose a meal slot.")
    servings = meals.servings({"servings": servings})
    details = clean(details, 1000)
    recipe_id = clean(recipe_id, 64)
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        actor = grant(connection, raw, "propose_meal")
        recipe = row(connection, """SELECT i.title FROM items i JOIN recipes r
            ON r.id=i.id AND r.household_id=i.household_id
            WHERE i.household_id=:h AND i.id=:id AND i.kind='recipe' AND i.deleted_at IS NULL""",
                     h=actor["household_id"], id=recipe_id) if recipe_id else None
        if recipe_id and not recipe:
            raise DomainError(422, "Choose a recipe from this household.")
        if not title and not recipe:
            raise DomainError(422, "Give this meal a name or choose a recipe.")
        title = title or recipe["title"]
        assistant.admit(connection, actor["household_id"], False)
        proposal_id = str(uuid.uuid4())
        data = {"title": title, "date": day, "slot": slot, "recipeId": recipe_id,
                "servings": servings, "details": details}
        statement(connection, """INSERT INTO assistant_jobs(id,household_id,actor_id,kind,state,result,expires_at)
            VALUES(:id,:h,:actor,'meal','proposal',:result,datetime('now','+1 day'))""",
                  id=proposal_id, h=actor["household_id"], actor=actor["id"],
                  result=json.dumps({"kind": "meal", "data": data}))
        audit(connection, actor, "mcp.proposal.create", proposal_id)
        connection.commit()
    return {"status": "awaiting_confirmation", "proposal": proposal_id}


def proposed_recipe(engine, raw, title, servings, ingredients, *, instructions="", details="", tags=None):
    title = clean(title, 120, required=True)
    servings = meals.servings({"servings": servings})
    instructions, parsed, normalized_tags = meals.recipe_fields({
        "instructions": instructions, "ingredients": ingredients, "tags": tags or [],
    })
    data = {
        "title": title, "details": clean(details, 1000), "servings": servings,
        "instructions": instructions,
        "ingredients": [{key: item[key] for key in ("name", "quantity", "unit", "category")} for item in parsed],
        "tags": normalized_tags,
    }
    return _submit_proposal(engine, raw, "recipe", "propose_recipe", data)


def proposed_inventory(engine, raw, title, location, stock, *, unit="", threshold="0", expires_on="",
                       details="", barcode=""):
    title = clean(title, 120, required=True)
    details = clean(details, 1000)
    if location not in inventory.LOCATIONS:
        raise DomainError(422, "Choose an inventory location.")
    stock = inventory.quantity(stock)
    threshold = inventory.quantity(threshold)
    unit = clean(unit, 40)
    expires_on = calendar_service.parse_date(expires_on).isoformat() if expires_on else ""
    barcode = clean(barcode, 128)
    if any(not character.isprintable() for character in barcode):
        raise DomainError(422, "Enter a valid barcode.")
    data = {"title": title, "details": details, "location": location,
            "quantity": inventory.formatted(stock), "unit": unit,
            "threshold": inventory.formatted(threshold), "expiresOn": expires_on, "barcode": barcode}
    return _submit_proposal(engine, raw, "inventory", "propose_inventory", data)


def proposed_maintenance(engine, raw, title, due_on, *, category="general", asset_title="", location="",
                         instructions="", asset_notes="", frequency="once", interval_count=1, season="",
                         assigned_to="", estimated_cost_cents=0):
    title = clean(title, 120, required=True)
    assigned_name = clean(assigned_to, 120)
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        actor = grant(connection, raw, "propose_maintenance")
        assigned_id = ""
        if assigned_name:
            matches = list(statement(connection, """SELECT id FROM users WHERE household_id=:h
                AND disabled_at IS NULL AND role<>'display' AND display_name=:name COLLATE NOCASE
                ORDER BY id LIMIT 2""", h=actor["household_id"], name=assigned_name).mappings())
            if len(matches) != 1:
                raise DomainError(422, "Choose one active member of this household by display name.")
            assigned_id = matches[0]["id"]
        data = property_care.validate_maintenance_proposal(connection, actor, {
            "title": title,
            "category": category,
            "assetTitle": asset_title or title,
            "location": location,
            "instructions": instructions,
            "assetNotes": asset_notes,
            "frequency": frequency,
            "intervalCount": interval_count,
            "dueOn": due_on,
            "season": season,
            "assignedTo": assigned_id,
            "estimatedCostCents": estimated_cost_cents,
        })
        assistant.admit(connection, actor["household_id"], False)
        proposal_id = str(uuid.uuid4())
        statement(connection, """INSERT INTO assistant_jobs(id,household_id,actor_id,kind,state,result,expires_at)
            VALUES(:id,:h,:actor,'maintenance','proposal',:result,datetime('now','+1 day'))""",
                  id=proposal_id, h=actor["household_id"], actor=actor["id"],
                  result=json.dumps({"kind": "maintenance", "data": data}))
        audit(connection, actor, "mcp.proposal.create", proposal_id)
        connection.commit()
    return {"status": "awaiting_confirmation", "proposal": proposal_id}


def read_section(engine, raw, section):
    with engine.begin() as connection:
        actor = grant(connection, raw, section)
        audit(connection, actor, f"mcp.read.{section}", actor["grant_id"])
    if section == "calendar":
        return calendar_service.load(engine, actor, None, None)
    if section == "chores":
        return chores.load(engine, actor)
    if section == "shopping":
        return shopping.load(engine, actor, "default")
    if section == "meals":
        plan = meals.plan(engine, actor)
        return {key: plan[key] for key in ("weekStart", "weekEnd", "date", "meals")}
    if section == "rewards":
        return rewards.load(engine, actor)
    if section == "inventory":
        return inventory.load(engine, actor, "")
    if section == "recipes":
        return meals.recipes(engine, actor)
    care = property_care.load(engine, actor)
    if section == "maintenance":
        return {"schedules": care["schedules"], "history": care["history"], "templates": care["templates"]}
    if section == "vehicles":
        return {"vehicles": care["vehicles"], "services": care["services"]}
    raise DomainError(403, "This MCP credential does not allow that action.")


def read_shopping_lists(engine, raw):
    with engine.begin() as connection:
        actor = grant(connection, raw, "shopping")
        audit(connection, actor, "mcp.read.shopping_lists", actor["grant_id"])
    return shopping.load_all(engine, actor)


def scoped_summary(engine, raw):
    with engine.begin() as connection:
        actor = grant(connection, raw)
        audit(connection, actor, "mcp.read.summary", actor["grant_id"])
    scopes = actor["authorized"] & READ_SCOPES
    summary = {"date": datetime.now(ZoneInfo(actor["timezone"])).date().isoformat(), "sections": {}}
    for section in sorted(scopes & {"calendar", "chores", "shopping", "meals", "rewards"}):
        value = assistant.question_answer(engine, actor, section)
        summary["sections"][section] = {"count": len(value["lines"])}
    if "inventory" in scopes:
        items = inventory.load(engine, actor, "")["items"]
        summary["sections"]["inventory"] = {
            "items": len(items), "lowStock": sum(item["low"] for item in items),
            "expired": sum(item["expired"] for item in items),
        }
    if scopes & {"maintenance", "vehicles"}:
        care = property_care.load(engine, actor)
        if "maintenance" in scopes:
            summary["sections"]["maintenance"] = {"schedules": len(care["schedules"])}
        if "vehicles" in scopes:
            summary["sections"]["vehicles"] = {
                "vehicles": len(care["vehicles"]), "serviceRecords": len(care["services"]),
            }
    if "recipes" in scopes:
        recipes = meals.recipes(engine, actor)["recipes"]
        summary["sections"]["recipes"] = {"count": len(recipes)}
    return summary


def _request_token(context):
    headers = context.headers or {}
    authorization = next((value for name, value in headers.items() if name.casefold() == "authorization"), "")
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.casefold() != "bearer" or not token or len(token) > 256:
        raise DomainError(403, "This MCP credential was not accepted.")
    return token


def create_server(engine, raw):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    with engine.connect() as connection:
        actor = grant(connection, raw)
    server = MCPServer("Household Six")

    for topic in sorted(actor["authorized"] & READ_SCOPES):
        def make_reader(section):
            def reader() -> dict:
                """Read current household records allowed by this credential's section scope."""
                try:
                    return read_section(engine, raw, section)
                except DomainError as error:
                    raise ToolError(str(error)) from None
                except Exception:
                    raise ToolError("The household summary could not be read.") from None
            return reader

        server.tool(name=f"household_{topic}")(make_reader(topic))

    if "shopping" in actor["authorized"]:
        @server.tool(name="household_shopping_lists")
        def household_shopping_lists_tool() -> dict:
            """Read all household shopping lists and their active items."""
            try:
                return read_shopping_lists(engine, raw)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household shopping lists could not be read.") from None

    if actor["authorized"] & READ_SCOPES:
        @server.tool(name="household_summary")
        def household_summary_tool() -> dict:
            """Return counts for only the household sections this credential can read."""
            try:
                return scoped_summary(engine, raw)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household summary could not be read.") from None

    if "propose_grocery" in actor["authorized"]:
        @server.tool()
        def propose_grocery(title: str, quantity: str = "", category: str = "") -> dict:
            """Submit one grocery item for the associated household member to review in Six."""
            try:
                return proposed_grocery(engine, raw, title, quantity, category)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

        @server.tool(name="propose_groceries")
        def propose_groceries_tool(items_json: str) -> dict:
            """Submit one to ten grocery items together for an adult to review in Six.

            Pass items_json as an array of objects with title, quantity and category fields.
            Quantity and category may be omitted when unknown.
            """
            try:
                return proposed_groceries(engine, raw, grocery_items_json(items_json))
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_calendar" in actor["authorized"]:
        @server.tool()
        def propose_event(title: str, start: str, end: str, all_day: bool = False, details: str = "",
                          category: str = "general", calendar_id: str = "") -> dict:
            """Submit one calendar event for this household to review in Six."""
            try:
                return proposed_event(engine, raw, title, start, end, all_day=all_day, details=details,
                                      category=category, calendar_id=calendar_id)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_chore" in actor["authorized"]:
        @server.tool(name="propose_chore")
        def propose_chore_tool(title: str, start: str, assignee: str = "", repeat: str = "once",
                               routine: str = "anytime", details: str = "") -> dict:
            """Submit one household chore assignment for an adult to review in Six."""
            try:
                return proposed_chore(engine, raw, title, start, assignee=assignee, repeat=repeat,
                                      routine=routine, details=details)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_meal" in actor["authorized"]:
        @server.tool(name="propose_meal")
        def propose_meal_tool(title: str, day: str, slot: str, recipe_id: str = "", servings: int = 2,
                              details: str = "") -> dict:
            """Submit a planned meal for the associated household adult to review in Six."""
            try:
                return proposed_meal(engine, raw, title, day, slot, recipe_id=recipe_id,
                                     servings=servings, details=details)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_recipe" in actor["authorized"]:
        @server.tool(name="propose_recipe")
        def propose_recipe_tool(title: str, servings: int, ingredients_json: str, instructions: str = "",
                                details: str = "", tags_json: str = "[]") -> dict:
            """Submit a structured recipe for the associated household adult to review in Six.

            Pass ingredients_json as an array of objects with name, quantity, unit and category fields.
            Leave quantity blank if it is unknown. Pass tags_json as an array of strings.
            """
            if len(ingredients_json) > 24000 or len(tags_json) > 2000:
                raise ToolError("The household proposal could not be submitted.")
            try:
                ingredients = json.loads(ingredients_json)
                tags = json.loads(tags_json)
                if not isinstance(ingredients, list) or not isinstance(tags, list):
                    raise DomainError(422, "Check the recipe ingredients and tags.")
                return proposed_recipe(engine, raw, title, servings, ingredients,
                                       instructions=instructions, details=details, tags=tags)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except (json.JSONDecodeError, TypeError):
                raise ToolError("Check the recipe ingredients and tags.") from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_inventory" in actor["authorized"]:
        @server.tool(name="propose_inventory")
        def propose_inventory_tool(title: str, location: str, quantity: str, unit: str = "",
                                   threshold: str = "0", expires_on: str = "", details: str = "",
                                   barcode: str = "") -> dict:
            """Submit one pantry, refrigerator or freezer item for adult review in Six."""
            try:
                return proposed_inventory(engine, raw, title, location, quantity, unit=unit,
                                          threshold=threshold, expires_on=expires_on,
                                          details=details, barcode=barcode)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_maintenance" in actor["authorized"]:
        @server.tool(name="propose_maintenance")
        def propose_maintenance_tool(title: str, due_on: str, category: str = "general", asset_title: str = "",
                                     location: str = "", instructions: str = "", asset_notes: str = "",
                                     frequency: str = "once", interval_count: int = 1, season: str = "",
                                     assigned_to: str = "", estimated_cost_cents: int = 0) -> dict:
            """Submit a household maintenance schedule for an adult to review in Six."""
            try:
                return proposed_maintenance(
                    engine, raw, title, due_on, category=category, asset_title=asset_title, location=location,
                    instructions=instructions, asset_notes=asset_notes, frequency=frequency,
                    interval_count=interval_count, season=season, assigned_to=assigned_to,
                    estimated_cost_cents=estimated_cost_cents,
                )
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    return server


def create_http_server(engine):
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.server.mcpserver import Context

    server = MCPServer("Household Six")
    read_scopes = READ_SCOPES
    proposal_scopes = {f"propose_{kind}" for kind in PROPOSAL_SCOPES}

    def request_token(context):
        return _request_token(context)

    for topic in sorted(read_scopes):
        def make_reader(section):
            def reader(ctx: Context) -> dict:
                """Read current household records allowed by this credential's section scope."""
                try:
                    return read_section(engine, request_token(ctx), section)
                except DomainError as error:
                    raise ToolError(str(error)) from None
                except Exception:
                    raise ToolError("The household summary could not be read.") from None
            return reader

        server.tool(name=f"household_{topic}")(make_reader(topic))

    @server.tool(name="household_shopping_lists")
    def household_shopping_lists_tool(ctx: Context) -> dict:
        """Read all household shopping lists and their active items."""
        try:
            return read_shopping_lists(engine, request_token(ctx))
        except DomainError as error:
            raise ToolError(str(error)) from None
        except Exception:
            raise ToolError("The household shopping lists could not be read.") from None

    if read_scopes:
        @server.tool(name="household_summary")
        def household_summary_tool(ctx: Context) -> dict:
            """Return counts for only the household sections this credential can read."""
            try:
                return scoped_summary(engine, request_token(ctx))
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household summary could not be read.") from None

    if "propose_grocery" in proposal_scopes:
        @server.tool()
        def propose_grocery(title: str, quantity: str = "", category: str = "", ctx: Context = None) -> dict:
            """Submit one grocery item for the associated household member to review in Six."""
            try:
                return proposed_grocery(engine, request_token(ctx), title, quantity, category)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

        @server.tool(name="propose_groceries")
        def propose_groceries_tool(items_json: str, ctx: Context = None) -> dict:
            """Submit one to ten grocery items together for an adult to review in Six.

            Pass items_json as an array of objects with title, quantity and category fields.
            Quantity and category may be omitted when unknown.
            """
            try:
                return proposed_groceries(engine, request_token(ctx), grocery_items_json(items_json))
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_calendar" in proposal_scopes:
        @server.tool()
        def propose_event(title: str, start: str, end: str, all_day: bool = False, details: str = "",
                          category: str = "general", calendar_id: str = "", ctx: Context = None) -> dict:
            """Submit one calendar event for this household to review in Six."""
            try:
                return proposed_event(engine, request_token(ctx), title, start, end, all_day=all_day, details=details,
                                      category=category, calendar_id=calendar_id)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_chore" in proposal_scopes:
        @server.tool(name="propose_chore")
        def propose_chore_tool(title: str, start: str, assignee: str = "", repeat: str = "once",
                               routine: str = "anytime", details: str = "", ctx: Context = None) -> dict:
            """Submit one household chore assignment for an adult to review in Six."""
            try:
                return proposed_chore(engine, request_token(ctx), title, start, assignee=assignee, repeat=repeat,
                                      routine=routine, details=details)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_meal" in proposal_scopes:
        @server.tool(name="propose_meal")
        def propose_meal_tool(title: str, day: str, slot: str, recipe_id: str = "", servings: int = 2,
                              details: str = "", ctx: Context = None) -> dict:
            """Submit a planned meal for the associated household adult to review in Six."""
            try:
                return proposed_meal(engine, request_token(ctx), title, day, slot, recipe_id=recipe_id,
                                     servings=servings, details=details)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_recipe" in proposal_scopes:
        @server.tool(name="propose_recipe")
        def propose_recipe_tool(title: str, servings: int, ingredients_json: str, instructions: str = "",
                                details: str = "", tags_json: str = "[]", ctx: Context = None) -> dict:
            """Submit a structured recipe for the associated household adult to review in Six.

            Pass ingredients_json as an array of objects with name, quantity, unit and category fields.
            Leave quantity blank if it is unknown. Pass tags_json as an array of strings.
            """
            if (not isinstance(ingredients_json, str) or not isinstance(tags_json, str)
                    or len(ingredients_json) > 24000 or len(tags_json) > 2000):
                raise ToolError("The household proposal could not be submitted.")
            try:
                ingredients = json.loads(ingredients_json)
                tags = json.loads(tags_json)
                if not isinstance(ingredients, list) or not isinstance(tags, list):
                    raise DomainError(422, "Check the recipe ingredients and tags.")
                return proposed_recipe(engine, request_token(ctx), title, servings, ingredients,
                                       instructions=instructions, details=details, tags=tags)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except (json.JSONDecodeError, TypeError):
                raise ToolError("Check the recipe ingredients and tags.") from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_inventory" in proposal_scopes:
        @server.tool(name="propose_inventory")
        def propose_inventory_tool(title: str, location: str, quantity: str, unit: str = "",
                                   threshold: str = "0", expires_on: str = "", details: str = "",
                                   barcode: str = "", ctx: Context = None) -> dict:
            """Submit one pantry, refrigerator or freezer item for adult review in Six."""
            try:
                return proposed_inventory(engine, request_token(ctx), title, location, quantity, unit=unit,
                                          threshold=threshold, expires_on=expires_on,
                                          details=details, barcode=barcode)
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    if "propose_maintenance" in proposal_scopes:
        @server.tool(name="propose_maintenance")
        def propose_maintenance_tool(title: str, due_on: str, category: str = "general", asset_title: str = "",
                                     location: str = "", instructions: str = "", asset_notes: str = "",
                                     frequency: str = "once", interval_count: int = 1, season: str = "",
                                     assigned_to: str = "", estimated_cost_cents: int = 0,
                                     ctx: Context = None) -> dict:
            """Submit a household maintenance schedule for an adult to review in Six."""
            try:
                return proposed_maintenance(
                    engine, request_token(ctx), title, due_on, category=category, asset_title=asset_title,
                    location=location, instructions=instructions, asset_notes=asset_notes,
                    frequency=frequency, interval_count=interval_count, season=season,
                    assigned_to=assigned_to, estimated_cost_cents=estimated_cost_cents,
                )
            except DomainError as error:
                raise ToolError(str(error)) from None
            except Exception:
                raise ToolError("The household proposal could not be submitted.") from None

    return server


class _McpHttpGuard:
    """Bearer authorization and per-grant rate limiting before MCP dispatch."""
    def __init__(self, app, engine, path, requests_per_minute):
        self.app = app
        self.engine = engine
        self.path = Path(engine.url.database)
        self.requests_per_minute = requests_per_minute

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return
        path = scope.get("path", "")
        if path not in ("", "/", "/mcp"):
            return await _send_http_error(scope, receive, send, 404, "MCP endpoint not found.")
        authorization_values = [value.decode("latin-1") for key, value in scope.get("headers", [])
                                if key.decode("latin-1").casefold() == "authorization"]
        authorization = authorization_values[0] if len(authorization_values) == 1 else ""
        scheme, separator, raw = authorization.partition(" ")
        if not separator or scheme.casefold() != "bearer" or not raw or len(raw) > 256:
            if not self._limit_invalid_address(scope):
                return await _send_http_error(scope, receive, send, 429, "MCP request rate limit reached.")
            return await _send_http_error(scope, receive, send, 401, "A valid MCP bearer credential is required.")
        try:
            with self.engine.connect() as connection:
                actor = grant(connection, raw)
        except DomainError:
            if not self._limit_invalid_address(scope):
                return await _send_http_error(scope, receive, send, 429, "MCP request rate limit reached.")
            return await _send_http_error(scope, receive, send, 401, "A valid MCP bearer credential is required.")
        if not mcp_rate_limits.allow(self.path, f"grant:{actor['grant_id']}",
                                    limit=self.requests_per_minute):
            return await _send_http_error(scope, receive, send, 429, "MCP request rate limit reached.")
        forwarded = dict(scope)
        forwarded["path"] = "/"
        forwarded["raw_path"] = b"/"
        return await self.app(forwarded, receive, send)

    def _limit_invalid_address(self, scope):
        client = scope.get("client")
        address = client[0] if isinstance(client, (tuple, list)) and client else "unknown"
        return mcp_rate_limits.allow(self.path, f"invalid-client:{address}", limit=30)


async def _send_http_error(scope, receive, send, status, message):
    from starlette.responses import JSONResponse
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    response = JSONResponse({"error": message}, status_code=status, headers=headers)
    await response(scope, receive, send)


def create_http_application(engine, *, allowed_hosts, allowed_origins, requests_per_minute=120):
    """Build an optional stateless Streamable HTTP endpoint protected by household grants."""
    from mcp.server.transport_security import TransportSecuritySettings

    from urllib.parse import urlsplit

    def valid_host(host):
        return (isinstance(host, str) and bool(host) and not any(
            character in host for character in ("/", "\\", "*", "@", " ", "\t", "\r", "\n")
        ))

    def valid_origin(origin):
        if not isinstance(origin, str) or not origin or any(character.isspace() for character in origin):
            return False
        try:
            parsed = urlsplit(origin)
            parsed.port  # Reject malformed port syntax in deployment configuration.
        except ValueError:
            return False
        return (parsed.scheme in {"http", "https"} and bool(parsed.netloc)
                and parsed.username is None and parsed.password is None and parsed.path == ""
                and not parsed.query and not parsed.fragment and "*" not in origin)
    if (not isinstance(requests_per_minute, int) or not 10 <= requests_per_minute <= 1000
            or not isinstance(allowed_hosts, (list, tuple)) or not allowed_hosts
            or any(not valid_host(host) for host in allowed_hosts)
            or not isinstance(allowed_origins, (list, tuple))
            or any(not valid_origin(origin) for origin in allowed_origins)):
        raise ValueError("MCP HTTP requires bounded request limits and explicit host/origin lists.")
    server = create_http_server(engine)
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(allowed_hosts),
        allowed_origins=list(allowed_origins),
    )
    app = server.streamable_http_app(
        streamable_http_path="/", json_response=True, stateless_http=True,
        max_request_body_size=1024 * 1024, session_idle_timeout=300, max_sessions=64,
        transport_security=transport_security,
    )
    return server, _McpHttpGuard(app, engine, Path(engine.url.database), requests_per_minute)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    add = sub.add_parser("issue")
    add.add_argument("username")
    add.add_argument("--scopes", default="calendar,chores,shopping,meals,rewards")
    add.add_argument("--allow-grocery-proposals", action="store_true")
    add.add_argument("--allow-calendar-proposals", action="store_true")
    add.add_argument("--allow-chore-proposals", action="store_true")
    add.add_argument("--allow-meal-proposals", action="store_true")
    add.add_argument("--allow-recipe-proposals", action="store_true")
    add.add_argument("--allow-inventory-proposals", action="store_true")
    add.add_argument("--allow-maintenance-proposals", action="store_true")
    add.add_argument("--days", type=int, default=30)
    remove = sub.add_parser("revoke")
    remove.add_argument("username")
    remove.add_argument("grant_id")
    args = parser.parse_args()
    if not enabled():
        raise SystemExit("Private MCP is disabled.")
    path = Path(os.environ.get("DATA_DIR", database.ROOT / "data")) / "household.sqlite3"
    if not path.is_file():
        raise SystemExit("Initialize Household Six before configuring MCP.")
    engine = database.engine(path)
    try:
        if args.command == "issue":
            proposals = {name for name, enabled in (
                ("grocery", args.allow_grocery_proposals), ("calendar", args.allow_calendar_proposals),
                ("chore", args.allow_chore_proposals), ("meal", args.allow_meal_proposals),
                ("recipe", args.allow_recipe_proposals), ("inventory", args.allow_inventory_proposals),
                ("maintenance", args.allow_maintenance_proposals),
            ) if enabled}
            grant_id, raw = issue(engine, args.username, set(args.scopes.split(",")), proposals, args.days)
            print(f"Credential ID {grant_id}")
            print(f"MCP_TOKEN={raw}")
        elif args.command == "revoke":
            revoke(engine, args.username, args.grant_id)
        else:
            create_server(engine, os.environ.get("MCP_TOKEN", "")).run()
    except DomainError as error:
        raise SystemExit(str(error)) from None
    except ImportError:
        raise SystemExit("Install requirements-optional.lock to use MCP.") from None


if __name__ == "__main__":
    main()
