from odoo import fields, models
from odoo.exceptions import UserError


class UserGroupTransferLine(models.TransientModel):
    _name = "user.group.transfer.line"
    _description = "User Group Transfer Preview Line"
    _order = "sequence, id"

    wizard_id = fields.Many2one("user.group.transfer.wizard", required=True, ondelete="cascade")
    sequence = fields.Integer()
    unit = fields.Char(string="Grup / User")
    kind = fields.Selection([
        ("group", "Grup"),
        ("implied", "Implied Group"),
        ("menu", "Menu"),
        ("view", "View"),
        ("access", "Access"),
        ("rule", "Rule"),
        ("user", "User"),
    ])
    action = fields.Selection([
        ("add", "Tambah"),
        ("change", "Ubah"),
        ("remove", "Cabut"),
        ("blocked", "Tidak dapat diterapkan"),
    ])
    description = fields.Char(string="Keterangan")
    detail = fields.Text(string="Detail")
    warning = fields.Char(string="Peringatan")
    apply = fields.Boolean(string="Terapkan")
    payload = fields.Text()

    def action_check(self):
        self.filtered(lambda l: l.action != "blocked").write({"apply": True})
        return True

    def action_uncheck(self):
        self.write({"apply": False})
        return True

    def action_apply(self):
        wizard = self.wizard_id
        if len(wizard) != 1:
            raise UserError("Pilih baris dari satu pratinjau saja.")
        return wizard.action_apply()
