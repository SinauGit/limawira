from odoo import fields, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    x_dp_release_line_id = fields.Many2one(
        'dp.release.line',
        string='Dirilis di Release',
        readonly=True,
        copy=False,
        index=True,
        check_company=False,
    )
    x_dp_release_batch_id = fields.Many2one(
        related='x_dp_release_line_id.batch_id',
        string='DP Release Batch',
        store=True,
    )
