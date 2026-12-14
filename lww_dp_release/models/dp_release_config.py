from odoo import api, fields, models


class DpReleaseConfig(models.Model):
    _name = 'dp.release.config'
    _description = 'DP Release Company Defaults'
    _rec_name = 'company_id'

    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        index=True,
    )
    dp_account_id = fields.Many2one(
        'account.account',
        string='Default Down Payment Account',
        domain="[('company_ids', 'in', company_id), ('deprecated', '=', False)]",
    )
    sales_account_id = fields.Many2one(
        'account.account',
        string='Default Sales Account',
        domain="[('company_ids', 'in', company_id), ('deprecated', '=', False)]",
    )
    dp_journal_id = fields.Many2one(
        'account.journal',
        string='Default DP Release Journal',
        domain="[('company_id', '=', company_id)]",
    )
    release_threshold = fields.Float(
        string='Default DP Release Threshold (%)',
        default=90.0,
    )

    _sql_constraints = [
        ('company_uniq', 'unique(company_id)',
         'There is already a DP Release default configuration for this company.'),
    ]

    @api.model
    def _get_for_company(self, company):
        if not company:
            return self.browse()
        return self.sudo().search([('company_id', '=', company.id)], limit=1)
