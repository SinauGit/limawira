from odoo import fields, models
from odoo.exceptions import UserError
import base64
import json
import re

PERMS = ("perm_read", "perm_write", "perm_create", "perm_unlink")
PERM_LABELS = ("read", "write", "create", "unlink")
MENU_CTX = {"ir.ui.menu.full_list": True}
STRING_RE = re.compile(r"'[^']*'|\"[^\"]*\"")
NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?!\w)")
RESTRICT_MODELS = ("ir.ui.menu", "ir.ui.view")


def has_literal_id(domain):
    return bool(NUMBER_RE.search(STRING_RE.sub("", domain or "")))


def perm_text(values):
    labels = [label for key, label in zip(PERMS, PERM_LABELS) if values.get(key)]
    return ", ".join(labels) or "tanpa izin"


class _Plan:
    def __init__(self):
        self.rows = []

    def add(self, unit, kind, action, description, detail=False, warning=False, payload=None):
        self.rows.append({
            "unit": unit,
            "kind": kind,
            "action": action,
            "description": description,
            "detail": detail,
            "warning": warning,
            "apply": action in ("add", "change"),
            "payload": json.dumps(payload) if payload else False,
        })

    def blocked(self, unit, kind, description):
        self.add(unit, kind, "blocked", description)

    def vals(self, wizard_id):
        return [dict(row, wizard_id=wizard_id, sequence=i) for i, row in enumerate(self.rows, 1)]


