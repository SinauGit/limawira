from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import format_amount

DP_COMPUTED_FIELDS = [
    'x_contract_value',
    'x_invoice_progress',
    'x_unreleased_dp',
    'x_released_dp',
    'x_group_unreleased_dp',
    'x_dp_release_state',
]


class ProjectProject(models.Model):
    _inherit = 'project.project'

    x_dp_threshold = fields.Float(
        string='DP Release Threshold (%)',
        default=lambda self: self.env['dp.release.config']._get_for_company(
            self.env.company
        ).release_threshold or 90.0,
    )
    x_dp_account_id = fields.Many2one(
        'account.account',
        string='Down Payment Account',
        domain="[('company_ids', 'in', company_id), ('deprecated', '=', False)]",
    )
    x_dp_sales_account_id = fields.Many2one(
        'account.account',
        string='Sales Account',
        domain="[('company_ids', 'in', company_id), ('deprecated', '=', False)]",
    )
    x_dp_journal_id = fields.Many2one(
        'account.journal',
        string='DP Release Journal',
        domain="[('company_id', '=', company_id)]",
    )
    x_unreleased_dp = fields.Monetary(
        string='Unreleased DP',
        currency_field='currency_id',
        compute='_compute_x_dp_amounts',
        store=True,
        compute_sudo=True,
    )
    x_released_dp = fields.Monetary(
        string='Released DP',
        currency_field='currency_id',
        compute='_compute_x_dp_amounts',
        store=True,
        compute_sudo=True,
    )
    x_group_unreleased_dp = fields.Monetary(
        string='Group Unreleased DP',
        currency_field='currency_id',
        compute='_compute_x_group_unreleased_dp',
        store=True,
        compute_sudo=True,
    )
    x_dp_release_state = fields.Selection(
        [
            ('not_released', 'Not Released'),
            ('eligible', 'Eligible'),
            ('released', 'Released'),
            ('released_additional', 'Released + Additional'),
        ],
        string='DP Release Status',
        default='not_released',
        compute='_compute_x_dp_release_state',
        store=True,
        compute_sudo=True,
    )
    x_dp_release_line_ids = fields.One2many(
        'dp.release.line',
        'project_id',
        string='DP Release History',
    )
    x_last_dp_release_date = fields.Date(
        string='Last DP Release',
        compute='_compute_x_last_dp_release_date',
        store=True,
        compute_sudo=True,
    )

    def _get_unreleased_dp_lines(self):
        self.ensure_one()
        if not self.x_dp_account_id or not self.account_id:
            return self.env['account.move.line']
        lines = self.env['account.move.line'].sudo().search([
            ('account_id', '=', self.x_dp_account_id.id),
            ('parent_state', '=', 'posted'),
            ('x_dp_release_line_id', '=', False),
        ])
        key = str(self.account_id.id)
        return lines.filtered(lambda l: key in (l.analytic_distribution or {}))

    @api.depends(
        'x_dp_account_id',
        'account_id',
        'x_dp_release_line_ids',
        'x_dp_release_line_ids.released_amount',
    )
    def _compute_x_dp_amounts(self):
        account_ids = self.mapped('x_dp_account_id').ids
        balances = {}
        if account_ids:
            lines = self.env['account.move.line'].sudo().search([
                ('account_id', 'in', account_ids),
                ('parent_state', '=', 'posted'),
                ('x_dp_release_line_id', '=', False),
            ])
            for line in lines:
                for key in (line.analytic_distribution or {}):
                    bucket = (line.account_id.id, key)
                    balances[bucket] = balances.get(bucket, 0.0) - line.balance

        for project in self:
            if project.x_dp_account_id and project.account_id:
                bucket = (
                    project.x_dp_account_id.id,
                    str(project.account_id.id),
                )
                project.x_unreleased_dp = balances.get(bucket, 0.0)
            else:
                project.x_unreleased_dp = 0.0
            project.x_released_dp = sum(
                project.x_dp_release_line_ids.sudo().mapped('released_amount')
            )

    @api.depends('x_unreleased_dp', 'x_child_project_ids.x_unreleased_dp')
    def _compute_x_group_unreleased_dp(self):
        for project in self:
            total = project.x_unreleased_dp
            if project.x_is_master_project:
                total += sum(project.x_child_project_ids.mapped('x_unreleased_dp'))
            project.x_group_unreleased_dp = total

    @api.depends(
        'x_invoice_progress',
        'x_dp_threshold',
        'x_unreleased_dp',
        'x_group_unreleased_dp',
        'x_dp_release_line_ids',
        'x_dp_release_line_ids.batch_id.state',
    )
    def _compute_x_dp_release_state(self):
        for project in self:
            batches = project.x_dp_release_line_ids.sudo().mapped('batch_id').filtered(
                lambda b: b.state == 'done'
            )
            if len(batches) > 1:
                project.x_dp_release_state = 'released_additional'
            elif batches:
                project.x_dp_release_state = 'released'
            else:
                pending = (
                    project.x_group_unreleased_dp
                    if project.x_is_master_project
                    else project.x_unreleased_dp
                )
                if (
                    project.x_global_project_number
                    and project.x_invoice_progress >= project.x_dp_threshold
                    and pending > 0
                ):
                    project.x_dp_release_state = 'eligible'
                else:
                    project.x_dp_release_state = 'not_released'

    @api.depends('x_dp_release_line_ids.batch_id.release_date')
    def _compute_x_last_dp_release_date(self):
        for project in self:
            dates = project.x_dp_release_line_ids.sudo().mapped('batch_id.release_date')
            project.x_last_dp_release_date = max([d for d in dates if d], default=False)

    def _check_dp_configuration(self):
        missing = []
        for project in self:
            gaps = []
            if not project.company_id:
                gaps.append(_('Company'))
            if not project.account_id:
                gaps.append(_('Analytic Account'))
            if not project.x_dp_account_id:
                gaps.append(_('Down Payment Account'))
            if not project.x_dp_sales_account_id:
                gaps.append(_('Sales Account'))
            if not project.x_dp_journal_id:
                gaps.append(_('DP Release Journal'))
            if gaps:
                missing.append('%s (%s): %s' % (
                    project.name,
                    project.company_id.name or _('No Company'),
                    ', '.join(gaps),
                ))
        if missing:
            raise UserError(_(
                'DP release configuration is incomplete:\n\n%s'
            ) % '\n'.join(missing))
        return True

    def _refresh_dp_fields(self):
        if not self:
            return
        for field_name in DP_COMPUTED_FIELDS:
            self.env.add_to_compute(self._fields[field_name], self)
        self.flush_recordset()
        return True

    @api.model
    def _cron_update_dp_release_status(self):
        projects = self.sudo().with_context(active_test=False).search([
            ('x_global_project_number', '!=', False),
        ])
        children = projects.filtered(lambda p: not p.x_is_master_project)
        masters = projects.filtered(lambda p: p.x_is_master_project)
        children._refresh_dp_fields()
        masters._refresh_dp_fields()
        return True

    def _dp_defaults_from_company(self, company, current=None):
        current = current or {}
        values = {}
        if not company:
            return values
        config = self.env['dp.release.config']._get_for_company(company)
        if not config:
            return values
        mapping = {
            'x_dp_account_id': config.dp_account_id.id,
            'x_dp_sales_account_id': config.sales_account_id.id,
            'x_dp_journal_id': config.dp_journal_id.id,
        }
        for field_name, default_id in mapping.items():
            if default_id and not current.get(field_name):
                values[field_name] = default_id
        if not current.get('x_dp_threshold') and config.release_threshold:
            values['x_dp_threshold'] = config.release_threshold
        return values

    def _dp_current_values(self):
        self.ensure_one()
        return {
            'x_dp_account_id': self.x_dp_account_id.id,
            'x_dp_sales_account_id': self.x_dp_sales_account_id.id,
            'x_dp_journal_id': self.x_dp_journal_id.id,
            'x_dp_threshold': self.x_dp_threshold,
        }

    @api.onchange('company_id')
    def _onchange_company_id_dp_defaults(self):
        for project in self:
            values = project._dp_defaults_from_company(
                project.company_id, project._dp_current_values()
            )
            if values:
                project.update(values)

    @api.model_create_multi
    def create(self, vals_list):
        projects = super().create(vals_list)
        for project in projects:
            values = project._dp_defaults_from_company(
                project.company_id, project._dp_current_values()
            )
            if values:
                project.write(values)
        return projects

    def action_apply_company_dp_defaults(self):
        updated = self.env['project.project']
        for project in self:
            values = project._dp_defaults_from_company(
                project.company_id, project._dp_current_values()
            )
            if values:
                project.write(values)
                updated |= project
        return len(updated)

    @api.model
    def action_refresh_dp_dashboard(self):
        if not self.env.user.has_group('lww_dp_release.group_dp_release'):
            raise UserError(_(
                'You are not allowed to refresh DP release data.'
            ))
        self._cron_update_dp_release_status()
        return True

    @api.model
    def get_dp_dashboard_data(self, company_id=False, search='', status=False,
                              offset=0, limit=10):
        base_domain = [
            ('x_is_master_project', '=', True),
            ('x_global_project_number', '!=', False),
        ]
        if company_id:
            base_domain.append(('company_id', '=', company_id))
        if search:
            base_domain += [
                '|', '|',
                ('name', 'ilike', search),
                ('x_global_project_number', 'ilike', search),
                ('partner_id', 'ilike', search),
            ]

        currency = self.env.company.currency_id
        scope = self.search(base_domain)
        kpi = {
            'total': len(scope),
            'eligible': len(scope.filtered(
                lambda p: p.x_dp_release_state == 'eligible'
            )),
            'released': len(scope.filtered(
                lambda p: p.x_dp_release_state in ('released', 'released_additional')
            )),
            'unreleased': format_amount(
                self.env, sum(scope.mapped('x_group_unreleased_dp')), currency
            ),
        }

        domain = list(base_domain)
        if status == 'eligible':
            domain.append(('x_dp_release_state', '=', 'eligible'))
        elif status == 'released':
            domain.append((
                'x_dp_release_state', 'in', ('released', 'released_additional')
            ))

        records = self.search(
            domain, offset=offset, limit=limit, order='x_global_project_number'
        )
        labels = dict(self._fields['x_dp_release_state'].selection)

        projects = []
        for project in records:
            projects.append({
                'id': project.id,
                'name': project.name,
                'global_number': project.x_global_project_number or '',
                'customer': project.partner_id.display_name or '',
                'company': project.company_id.name or '',
                'contract_value': format_amount(
                    self.env, project.x_contract_value, currency
                ),
                'progress': round(project.x_invoice_progress, 2),
                'threshold': project.x_dp_threshold,
                'unreleased': format_amount(
                    self.env, project.x_group_unreleased_dp, currency
                ),
                'state': project.x_dp_release_state,
                'state_label': labels.get(project.x_dp_release_state, ''),
                'last_release': (
                    fields.Date.to_string(project.x_last_dp_release_date) or '-'
                ),
            })

        return {
            'kpi': kpi,
            'projects': projects,
            'count': self.search_count(domain),
            'companies': [
                {'id': c.id, 'name': c.name} for c in self.env.user.company_ids
            ],
        }

    def action_open_dp_release_wizard(self):
        masters = self.filtered(lambda p: p.x_is_master_project)
        if not masters:
            raise UserError(_(
                'DP release must be executed from a master project.'
            ))
        return {
            'type': 'ir.actions.act_window',
            'name': _('DP Release'),
            'res_model': 'dp.release.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_master_project_ids': masters.ids,
            },
        }
