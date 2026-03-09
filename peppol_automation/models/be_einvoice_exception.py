from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .be_einvoice_common import BE_EINVOICE_EXCEPTION_REASON_SELECTION


class BeEinvoiceException(models.Model):
    _name = 'be.einvoice.exception'
    _description = 'Belgian E-Invoicing Exception'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc, id desc'

    name = fields.Char(required=True, tracking=True)
    move_id = fields.Many2one('account.move', string='Vendor Bill', ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    partner_id = fields.Many2one('res.partner', related='move_id.partner_id', store=True, readonly=True)
    currency_id = fields.Many2one('res.currency', compute='_compute_currency_id')
    amount_total = fields.Monetary(compute='_compute_amount_total', currency_field='currency_id')
    attachment_id = fields.Many2one('ir.attachment', string='Incoming Attachment', ondelete='set null')
    document_model = fields.Char(compute='_compute_document_model')
    document_id = fields.Many2oneReference(string='Linked Document', model_field='document_model')
    source = fields.Selection(
        selection=[('peppol', 'Peppol'), ('attachment', 'Attachment'), ('manual', 'Manual')],
        required=True,
        default='manual',
        tracking=True,
    )
    peppol_message_uuid = fields.Char(string='Peppol Message UUID', index=True)
    reason = fields.Selection(selection=BE_EINVOICE_EXCEPTION_REASON_SELECTION, required=True, tracking=True, index=True)
    note = fields.Text(string='Technical Note')
    state = fields.Selection(
        selection=[('open', 'Open'), ('resolved', 'Resolved'), ('ignored', 'Ignored')],
        required=True,
        default='open',
        tracking=True,
        index=True,
    )
    resolved_by = fields.Many2one('res.users', readonly=True)
    resolved_at = fields.Datetime(readonly=True)
    resolution_note = fields.Text()
    be_einvoice_state = fields.Selection(related='move_id.be_einvoice_state', readonly=True)
    documents_installed = fields.Boolean(compute='_compute_documents_installed')

    @api.depends_context('uid')
    def _compute_documents_installed(self):
        installed = 'documents.document' in self.env
        for record in self:
            record.documents_installed = installed

    @api.depends_context('uid')
    def _compute_document_model(self):
        model_name = 'documents.document' if 'documents.document' in self.env else False
        for record in self:
            record.document_model = model_name

    @api.depends('move_id.currency_id', 'move_id.company_currency_id')
    def _compute_currency_id(self):
        for record in self:
            record.currency_id = record.move_id.currency_id or record.move_id.company_currency_id or record.company_id.currency_id

    @api.depends('move_id.amount_total')
    def _compute_amount_total(self):
        for record in self:
            record.amount_total = record.move_id.amount_total if record.move_id else 0.0

    def _get_reason_label(self):
        self.ensure_one()
        return dict(self._fields['reason'].selection).get(self.reason, self.reason)

    @api.model
    def _build_exception_name(self, reason, move=False, attachment=False, uuid=False):
        reason_label = dict(self._fields['reason'].selection).get(reason, reason)
        if move:
            return _('%(reason)s - %(move)s', reason=reason_label, move=move.display_name)
        if attachment:
            return _('%(reason)s - %(attachment)s', reason=reason_label, attachment=attachment.name)
        if uuid:
            return _('%(reason)s - %(uuid)s', reason=reason_label, uuid=uuid)
        return reason_label

    @api.model
    def create_or_update_open_exception(self, reason, company, move=False, attachment=False, uuid=False, source='manual', note=None, document=False):
        domain = [
            ('state', '=', 'open'),
            ('reason', '=', reason),
            ('company_id', '=', company.id),
        ]
        if move:
            domain.append(('move_id', '=', move.id))
        else:
            domain.append(('move_id', '=', False))
        if uuid:
            domain.append(('peppol_message_uuid', '=', uuid))
        elif attachment:
            domain.append(('attachment_id', '=', attachment.id))
        existing = self.search(domain, limit=1)
        vals = {
            'name': self._build_exception_name(reason, move=move, attachment=attachment, uuid=uuid),
            'company_id': company.id,
            'move_id': move.id if move else False,
            'attachment_id': attachment.id if attachment else False,
            'peppol_message_uuid': uuid or False,
            'source': source,
            'note': note or False,
        }
        if document:
            vals['document_id'] = document.id
        if existing:
            existing.write(vals)
            return existing
        return self.create(vals | {'reason': reason})

    def action_open_move(self):
        self.ensure_one()
        if not self.move_id:
            raise UserError(_('No vendor bill is linked to this exception yet.'))
        return {
            'type': 'ir.actions.act_window',
            'name': self.move_id.display_name,
            'res_model': 'account.move',
            'res_id': self.move_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_related_attachment(self):
        self.ensure_one()
        if not self.attachment_id:
            raise UserError(_('No incoming attachment is linked to this exception.'))
        return {
            'type': 'ir.actions.act_window',
            'name': self.attachment_id.display_name,
            'res_model': 'ir.attachment',
            'res_id': self.attachment_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_related_document(self):
        self.ensure_one()
        if not self.document_id:
            raise UserError(_('No Documents record is linked to this exception.'))
        return {
            'type': 'ir.actions.act_window',
            'name': self.document_id.display_name,
            'res_model': self.document_id._name,
            'res_id': self.document_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_assign_vendor(self):
        self.ensure_one()
        if not self.move_id:
            raise UserError(_('A vendor bill is required to assign a vendor.'))
        return self.move_id.action_assign_vendor()

    def action_mark_duplicate_false_positive(self):
        self.ensure_one()
        if not self.move_id:
            raise UserError(_('A vendor bill is required to mark a duplicate as a false positive.'))
        return self.move_id.action_mark_duplicate_false_positive()

    def action_force_ready_for_approval(self):
        self.ensure_one()
        if not self.move_id:
            raise UserError(_('A vendor bill is required to force approval readiness.'))
        return self.move_id.action_force_ready_for_approval()

    def action_recompute_duplicate_hash(self):
        self.ensure_one()
        if not self.move_id:
            raise UserError(_('A vendor bill is required to recompute the duplicate hash.'))
        return self.move_id.action_recompute_duplicate_hash()

    def action_retry_document_link(self):
        self.ensure_one()
        if not self.move_id:
            raise UserError(_('A vendor bill is required to retry document linking.'))
        return self.move_id.action_retry_document_link()

    def action_mark_resolved(self):
        self._ensure_be_user()
        return self._set_resolution_state('resolved')

    def action_ignore(self):
        self._ensure_be_user()
        return self._set_resolution_state('ignored')

    def _set_resolution_state(self, state):
        now = fields.Datetime.now()
        self.write({
            'state': state,
            'resolved_by': self.env.user.id,
            'resolved_at': now,
        })
        for record in self.filtered('move_id'):
            record.move_id._refresh_be_exception_summary()
        return True

    def _ensure_be_user(self):
        if not (
            self.env.user.has_group('peppol_automation.group_be_einvoice_user')
            or self.env.user.has_group('peppol_automation.group_be_einvoice_manager')
        ):
            raise AccessError(_('You are not allowed to resolve Belgian e-invoicing exceptions.'))