class UserGroupTransferWizard(models.TransientModel):
    _name = "user.group.transfer.wizard"
    _description = "Export/Import User Membership & Groups (by XML ID)"

    mode = fields.Selection([
        ("export", "Export"),
        ("import", "Import"),
    ], required=True, default="export")

    scope = fields.Selection([
        ("user", "User Membership"),
        ("group", "Groups"),
    ], required=True, default="user")

    user_ids = fields.Many2many("res.users", string="Users (optional)")
    include_inactive = fields.Boolean(string="Sertakan user inactive", default=False)
    group_ids = fields.Many2many("res.groups", string="Groups (optional)")

    export_file = fields.Binary(readonly=True)
    export_filename = fields.Char(readonly=True)
    import_file = fields.Binary(string="File JSON untuk Import")
    import_filename = fields.Char()

    state = fields.Selection([
        ("draft", "Draft"),
        ("preview", "Pratinjau"),
        ("done", "Selesai"),
    ], default="draft", required=True)
    line_ids = fields.One2many("user.group.transfer.line", "wizard_id", string="Pratinjau")
    import_log = fields.Text(string="Hasil", readonly=True)

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "view_mode": "form",
            "res_id": self.id,
            "target": "new",
        }

    def _open_lines(self):
        return {
            "type": "ir.actions.act_window",
            "name": "Pratinjau Import",
            "res_model": "user.group.transfer.line",
            "view_mode": "list",
            "views": [(self.env.ref("export_user.view_user_group_transfer_line_list").id, "list")],
            "search_view_id": self.env.ref("export_user.view_user_group_transfer_line_search").id,
            "domain": [("wizard_id", "=", self.id)],
            "context": {"search_default_group_unit": 1},
            "target": "current",
        }

    def action_open_lines(self):
        self.ensure_one()
        return self._open_lines()

    def _split_external_ids(self, records):
        xmlids = records.get_external_id()
        ok, missing = [], []
        for r in records:
            xid = xmlids.get(r.id)
            if xid:
                ok.append((r, xid))
            else:
                missing.append(r)
        return ok, missing

    def _ref(self, xid, expected_model):
        if not xid or not isinstance(xid, str):
            return None
        rec = self.env.ref(xid, raise_if_not_found=False)
        if rec and rec._name == expected_model:
            return rec.sudo()
        return None

    def action_export(self):
        self.ensure_one()
        if self.scope == "user":
            return self._export_user_membership()
        return self._export_groups()

    def _export_user_membership(self):
        domain = []
        if not self.include_inactive:
            domain.append(("active", "=", True))
        if self.user_ids:
            domain.append(("id", "in", self.user_ids.ids))
        users = self.env["res.users"].sudo().search(domain)

        payload = {"type": "user_membership", "items": []}
        for u in users:
            g_ok, g_missing = self._split_external_ids(u.groups_id)
            payload["items"].append({
                "login": u.login,
                "name": u.name,
                "groups_xmlids": [xid for (_g, xid) in g_ok],
                "groups_names_fallback": [g.name for g in g_missing] if g_missing else [],
                "groups_fallback": [
                    {"name": g.name, "category": g.category_id.name or None}
                    for g in g_missing
                ],
            })

        data = json.dumps(payload, indent=2).encode("utf-8")
        self.export_file = base64.b64encode(data)
        self.export_filename = "user_groups_export.json"
        return self._reopen()

    def _export_groups(self):
        domain = []
        if self.group_ids:
            domain.append(("id", "in", self.group_ids.ids))
        Group = self.env["res.groups"].sudo()
        groups = Group.search(domain)

        Menu = self.env["ir.ui.menu"].sudo().with_context(**MENU_CTX)
        View = self.env["ir.ui.view"].sudo()
        Acc = self.env["ir.model.access"].sudo()
        Rule = self.env["ir.rule"].sudo()

        payload = {"type": "groups", "items": []}

        def _xid(rec):
            if not rec:
                return None
            return rec.get_external_id().get(rec.id)

        for g in groups:
            g_xid = _xid(g)
            cat = g.category_id
            cat_xid = _xid(cat)
            imp_ok, imp_missing = self._split_external_ids(g.implied_ids)

            menus_xids, menus_fallback = [], []
            for m in Menu.search([("groups_id", "in", g.id)]):
                mx = _xid(m)
                if mx:
                    menus_xids.append(mx)
                else:
                    menus_fallback.append({
                        "name": m.name,
                        "complete_name": getattr(m, "complete_name", None),
                    })

            views_xids, views_fallback = [], []
            for v in View.search([("groups_id", "in", g.id)]):
                vx = _xid(v)
                if vx:
                    views_xids.append(vx)
                else:
                    views_fallback.append({
                        "name": v.name,
                        "model": v.model,
                        "type": v.type,
                    })

            acc_items = []
            for a in Acc.search([("group_id", "=", g.id)]):
                acc_items.append({
                    "xmlid": _xid(a),
                    "name": a.name,
                    "model": a.model_id.model,
                    "perm_read": a.perm_read,
                    "perm_write": a.perm_write,
                    "perm_create": a.perm_create,
                    "perm_unlink": a.perm_unlink,
                })

            rule_items = []
            for r in Rule.search([("groups", "in", g.id)]):
                r_is_global = getattr(r, "global", getattr(r, "global_", False))
                rule_items.append({
                    "xmlid": _xid(r),
                    "name": r.name,
                    "model": r.model_id.model,
                    "domain": r.domain_force or "[]",
                    "active": bool(r.active),
                    "global": bool(r_is_global),
                    "perm_read": bool(r.perm_read),
                    "perm_write": bool(r.perm_write),
                    "perm_create": bool(r.perm_create),
                    "perm_unlink": bool(r.perm_unlink),
                })

            payload["items"].append({
                "group_xmlid": g_xid,
                "name": g.name,
                "category_xmlid": cat_xid,
                "category_name_fallback": cat.name if (cat and not cat_xid) else None,
                "share": bool(getattr(g, "share", False)),
                "implied_groups_xmlids": [x for x in (i[1] for i in imp_ok) if x],
                "implied_groups_fallback": [
                    {"name": ig.name,
                     "category": ig.category_id.name if ig.category_id else None}
                    for ig in imp_missing
                ],
                "menus_xmlids": menus_xids,
                "menus_fallback": menus_fallback,
                "views_xmlids": views_xids,
                "views_fallback": views_fallback,
                "access_rights": acc_items,
                "record_rules": rule_items,
            })

        data = json.dumps(payload, indent=2).encode("utf-8")
        self.export_file = base64.b64encode(data)
        self.export_filename = "groups_export.json"
        return self._reopen()

    def _load_payload(self):
        if not self.import_file:
            raise UserError("Unggah file JSON terlebih dahulu.")
        try:
            payload = json.loads(base64.b64decode(self.import_file).decode("utf-8"))
        except Exception as e:
            raise UserError("File bukan JSON valid: %s" % e)
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise UserError("Struktur file tidak dikenali.")
        return payload

    def action_preview(self):
        self.ensure_one()
        payload = self._load_payload()
        ptype = payload.get("type")
        plan = _Plan()
        if ptype == "groups":
            self._plan_groups(payload["items"], plan)
        elif ptype == "user_membership":
            self._plan_users(payload["items"], plan)
        else:
            raise UserError("Tipe file '%s' tidak dikenali." % ptype)
        self.line_ids.unlink()
        if not plan.rows:
            self.write({"state": "done", "import_log": "Tidak ada perbedaan antara file dan database ini."})
            return self._reopen()
        self.env["user.group.transfer.line"].create(plan.vals(self.id))
        self.write({"state": "preview", "import_log": False})
        return self._open_lines()

    def _find_category(self, cat_xmlid, cat_name):
        Category = self.env["ir.module.category"].sudo()
        if not cat_xmlid and not cat_name:
            return Category.browse(), None
        cat = self._ref(cat_xmlid, "ir.module.category")
        if cat:
            return cat, None
        if not cat_name:
            return Category.browse(), "xmlid"
        cand = Category.search([("name", "=", cat_name)], limit=2)
        if len(cand) == 1:
            return cand, None
        if len(cand) > 1:
            return Category.browse(), "ambigu"
        return Category.browse(), "belum ada"

    def _resolve_group(self, gref):
        Group = self.env["res.groups"].sudo()
        group = self._ref(gref.get("xmlid"), "res.groups")
        if group:
            return group, None
        cat, problem = self._find_category(gref.get("cat_xmlid"), gref.get("cat_name"))
        if problem:
            return Group.browse(), problem
        found = Group.search([
            ("name", "=", gref.get("name")),
            ("category_id", "=", cat.id or False),
        ], limit=2)
        if len(found) > 1:
            return Group.browse(), "ambigu"
        return found, (None if found else "belum ada")

    def _match_planned(self, planned, xid=None, name=None, category=None):
        found = []
        for gref in planned:
            if xid:
                if gref.get("xmlid") == xid:
                    found.append(gref)
            elif name and gref.get("name") == name:
                if not category or not gref.get("cat_name") or gref["cat_name"] == category:
                    found.append(gref)
        return found[0] if len(found) == 1 else None

    def _resolve_implied(self, row, planned):
        Group = self.env["res.groups"].sudo()
        wanted, unresolved, pending = set(), [], []
        for xid in (row.get("implied_groups_xmlids") or []):
            g = self._ref(xid, "res.groups")
            if g:
                wanted.add(g.id)
                continue
            gref = self._match_planned(planned, xid=xid)
            if gref:
                pending.append(gref)
            else:
                unresolved.append("Implied group '%s' tidak ada di database ini" % xid)
        for item in (row.get("implied_groups_fallback") or []):
            iname = item.get("name")
            if not iname:
                continue
            dom = [("name", "=", iname)]
            if item.get("category"):
                dom.append(("category_id.name", "=", item["category"]))
            else:
                dom.append(("category_id", "=", False))
            cand = Group.search(dom, limit=2)
            if len(cand) == 1:
                wanted.add(cand.id)
                continue
            gref = None if cand else self._match_planned(planned, name=iname, category=item.get("category"))
            if gref:
                pending.append(gref)
            else:
                unresolved.append("Implied group '%s' tidak ditemukan/ambigu" % iname)
        return wanted, unresolved, pending

    def _resolve_menus(self, row):
        Menu = self.env["ir.ui.menu"].sudo().with_context(**MENU_CTX)
        wanted, unresolved = set(), []
        for xid in (row.get("menus_xmlids") or []):
            ref = self._ref(xid, "ir.ui.menu")
            if ref:
                wanted.add(ref.id)
            else:
                unresolved.append("Menu '%s' tidak ditemukan" % xid)
        for item in (row.get("menus_fallback") or []):
            mname = item.get("name")
            if not mname:
                continue
            cand = Menu.search([("name", "=", mname)])
            if item.get("complete_name"):
                cand = cand.filtered(lambda m: m.complete_name == item["complete_name"])
            if len(cand) == 1:
                wanted.add(cand.id)
            else:
                unresolved.append("Menu '%s' ambigu/tidak ditemukan" % (item.get("complete_name") or mname))
        return wanted, unresolved

    def _resolve_views(self, row):
        View = self.env["ir.ui.view"].sudo().with_context(active_test=False)
        wanted, unresolved = set(), []
        for xid in (row.get("views_xmlids") or []):
            ref = self._ref(xid, "ir.ui.view")
            if ref:
                wanted.add(ref.id)
            else:
                unresolved.append("View '%s' tidak ditemukan" % xid)
        for item in (row.get("views_fallback") or []):
            dom = [(k, "=", item[k]) for k in ("name", "model", "type") if item.get(k)]
            if not dom:
                continue
            cand = View.search(dom, limit=2)
            if len(cand) == 1:
                wanted.add(cand.id)
            else:
                unresolved.append("View '%s' ambigu/tidak ditemukan" % item.get("name"))
        return wanted, unresolved

    def _group_ref(self, row):
        return {
            "xmlid": row.get("group_xmlid"),
            "name": row.get("name"),
            "cat_xmlid": row.get("category_xmlid"),
            "cat_name": row.get("category_name_fallback"),
        }

    def _planned_groups(self, rows):
        planned = []
        for row in rows:
            if not row.get("name"):
                continue
            gref = self._group_ref(row)
            group, problem = self._resolve_group(gref)
            if problem == "belum ada":
                planned.append(gref)
        return planned

    def _plan_groups(self, items, plan):
        rows = [row for row in items if isinstance(row, dict)]
        planned = self._planned_groups(rows)
        for row in rows:
            self._plan_group_row(row, plan, planned)

    def _plan_group_row(self, row, plan, planned):
        Group = self.env["res.groups"].sudo()
        name = row.get("name")
        if not name:
            plan.blocked("(tanpa nama)", "group", "Baris grup tanpa nama")
            return
        unit = name
        gref = {
            "xmlid": row.get("group_xmlid"),
            "name": name,
            "cat_xmlid": row.get("category_xmlid"),
            "cat_name": row.get("category_name_fallback"),
        }
        group, problem = self._resolve_group(gref)
        if problem == "ambigu":
            plan.blocked(unit, "group", "Grup '%s' ambigu di database ini (lebih dari satu cocok)" % name)
            return
        if problem == "xmlid":
            plan.blocked(unit, "group", "Kategori grup '%s' (XML ID %s) tidak ada di database ini" % (
                name, gref["cat_xmlid"]))
            return
        if problem == "belum ada":
            cat_note = ""
            cat, cproblem = self._find_category(gref["cat_xmlid"], gref["cat_name"])
            if cproblem == "belum ada":
                cat_note = " beserta kategori '%s'" % gref["cat_name"]
            plan.add(unit, "group", "add", "Buat grup '%s'%s" % (name, cat_note), payload={
                "op": "group_create", "gref": gref, "share": bool(row.get("share", False)),
            })
            group = Group.browse()
        else:
            self._plan_group_attributes(group, row, gref, unit, plan)

        gid = group.id or None
        if "implied_groups_xmlids" in row or "implied_groups_fallback" in row:
            self._plan_implied(group, gid, gref, row, unit, plan, planned)
        if "menus_xmlids" in row or "menus_fallback" in row:
            wanted, unresolved = self._resolve_menus(row)
            Menu = self.env["ir.ui.menu"].sudo().with_context(**MENU_CTX)
            self._plan_restrictions("menu", Menu, group, gid, gref, wanted, unresolved, unit, plan)
        if "views_xmlids" in row or "views_fallback" in row:
            wanted, unresolved = self._resolve_views(row)
            View = self.env["ir.ui.view"].sudo().with_context(active_test=False)
            self._plan_restrictions("view", View, group, gid, gref, wanted, unresolved, unit, plan)
        if "access_rights" in row:
            self._plan_access(group, gid, gref, row.get("access_rights") or [], unit, plan)
        if "record_rules" in row:
            self._plan_rules(group, gid, gref, row.get("record_rules") or [], unit, plan)

    def _plan_group_attributes(self, group, row, gref, unit, plan):
        vals, details = {}, []
        if group.name != row.get("name"):
            vals["name"] = row.get("name")
            details.append("nama: dev '%s' | live '%s'" % (row.get("name"), group.name))
        if "share" in row and bool(group.share) != bool(row.get("share")):
            vals["share"] = bool(row.get("share"))
            details.append("share: dev %s | live %s" % (bool(row.get("share")), bool(group.share)))
        cat, cproblem = self._find_category(gref["cat_xmlid"], gref["cat_name"])
        if cproblem:
            plan.blocked(unit, "group", "Kategori grup tidak dapat dicocokkan di database ini (%s)" % cproblem)
        elif cat != group.category_id:
            vals["category_id"] = cat.id or False
            details.append("kategori: dev '%s' | live '%s'" % (
                cat.display_name or "-", group.category_id.display_name or "-"))
        if vals:
            plan.add(unit, "group", "change", "Ubah atribut grup", detail="\n".join(details), payload={
                "op": "group_change", "gref": gref, "gid": group.id, "vals": vals,
            })

    def _plan_implied(self, group, gid, gref, row, unit, plan, planned):
        Group = self.env["res.groups"].sudo()
        wanted, unresolved, pending = self._resolve_implied(row, planned)
        wanted.discard(gid)
        for msg in unresolved:
            plan.blocked(unit, "implied", msg)
        current = set(group.implied_ids.ids) if group else set()
        for rid in sorted(wanted - current):
            plan.add(unit, "implied", "add", "Tambah implied group '%s'" % Group.browse(rid).display_name,
                     payload={"op": "implied_add", "gref": gref, "gid": gid, "target": rid})
        for target_gref in pending:
            if target_gref["name"] == gref["name"] and target_gref.get("xmlid") == gref.get("xmlid"):
                continue
            plan.add(unit, "implied", "add",
                     "Tambah implied group '%s' (grup baru dari file ini)" % target_gref["name"],
                     payload={"op": "implied_add", "gref": gref, "gid": gid, "target_gref": target_gref})
        for rid in sorted(current - wanted):
            plan.add(unit, "implied", "remove", "Cabut implied group '%s'" % Group.browse(rid).display_name,
                     payload={"op": "implied_remove", "gref": gref, "gid": gid, "target": rid})

    def _plan_restrictions(self, kind, Model, group, gid, gref, wanted, unresolved, unit, plan):
        for msg in unresolved:
            plan.blocked(unit, kind, msg)
        current = set(Model.search([("groups_id", "in", group.id)]).ids) if group else set()
        for rec in Model.browse(sorted(wanted - current)):
            warning = False
            if not rec.groups_id:
                warning = "Saat ini tidak dibatasi grup; menambah grup akan membatasi akses user lain"
            plan.add(unit, kind, "add", "Tambah grup ke %s '%s'" % (kind, rec.display_name), warning=warning,
                     payload={"op": "restrict_add", "model": Model._name, "rid": rec.id, "gref": gref, "gid": gid})
        for rec in Model.browse(sorted(current - wanted)):
            if not (rec.groups_id - group):
                plan.blocked(unit, kind, "Pencabutan dari %s '%s' dilewati: grup ini adalah satu-satunya "
                                         "pembatas, record akan terbuka untuk semua user" % (kind, rec.display_name))
                continue
            plan.add(unit, kind, "remove", "Cabut grup dari %s '%s'" % (kind, rec.display_name),
                     payload={"op": "restrict_remove", "model": Model._name, "rid": rec.id,
                              "gref": gref, "gid": gid})

    def _plan_access(self, group, gid, gref, items, unit, plan):
        IrModel = self.env["ir.model"].sudo()
        Acc = self.env["ir.model.access"].sudo()
        live = Acc.search([("group_id", "=", group.id)]) if group else Acc.browse()
        seen = set()
        for it in items:
            code = it.get("model")
            model = IrModel.search([("model", "=", code)], limit=1) if code else IrModel.browse()
            if not model:
                plan.blocked(unit, "access", "Access: model '%s' tidak ada di database ini" % code)
                continue
            seen.add(model.id)
            want = {p: bool(it.get(p)) for p in PERMS}
            rows = live.filtered(lambda a: a.model_id == model)
            if not rows:
                if any(want.values()):
                    plan.add(unit, "access", "add", "Buat access '%s' (%s)" % (code, perm_text(want)), payload={
                        "op": "access_create", "gref": gref, "gid": gid, "model_id": model.id,
                        "name": it.get("name"), "perms": want,
                    })
                continue
            cur = {p: bool(rows[0][p]) for p in PERMS}
            if cur != want:
                plan.add(unit, "access", "change", "Ubah access '%s'" % code,
                         detail="dev: %s\nlive: %s" % (perm_text(want), perm_text(cur)),
                         payload={"op": "access_change", "gref": gref, "gid": gid, "rid": rows[0].id, "perms": want})
        for rec in live.filtered(lambda a: a.model_id.id not in seen):
            plan.add(unit, "access", "remove", "Cabut access '%s' (%s)" % (
                rec.model_id.model, perm_text({p: bool(rec[p]) for p in PERMS})),
                payload={"op": "access_remove", "rid": rec.id})

    def _plan_rules(self, group, gid, gref, items, unit, plan):
        IrModel = self.env["ir.model"].sudo()
        Rule = self.env["ir.rule"].sudo().with_context(active_test=False)
        live = Rule.search([("groups", "in", group.id)]) if group else Rule.browse()
        matched = set()
        for it in items:
            rname = it.get("name")
            code = it.get("model")
            domain = it.get("domain") or "[]"
            model = IrModel.search([("model", "=", code)], limit=1) if code else IrModel.browse()
            if not model:
                plan.blocked(unit, "rule", "Rule '%s': model '%s' tidak ada di database ini" % (rname, code))
                continue
            warning = False
            if has_literal_id(domain):
                warning = "Domain mengandung ID angka tertulis langsung; periksa kecocokannya di database ini"
            want = {"domain_force": domain, "active": bool(it.get("active", True))}
            for p in PERMS:
                want[p] = bool(it.get(p, True))
            rule = self._ref(it.get("xmlid"), "ir.rule")
            if not rule:
                rule = Rule.search([
                    ("name", "=", rname), ("model_id", "=", model.id), ("domain_force", "=", domain),
                ], limit=1)
            if not rule:
                plan.add(unit, "rule", "add", "Buat rule '%s' (%s)" % (rname, code),
                         detail="domain dev: %s" % domain, warning=warning, payload={
                             "op": "rule_create", "gref": gref, "gid": gid, "model_id": model.id,
                             "name": rname, "vals": want, "xmlid": it.get("xmlid"),
                         })
                continue
            matched.add(rule.id)
            if not rule.groups:
                plan.blocked(unit, "rule", "Rule '%s' bersifat global di database ini, dilewati" % rule.name)
                continue
            if group not in rule.groups:
                plan.add(unit, "rule", "add", "Tambah grup ke rule '%s'" % rule.name, warning=warning,
                         payload={"op": "rule_add_group", "gref": gref, "gid": gid, "rid": rule.id})
            cur = {"domain_force": rule.domain_force or "[]", "active": bool(rule.active)}
            for p in PERMS:
                cur[p] = bool(rule[p])
            diff = [k for k in want if want[k] != cur[k]]
            if diff:
                others = len(rule.groups - group)
                shared = "Rule ini juga dipakai %s grup lain" % others if others else False
                plan.add(unit, "rule", "change", "Ubah rule '%s'" % rule.name,
                         detail="\n".join("%s: dev=%s | live=%s" % (k, want[k], cur[k]) for k in diff),
                         warning=" | ".join(w for w in (warning, shared) if w) or False,
                         payload={"op": "rule_change", "rid": rule.id, "vals": want})
        for rule in live.filtered(lambda r: r.id not in matched):
            if not (rule.groups - group):
                plan.blocked(unit, "rule", "Pencabutan dari rule '%s' dilewati: grup ini adalah satu-satunya "
                                           "grup pada rule, rule akan menjadi global" % rule.name)
                continue
            plan.add(unit, "rule", "remove", "Cabut grup dari rule '%s'" % rule.name,
                     payload={"op": "rule_remove_group", "gref": gref, "gid": gid, "rid": rule.id})

    def _plan_users(self, items, plan):
        Group = self.env["res.groups"].sudo()
        User = self.env["res.users"].sudo().with_context(active_test=False)
        for row in items:
            if not isinstance(row, dict):
                continue
            login = (row.get("login") or "").strip()
            if not login:
                plan.blocked("(tanpa login)", "user", "Baris tanpa login")
                continue
            wanted, unresolved = self._resolve_user_groups(row)
            for msg in unresolved:
                plan.blocked(login, "user", msg)
            user = User.search([("login", "=", login)], limit=1)
            if not user:
                names = ", ".join(sorted(Group.browse(sorted(wanted)).mapped("display_name"))) or "-"
                plan.add(login, "user", "add", "Buat user '%s'" % login, detail="grup: %s" % names, payload={
                    "op": "user_create", "login": login, "name": row.get("name") or login,
                    "groups": sorted(wanted),
                })
                continue
            if not user.active:
                plan.blocked(login, "user", "User nonaktif, dilewati")
                continue
            for gid in sorted(wanted - set(user.groups_id.ids)):
                plan.add(login, "user", "add", "Tambah ke grup '%s'" % Group.browse(gid).display_name,
                         payload={"op": "user_add_group", "uid": user.id, "gid": gid})

    def _resolve_user_groups(self, row):
        Group = self.env["res.groups"].sudo()
        wanted, unresolved = set(), []
        for xid in (row.get("groups_xmlids") or []):
            g = self._ref(xid, "res.groups")
            if g:
                wanted.add(g.id)
            else:
                unresolved.append("Grup '%s' tidak ada di database ini" % xid)
        items = row.get("groups_fallback")
        if items is None:
            items = [{"name": n} for n in (row.get("groups_names_fallback") or [])]
        for item in items:
            gname = item.get("name")
            if not gname:
                continue
            dom = [("name", "=", gname)]
            label = gname
            if "category" in item:
                label = "%s (%s)" % (gname, item["category"] or "-")
                if item["category"]:
                    dom.append(("category_id.name", "=", item["category"]))
                else:
                    dom.append(("category_id", "=", False))
            cand = Group.search(dom, limit=2)
            if len(cand) == 1:
                wanted.add(cand.id)
            elif cand:
                unresolved.append("Grup '%s' tidak unik" % label)
            else:
                unresolved.append("Grup '%s' tidak ditemukan" % label)
        return wanted, unresolved

    def action_apply(self):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.apply and l.action != "blocked").sorted(lambda l: (l.sequence, l.id))
        if not lines:
            raise UserError("Tidak ada baris yang dicentang.")
        parsed = [(line, json.loads(line.payload)) for line in lines]
        creations = [(line, p) for line, p in parsed if p["op"] == "group_create"]
        others = [(line, p) for line, p in parsed if p["op"] != "group_create"]
        applied, skipped, notes = 0, 0, []
        for phase in (creations, others):
            units = {}
            for line, payload in phase:
                units.setdefault(line.unit, []).append(payload)
            for unit, batch in units.items():
                unit_applied, unit_skipped, unit_notes = self._run_unit(unit, batch)
                applied += unit_applied
                skipped += unit_skipped
                notes += unit_notes
        text = ["Diterapkan: %s baris" % applied, "Dilewati/dibatalkan: %s baris" % skipped]
        if notes:
            text += ["", "Catatan:"] + ["- %s" % n for n in notes]
        self.write({"state": "done", "import_log": "\n".join(text)})
        return self._reopen()

    def _run_unit(self, unit, batch):
        applied, skipped, notes = 0, 0, []
        try:
            with self.env.cr.savepoint():
                for payload in batch:
                    ok, note = getattr(self, "_op_" + payload["op"])(payload)
                    if ok:
                        applied += 1
                    else:
                        skipped += 1
                    if note:
                        notes.append("[%s] %s" % (unit, note))
        except Exception as e:
            self.env.invalidate_all()
            return 0, len(batch), ["[%s] DIBATALKAN seluruhnya: %s" % (unit, e)]
        return applied, skipped, notes

    def _group_from_payload(self, p):
        Group = self.env["res.groups"].sudo()
        if p.get("gid"):
            group = Group.browse(p["gid"]).exists()
            if group:
                return group
        group, _problem = self._resolve_group(p["gref"])
        return group or None

    def _register_xmlid(self, xmlid, record):
        if not xmlid or "." not in xmlid:
            return "XML ID tidak didaftarkan (kosong atau tidak valid)" if xmlid else None
        module, name = xmlid.split(".", 1)
        IMD = self.env["ir.model.data"].sudo()
        if IMD.search_count([("module", "=", module), ("name", "=", name)]):
            return None
        if module != "__export__":
            installed = self.env["ir.module.module"].sudo().search_count(
                [("name", "=", module), ("state", "=", "installed")])
            if not installed:
                return "XML ID '%s' tidak didaftarkan karena modul '%s' tidak terpasang" % (xmlid, module)
        IMD.create({
            "module": module, "name": name, "model": record._name,
            "res_id": record.id, "noupdate": True,
        })
        return None

    def _op_group_create(self, p):
        Group = self.env["res.groups"].sudo()
        Category = self.env["ir.module.category"].sudo()
        gref = p["gref"]
        group, problem = self._resolve_group(gref)
        if group:
            return True, None
        if problem in ("ambigu", "xmlid"):
            return False, "Grup '%s' tidak dapat dibuat (%s)" % (gref["name"], problem)
        cat, cproblem = self._find_category(gref.get("cat_xmlid"), gref.get("cat_name"))
        if cproblem in ("ambigu", "xmlid"):
            return False, "Kategori grup '%s' tidak dapat ditentukan (%s)" % (gref["name"], cproblem)
        if cproblem == "belum ada":
            cat = Category.create({"name": gref["cat_name"], "sequence": 10})
        group = Group.create({
            "name": gref["name"],
            "category_id": cat.id or False,
            "share": bool(p.get("share")),
        })
        return True, self._register_xmlid(gref.get("xmlid"), group)

    def _op_group_change(self, p):
        group = self._group_from_payload(p)
        if not group:
            return False, "Grup tidak ditemukan"
        vals = dict(p["vals"])
        if vals.get("category_id") and not self.env["ir.module.category"].sudo().browse(vals["category_id"]).exists():
            return False, "Kategori tidak ditemukan"
        group.write(vals)
        return True, None

    def _op_implied_add(self, p):
        Group = self.env["res.groups"].sudo()
        group = self._group_from_payload(p)
        if p.get("target_gref"):
            target, _problem = self._resolve_group(p["target_gref"])
        else:
            target = Group.browse(p["target"]).exists()
        if not group or not target:
            return False, "Grup atau implied group tidak ditemukan (grup barunya belum dibuat?)"
        if target == group or target in group.implied_ids:
            return True, None
        if group in target.trans_implied_ids:
            return False, "Implied group '%s' akan membuat siklus" % target.display_name
        group.write({"implied_ids": [(4, target.id)]})
        return True, None

    def _op_implied_remove(self, p):
        group = self._group_from_payload(p)
        target = self.env["res.groups"].sudo().browse(p["target"]).exists()
        if not group or not target:
            return False, "Grup atau implied group tidak ditemukan"
        group.write({"implied_ids": [(3, target.id)]})
        return True, None

    def _restrict_record(self, p):
        if p["model"] not in RESTRICT_MODELS:
            return None
        Model = self.env[p["model"]].sudo()
        if p["model"] == "ir.ui.menu":
            Model = Model.with_context(**MENU_CTX)
        else:
            Model = Model.with_context(active_test=False)
        return Model.browse(p["rid"]).exists()

    def _op_restrict_add(self, p):
        group = self._group_from_payload(p)
        rec = self._restrict_record(p)
        if not group or not rec:
            return False, "Grup atau record tidak ditemukan"
        if group not in rec.groups_id:
            rec.write({"groups_id": [(4, group.id)]})
        return True, None

    def _op_restrict_remove(self, p):
        group = self._group_from_payload(p)
        rec = self._restrict_record(p)
        if not group or not rec:
            return False, "Grup atau record tidak ditemukan"
        if group not in rec.groups_id:
            return True, None
        if not (rec.groups_id - group):
            return False, "Pencabutan dari '%s' dilewati: grup terakhir pembatas" % rec.display_name
        rec.write({"groups_id": [(3, group.id)]})
        return True, None

    def _op_access_create(self, p):
        Acc = self.env["ir.model.access"].sudo()
        group = self._group_from_payload(p)
        model = self.env["ir.model"].sudo().browse(p["model_id"]).exists()
        if not group or not model:
            return False, "Grup atau model tidak ditemukan"
        if Acc.search_count([("group_id", "=", group.id), ("model_id", "=", model.id)]):
            return True, None
        Acc.create(dict(p["perms"], name=p.get("name") or "%s / %s" % (group.name, model.model),
                        model_id=model.id, group_id=group.id))
        return True, None

    def _op_access_change(self, p):
        rec = self.env["ir.model.access"].sudo().browse(p["rid"]).exists()
        if not rec:
            return False, "Access tidak ditemukan"
        rec.write(p["perms"])
        return True, None

    def _op_access_remove(self, p):
        rec = self.env["ir.model.access"].sudo().browse(p["rid"]).exists()
        if rec:
            rec.unlink()
        return True, None

    def _op_rule_create(self, p):
        group = self._group_from_payload(p)
        model = self.env["ir.model"].sudo().browse(p["model_id"]).exists()
        if not group or not model:
            return False, "Grup atau model tidak ditemukan"
        vals = dict(p["vals"])
        vals.update({
            "name": p.get("name") or "%s / %s" % (group.name, model.model),
            "model_id": model.id,
            "groups": [(6, 0, [group.id])],
        })
        rule = self.env["ir.rule"].sudo().create(vals)
        return True, self._register_xmlid(p.get("xmlid"), rule)

    def _op_rule_add_group(self, p):
        group = self._group_from_payload(p)
        rule = self.env["ir.rule"].sudo().with_context(active_test=False).browse(p["rid"]).exists()
        if not group or not rule:
            return False, "Grup atau rule tidak ditemukan"
        if not rule.groups:
            return False, "Rule '%s' bersifat global, dilewati" % rule.name
        rule.write({"groups": [(4, group.id)]})
        return True, None

    def _op_rule_change(self, p):
        rule = self.env["ir.rule"].sudo().with_context(active_test=False).browse(p["rid"]).exists()
        if not rule:
            return False, "Rule tidak ditemukan"
        rule.write(p["vals"])
        return True, None

    def _op_rule_remove_group(self, p):
        group = self._group_from_payload(p)
        rule = self.env["ir.rule"].sudo().with_context(active_test=False).browse(p["rid"]).exists()
        if not group or not rule:
            return False, "Grup atau rule tidak ditemukan"
        if group not in rule.groups:
            return True, None
        if not (rule.groups - group):
            return False, "Pencabutan dari rule '%s' dilewati: rule akan menjadi global" % rule.name
        rule.write({"groups": [(3, group.id)]})
        return True, None

    def _op_user_create(self, p):
        User = self.env["res.users"].sudo().with_context(no_reset_password=True, active_test=False)
        if User.search_count([("login", "=", p["login"])]):
            return False, "User '%s' sudah ada" % p["login"]
        group_ids = self.env["res.groups"].sudo().browse(p["groups"]).exists().ids
        if not group_ids:
            internal = self.env.ref("base.group_user", raise_if_not_found=False)
            group_ids = [internal.id] if internal else []
        vals = {"name": p["name"], "login": p["login"], "active": True}
        if "@" in p["login"] and "." in p["login"].split("@")[-1]:
            vals["email"] = p["login"]
        if group_ids:
            vals["groups_id"] = [(6, 0, group_ids)]
        User.create(vals)
        return True, None

    def _op_user_add_group(self, p):
        user = self.env["res.users"].sudo().with_context(active_test=False).browse(p["uid"]).exists()
        group = self.env["res.groups"].sudo().browse(p["gid"]).exists()
        if not user or not group:
            return False, "User atau grup tidak ditemukan"
        if not user.active:
            return False, "User '%s' nonaktif" % user.login
        if group not in user.groups_id:
            user.write({"groups_id": [(4, group.id)]})
        return True, None
