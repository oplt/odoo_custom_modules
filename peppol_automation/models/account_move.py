import hashlib
import logging

from lxml import etree

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.addons.account.tools import is_valid_structured_reference_for_country

from .be_einvoice_common import (
    BE_EINVOICE_EXCEPTION_PRIORITY,
    BE_EINVOICE_EXCEPTION_REASON_SELECTION,
    BE_EINVOICE_STATE_SELECTION,
    decimal_to_string,
    normalize_company_number,
    normalize_iban,
    normalize_text,
    normalize_vat,
)

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    _inherit = 'account.move'

    be_einvoice_state = fields.Selection(
        selection=BE_EINVOICE_STATE_SELECTION,
        string='BE E-Invoicing State',
        copy=False,
        tracking=True,
        index=True,
    )
    be_einvoice_exception_reason = fields.Selection(
        selection=BE_EINVOICE_EXCEPTION_REASON_SELECTION,
        string='Current BE Exception',
        compute='_compute_be_einvoice_exception_reason',
        store=True,
        index=True,
        compute_sudo=True,
    )
    be_einvoice_duplicate_hash = fields.Char(string='BE Duplicate Hash', copy=False, index=True)
    be_einvoice_vendor_match_score = fields.Integer(string='Vendor Match Score', copy=False)
    be_einvoice_vendor_match_reason = fields.Char(string='Vendor Match Reason', copy=False)
    be_einvoice_received_attachment_id = fields.Many2one('ir.attachment', string='Received Attachment', copy=False)
    be_einvoice_document_model = fields.Char(compute='_compute_be_einvoice_document_model')
    be_einvoice_document_id = fields.Many2oneReference(
        string='Linked Document',
        model_field='be_einvoice_document_model',
        copy=False,
    )
    be_einvoice_requires_approval = fields.Boolean(
        string='Requires Approval',
        compute='_compute_be_approval_requirement_fields',
        store=True,
    )
    be_einvoice_approval_level_required = fields.Integer(
        string='Approval Level Required',
        compute='_compute_be_approval_requirement_fields',
        store=True,
    )
    be_einvoice_approved_level_1_by = fields.Many2one('res.users', string='Approved Level 1 By', copy=False)
    be_einvoice_approved_level_1_at = fields.Datetime(string='Approved Level 1 At', copy=False)
    be_einvoice_approved_level_2_by = fields.Many2one('res.users', string='Approved Level 2 By', copy=False)
    be_einvoice_approved_level_2_at = fields.Datetime(string='Approved Level 2 At', copy=False)
    be_einvoice_rejected_by = fields.Many2one('res.users', string='Rejected By', copy=False)
    be_einvoice_rejected_at = fields.Datetime(string='Rejected At', copy=False)
    be_einvoice_override_by = fields.Many2one('res.users', string='Override By', copy=False)
    be_einvoice_override_at = fields.Datetime(string='Override At', copy=False)
    be_einvoice_structured_reference = fields.Char(string='Structured Reference', copy=False)
    be_einvoice_company_number = fields.Char(string='Belgian Company Number', copy=False)
    be_einvoice_supplier_iban = fields.Char(string='Supplier IBAN', copy=False)
    be_einvoice_peppol_identifier = fields.Char(string='Peppol Identifier', copy=False)
    be_einvoice_operation_note = fields.Text(string='Operations Note', copy=False)
    be_einvoice_duplicate_candidate_id = fields.Many2one(
        'account.move',
        string='Duplicate Candidate',
        copy=False,
        check_company=True,
    )
    be_einvoice_duplicate_false_positive = fields.Boolean(string='Duplicate False Positive', copy=False)
    be_einvoice_exception_ids = fields.One2many('be.einvoice.exception', 'move_id', string='BE Exceptions')
    be_einvoice_exception_count = fields.Integer(compute='_compute_be_einvoice_exception_count', compute_sudo=True)
    be_einvoice_documents_installed = fields.Boolean(compute='_compute_be_einvoice_documents_installed')
    be_einvoice_is_applicable = fields.Boolean(compute='_compute_be_einvoice_is_applicable')

    @api.depends_context('uid')
    def _compute_be_einvoice_documents_installed(self):
        installed = 'documents.document' in self.env
        for move in self:
            move.be_einvoice_documents_installed = installed

    @api.depends('move_type', 'company_id.country_id')
    def _compute_be_einvoice_is_applicable(self):
        purchase_types = set(self.get_purchase_types(include_receipts=True))
        for move in self:
            move.be_einvoice_is_applicable = move.move_type in purchase_types and move.company_id.country_id.code == 'BE'

    @api.depends_context('uid')
    def _compute_be_einvoice_document_model(self):
        model_name = 'documents.document' if 'documents.document' in self.env else False
        for move in self:
            move.be_einvoice_document_model = model_name

    @api.depends(
        'move_type',
        'amount_total',
        'currency_id',
        'company_currency_id',
        'company_id',
        'company_id.be_einvoice_threshold_1',
        'company_id.be_einvoice_threshold_2',
        'invoice_date',
        'date',
    )
    def _compute_be_approval_requirement_fields(self):
        for move in self:
            requirement = move._get_be_approval_requirement()
            move.be_einvoice_requires_approval = requirement['requires_approval']
            move.be_einvoice_approval_level_required = requirement['level_required']

    @api.depends('be_einvoice_exception_ids.state', 'be_einvoice_exception_ids.reason')
    def _compute_be_einvoice_exception_reason(self):
        for move in self:
            open_exceptions = move.sudo().be_einvoice_exception_ids.filtered(lambda exc: exc.state == 'open')
            if open_exceptions:
                ordered = sorted(open_exceptions, key=lambda e: BE_EINVOICE_EXCEPTION_PRIORITY.get(e.reason, 999))
                move.be_einvoice_exception_reason = ordered[0].reason
            else:
                move.be_einvoice_exception_reason = False

    @api.depends('be_einvoice_exception_ids')
    def _compute_be_einvoice_exception_count(self):
        for move in self:
            move.be_einvoice_exception_count = len(move.sudo().be_einvoice_exception_ids.filtered(lambda exc: exc.state == 'open'))

    @api.model_create_multi
    def create(self, vals_list):
        purchase_types = set(self.get_purchase_types(include_receipts=True))
        for vals in vals_list:
            move_type = vals.get('move_type') or self._context.get('default_move_type')
            company = self.env['res.company'].browse(vals.get('company_id')) if vals.get('company_id') else self.env.company
            if move_type in purchase_types and company.country_id.code == 'BE':
                vals.setdefault('be_einvoice_state', 'draft_intake')
                if is_valid_structured_reference_for_country(vals.get('payment_reference') or '', 'BE'):
                    vals.setdefault('be_einvoice_structured_reference', vals.get('payment_reference'))
        return super().create(vals_list)

    def write(self, vals):
        res = super().write(vals)
        if self.env.context.get('skip_be_einvoice_sync'):
            return res
        if {'move_type', 'company_id', 'payment_reference'} & set(vals):
            for move in self.filtered(lambda m: m._is_be_einvoice_applicable() and m.state == 'draft' and not m.be_einvoice_state):
                move.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_state': 'draft_intake'})
            if 'payment_reference' in vals:
                for move in self.filtered(lambda m: m._is_be_einvoice_applicable() and is_valid_structured_reference_for_country(m.payment_reference or '', 'BE')):
                    move.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_structured_reference': move.payment_reference})
        return res

    def button_draft(self):
        res = super().button_draft()
        for move in self.filtered(lambda m: m._is_be_einvoice_applicable()):
            move.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_state': move._get_be_target_state_after_intake()})
        return res

    def action_post(self):
        applicable_moves = self.filtered(lambda move: move._is_be_einvoice_applicable())
        if applicable_moves:
            applicable_moves._run_be_einvoice_intake(source='manual', preserve_rejected=True)
            applicable_moves._check_be_can_post()
        result = super().action_post()
        posted_moves = (result if isinstance(result, models.Model) else self).filtered(lambda move: move._is_be_einvoice_applicable() and move.state == 'posted')
        if posted_moves:
            posted_moves.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_state': 'posted'})
            posted_moves._close_be_exception_records(reasons=['approval_blocked'], note=_('Vendor bill posted.'))
        return result

    def action_submit_for_approval(self):
        self._ensure_be_user()
        self._run_be_einvoice_intake(source='manual')
        blocking = self._get_be_blocking_exceptions()
        if blocking:
            raise UserError(_(
                'This vendor bill still has blocking Belgian e-invoicing exceptions: %s',
                ', '.join(exception._get_reason_label() for exception in blocking),
            ))
        return True

    def action_be_approve_level_1(self):
        self._ensure_be_level_1_approver()
        now = fields.Datetime.now()
        for move in self:
            if not move._is_be_einvoice_applicable():
                continue
            if move.be_einvoice_approval_level_required < 1:
                raise UserError(_('This bill does not require level 1 approval.'))
            if move.be_einvoice_state not in ('waiting_approval', 'partially_approved'):
                raise UserError(_('Only bills waiting for approval can be approved at level 1.'))
            if move.be_einvoice_approved_level_1_by:
                continue
            move.write({
                'be_einvoice_approved_level_1_by': self.env.user.id,
                'be_einvoice_approved_level_1_at': now,
                'be_einvoice_rejected_by': False,
                'be_einvoice_rejected_at': False,
                'be_einvoice_state': 'approved' if move.be_einvoice_approval_level_required == 1 else 'partially_approved',
            })
            move._close_be_exception_records(reasons=['approval_blocked'], note=_('Level 1 approval recorded.'))
            move.message_post(body=move._build_be_audit_message(_('Level 1 approval recorded.')))
        return True

    def action_be_approve_level_2(self):
        self._ensure_be_level_2_approver()
        now = fields.Datetime.now()
        for move in self:
            if not move._is_be_einvoice_applicable():
                continue
            if move.be_einvoice_approval_level_required < 2:
                raise UserError(_('This bill does not require level 2 approval.'))
            if move.be_einvoice_state != 'partially_approved':
                raise UserError(_('Only partially approved bills can be approved at level 2.'))
            if not move.be_einvoice_approved_level_1_by:
                raise UserError(_('A level 1 approval is required before level 2 approval.'))
            if move.be_einvoice_approved_level_1_by == self.env.user:
                raise UserError(_('Level 2 approval must be performed by a different user than level 1 approval.'))
            move.write({
                'be_einvoice_approved_level_2_by': self.env.user.id,
                'be_einvoice_approved_level_2_at': now,
                'be_einvoice_rejected_by': False,
                'be_einvoice_rejected_at': False,
                'be_einvoice_state': 'approved',
            })
            move._close_be_exception_records(reasons=['approval_blocked'], note=_('Level 2 approval recorded.'))
            move.message_post(body=move._build_be_audit_message(_('Level 2 approval recorded.')))
        return True

    def action_be_reject(self):
        self._ensure_be_level_1_approver()
        now = fields.Datetime.now()
        for move in self:
            if not move._is_be_einvoice_applicable():
                continue
            move._reset_be_approval_fields()
            move.write({
                'be_einvoice_rejected_by': self.env.user.id,
                'be_einvoice_rejected_at': now,
                'be_einvoice_state': 'rejected',
            })
            move._close_be_exception_records(reasons=['approval_blocked'], note=_('Vendor bill rejected.'))
            move.message_post(body=move._build_be_audit_message(_('Vendor bill rejected.')))
        return True

    def action_be_override_and_post(self):
        self._ensure_be_manager()
        now = fields.Datetime.now()
        for move in self:
            if not move._is_be_einvoice_applicable():
                continue
            move.write({
                'be_einvoice_override_by': self.env.user.id,
                'be_einvoice_override_at': now,
            })
            move.message_post(body=move._build_be_audit_message(_('Manager override used to post the bill.')))
        return self.with_context(be_einvoice_manager_override=True).action_post()

    def action_assign_vendor(self):
        self._ensure_be_user()
        for move in self:
            if not move._is_be_einvoice_applicable():
                continue
            if not move.partner_id:
                payload = move._get_be_payload()
                match = move._find_be_partner_match(payload)
                if not match.get('partner'):
                    raise UserError(_('No unique vendor match is available. Set the vendor manually on the bill before retrying.'))
                move._assign_be_partner(match['partner'], payload)
            move._run_be_einvoice_intake(source='manual')
        return True

    def action_mark_duplicate_false_positive(self):
        self._ensure_be_user()
        for move in self:
            move.write({'be_einvoice_duplicate_false_positive': True})
            move._close_be_exception_records(reasons=['duplicate_candidate'], note=_('Duplicate candidate marked as false positive.'))
            move.message_post(body=move._build_be_audit_message(_('Duplicate candidate marked as false positive.')))
            move._run_be_einvoice_intake(source='manual')
        return True

    def action_force_ready_for_approval(self):
        self._ensure_be_manager()
        for move in self:
            if not move._is_be_einvoice_applicable():
                continue
            blocking_reasons = [exc.reason for exc in move._get_be_blocking_exceptions()]
            move._close_be_exception_records(reasons=blocking_reasons, note=_('Manager forced the bill back into the approval workflow.'))
            target_state = 'approved' if move.be_einvoice_approval_level_required == 0 else 'waiting_approval'
            move.write({'be_einvoice_state': target_state})
            move.message_post(body=move._build_be_audit_message(_('Manager forced the bill back into the approval workflow.')))
        return True

    def action_recompute_duplicate_hash(self):
        self._ensure_be_user()
        for move in self:
            payload = move._get_be_payload()
            move.write({'be_einvoice_duplicate_false_positive': False})
            duplicate_hash = move._compute_be_duplicate_hash(payload)
            move.write({'be_einvoice_duplicate_hash': duplicate_hash or False})
            duplicate_candidate = move._find_be_duplicate_candidate()
            move.write({'be_einvoice_duplicate_candidate_id': duplicate_candidate.id if duplicate_candidate else False})
            if duplicate_candidate and move.company_id.be_einvoice_strict_duplicate_check:
                move._mark_be_exception(
                    'duplicate_candidate',
                    note=_('Duplicate candidate found on bill %(bill)s.', bill=duplicate_candidate.display_name),
                )
            else:
                move._close_be_exception_records(reasons=['duplicate_candidate'], note=_('Duplicate hash recomputed.'))
        return True

    def action_retry_document_link(self):
        self._ensure_be_user()
        for move in self:
            document = move._create_or_link_be_document()
            if document:
                move._close_be_exception_records(reasons=['workspace_missing', 'document_link_failure'], note=_('Document link retried successfully.'))
        return True

    def action_open_related_attachment(self):
        self.ensure_one()
        attachment = self.be_einvoice_received_attachment_id or self._get_be_received_attachment()
        if not attachment:
            raise UserError(_('No original attachment is linked to this bill.'))
        return {
            'type': 'ir.actions.act_window',
            'name': attachment.display_name,
            'res_model': 'ir.attachment',
            'res_id': attachment.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_related_document(self):
        self.ensure_one()
        if not self.be_einvoice_document_id:
            raise UserError(_('No Documents record is linked to this bill.'))
        return {
            'type': 'ir.actions.act_window',
            'name': self.be_einvoice_document_id.display_name,
            'res_model': self.be_einvoice_document_id._name,
            'res_id': self.be_einvoice_document_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_be_recompute_match(self):
        self._ensure_be_user()
        self._run_be_einvoice_intake(source='manual')
        return True

    def action_be_resolve_exception(self):
        self._ensure_be_user()
        self._run_be_einvoice_intake(source='manual')
        return True

    def action_open_be_exceptions(self):
        self.ensure_one()
        self._ensure_be_user()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Belgian E-Invoicing Exceptions'),
            'res_model': 'be.einvoice.exception',
            'view_mode': 'list,form,kanban,activity',
            'domain': [('move_id', '=', self.id)],
            'context': {'default_move_id': self.id, 'default_company_id': self.company_id.id},
        }

    def _is_be_einvoice_applicable(self):
        self.ensure_one()
        return bool(self.be_einvoice_is_applicable)

    def _get_be_amount_in_company_currency(self):
        self.ensure_one()
        amount = abs(self.amount_total)
        if self.currency_id and self.currency_id != self.company_currency_id:
            conversion_date = self.invoice_date or self.date or fields.Date.context_today(self)
            amount = self.currency_id._convert(amount, self.company_currency_id, self.company_id, conversion_date)
        return amount

    def _get_be_approval_requirement(self):
        self.ensure_one()
        if not self._is_be_einvoice_applicable():
            return {'requires_approval': False, 'level_required': 0, 'amount_company_currency': 0.0}
        amount_company_currency = self._get_be_amount_in_company_currency()
        threshold_1 = self.company_id.be_einvoice_threshold_1
        threshold_2 = self.company_id.be_einvoice_threshold_2
        if amount_company_currency < threshold_1:
            level_required = 0
        elif amount_company_currency < threshold_2:
            level_required = 1
        else:
            level_required = 2
        return {
            'requires_approval': level_required > 0,
            'level_required': level_required,
            'amount_company_currency': amount_company_currency,
        }

    def _get_be_target_state_after_intake(self):
        self.ensure_one()
        if self._get_be_blocking_exceptions():
            return 'draft_intake'
        if self.be_einvoice_approval_level_required == 0 or self._has_be_approvals_satisfied():
            return 'approved'
        if self.be_einvoice_approval_level_required == 2 and self.be_einvoice_approved_level_1_by:
            return 'partially_approved'
        return 'waiting_approval'

    def _get_be_payload(self, attachment=False):
        self.ensure_one()
        payload = self._build_be_payload_from_move()
        attachment = self._get_be_received_attachment(attachment)
        if attachment:
            payload['attachment'] = attachment
            payload['attachment_name'] = attachment.name
            payload['attachment_id'] = attachment.id
            if attachment.raw:
                raw = attachment.raw.lstrip()
                is_xml = attachment.mimetype in ('application/xml', 'text/xml') or raw.startswith(b'<')
                if is_xml:
                    payload.update(self._parse_be_attachment_payload(attachment))
        return payload

    def _build_be_payload_from_move(self):
        self.ensure_one()
        return {
            'vendor_name': self.partner_id.commercial_partner_id.name or False,
            'vat': normalize_vat(self.partner_id.commercial_partner_id.vat),
            'company_number': normalize_company_number(self.partner_id.commercial_partner_id.be_company_number or self.partner_id.commercial_partner_id.company_registry),
            'peppol_identifier': (self.partner_id.commercial_partner_id.be_peppol_identifier or '').lower() or False,
            'bank_iban': normalize_iban(self.partner_bank_id.sanitized_acc_number or self.partner_bank_id.acc_number),
            'invoice_date': fields.Date.to_string(self.invoice_date or self.date) if (self.invoice_date or self.date) else False,
            'invoice_reference': self.ref or self.name or False,
            'structured_reference': self.be_einvoice_structured_reference or (self.payment_reference if is_valid_structured_reference_for_country(self.payment_reference or '', 'BE') else False),
            'amount_total': self.amount_total,
            'currency': self.currency_id.name or self.company_currency_id.name,
            'tax_total': self.amount_tax,
        }

    def _parse_be_attachment_payload(self, attachment):
        self.ensure_one()
        try:
            xml_root = etree.fromstring(attachment.raw)
        except Exception as err:  # noqa: BLE001
            raise UserError(_('Failed to parse the incoming XML attachment: %s', err)) from err

        invoice_id = self._xml_findtext(xml_root, './{*}ID')
        payment_id = self._xml_findtext(
            xml_root,
            './/{*}PaymentMeans//{*}PaymentID',
            './/{*}PaymentMeans//{*}InstructionID',
            './/{*}PaymentTerms//{*}Note',
        )
        endpoint_node = xml_root.find('.//{*}AccountingSupplierParty//{*}EndpointID')
        endpoint_value = (endpoint_node.text or '').strip() if endpoint_node is not None and endpoint_node.text else ''
        endpoint_scheme = (endpoint_node.get('schemeID') or '').strip() if endpoint_node is not None else ''
        peppol_identifier = f'{endpoint_scheme}:{endpoint_value}'.lower() if endpoint_scheme and endpoint_value else False
        payable_node = xml_root.find('.//{*}LegalMonetaryTotal//{*}PayableAmount')
        tax_node = xml_root.find('.//{*}TaxTotal//{*}TaxAmount')
        amount_total = self._to_float(payable_node.text if payable_node is not None else False)
        tax_total = self._to_float(tax_node.text if tax_node is not None else False)
        currency = (
            (payable_node.get('currencyID') if payable_node is not None else False)
            or (tax_node.get('currencyID') if tax_node is not None else False)
            or self.currency_id.name
        )
        vat = normalize_vat(self._xml_findtext(
            xml_root,
            './/{*}AccountingSupplierParty//{*}PartyTaxScheme//{*}CompanyID',
        ))
        company_number = normalize_company_number(self._xml_findtext(
            xml_root,
            './/{*}AccountingSupplierParty//{*}PartyLegalEntity//{*}CompanyID',
            './/{*}AccountingSupplierParty//{*}PartyIdentification//{*}ID',
        ))
        if not company_number and vat:
            company_number = normalize_company_number(vat)
        if not vat and endpoint_scheme == '0208':
            vat = normalize_vat(endpoint_value)
        return {
            'vendor_name': self._xml_findtext(
                xml_root,
                './/{*}AccountingSupplierParty//{*}PartyName//{*}Name',
                './/{*}AccountingSupplierParty//{*}PartyLegalEntity//{*}RegistrationName',
            ) or False,
            'vat': vat or False,
            'company_number': company_number or False,
            'peppol_identifier': peppol_identifier,
            'bank_iban': normalize_iban(self._xml_findtext(
                xml_root,
                './/{*}PaymentMeans//{*}PayeeFinancialAccount//{*}ID',
                './/{*}AccountingSupplierParty//{*}FinancialAccount//{*}ID',
            )),
            'invoice_date': self._xml_findtext(xml_root, './{*}IssueDate') or False,
            'invoice_reference': invoice_id or False,
            'structured_reference': payment_id if is_valid_structured_reference_for_country(payment_id or '', 'BE') else False,
            'amount_total': amount_total,
            'currency': currency,
            'tax_total': tax_total,
        }

    def _xml_findtext(self, xml_root, *paths):
        for path in paths:
            value = xml_root.findtext(path)
            if value:
                value = value.strip()
                if value:
                    return value
        return False

    def _to_float(self, value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    def _find_be_partner_match(self, payload):
        self.ensure_one()
        current_partner = self.partner_id.commercial_partner_id
        if current_partner:
            match_reason, match_score = self._get_be_partner_payload_match(current_partner, payload)
            if match_reason:
                return {'partner': current_partner, 'score': match_score, 'reason': match_reason, 'ambiguous': False}

        partner_model = self.env['res.partner'].with_context(active_test=False)
        vendor_mode = self.company_id.be_einvoice_vendor_auto_match_mode
        if vendor_mode == 'disabled':
            if current_partner:
                return {'partner': current_partner, 'score': 40, 'reason': 'existing_partner', 'ambiguous': False}
            return {'partner': False, 'score': 0, 'reason': 'disabled', 'ambiguous': False}
        search_steps = [
            ('vat', payload.get('vat'), 100),
            ('company_number', payload.get('company_number'), 95),
            ('peppol_identifier', (payload.get('peppol_identifier') or '').lower(), 98),
            ('bank_iban', payload.get('bank_iban'), 90),
        ]
        if vendor_mode == 'strict':
            search_steps.append(('name', payload.get('vendor_name'), 60))

        for step, value, score in search_steps:
            if not value:
                continue
            if step == 'vat':
                candidates = partner_model.search([('vat', '=ilike', value)])
            elif step == 'company_number':
                candidates = partner_model.search([('be_company_number', '=', value)])
            elif step == 'peppol_identifier':
                candidates = partner_model.search([('be_peppol_identifier', '=ilike', value)])
            elif step == 'bank_iban':
                bank_matches = self.env['res.partner.bank'].with_context(active_test=False).search([
                    '|',
                    ('sanitized_acc_number', '=', value),
                    ('acc_number', '=ilike', value),
                ])
                candidates = bank_matches.mapped('partner_id')
            else:
                candidates = partner_model.search([('name', 'ilike', value)]).filtered(
                    lambda partner: normalize_text(partner.name) == normalize_text(value)
                )
            commercial_candidates = candidates.commercial_partner_id
            if not commercial_candidates:
                continue
            if len(commercial_candidates) == 1:
                return {
                    'partner': commercial_candidates[0],
                    'score': score,
                    'reason': step,
                    'ambiguous': False,
                }
            return {
                'partner': False,
                'score': score,
                'reason': step,
                'ambiguous': True,
                'candidates': commercial_candidates,
            }

        if current_partner:
            return {'partner': current_partner, 'score': 40, 'reason': 'existing_partner', 'ambiguous': False}
        return {'partner': False, 'score': 0, 'reason': 'no_match', 'ambiguous': False}

    def _get_be_partner_payload_match(self, partner, payload):
        partner_vat = normalize_vat(partner.vat)
        partner_company_number = normalize_company_number(partner.be_company_number or partner.company_registry)
        partner_peppol_identifier = (partner.be_peppol_identifier or '').lower()
        partner_banks = partner.bank_ids.mapped('sanitized_acc_number') + partner.bank_ids.mapped('acc_number')
        normalized_banks = {normalize_iban(bank) for bank in partner_banks if bank}
        if payload.get('vat') and partner_vat == payload['vat']:
            return 'vat', 100
        if payload.get('company_number') and partner_company_number == payload['company_number']:
            return 'company_number', 95
        if payload.get('peppol_identifier') and partner_peppol_identifier == payload['peppol_identifier']:
            return 'peppol_identifier', 98
        if payload.get('bank_iban') and payload['bank_iban'] in normalized_banks:
            return 'bank_iban', 90
        if payload.get('vendor_name') and normalize_text(partner.name) == normalize_text(payload['vendor_name']):
            return 'name', 60
        return False, 0

    def _compute_be_duplicate_hash(self, payload=None):
        self.ensure_one()
        payload = payload or self._get_be_payload()
        vendor_identity = payload.get('vat') or payload.get('company_number') or payload.get('peppol_identifier') or payload.get('bank_iban')
        if not vendor_identity and self.partner_id:
            partner = self.partner_id.commercial_partner_id
            vendor_identity = (
                normalize_vat(partner.vat)
                or normalize_company_number(partner.be_company_number or partner.company_registry)
                or (partner.be_peppol_identifier or '').lower()
                or normalize_text(partner.name)
            )
        if not vendor_identity:
            vendor_identity = normalize_text(payload.get('vendor_name'))
        invoice_date = payload.get('invoice_date') or fields.Date.to_string(self.invoice_date or self.date)
        if not vendor_identity or not invoice_date:
            return False
        reference = normalize_text(payload.get('invoice_reference') or self.ref or self.name)
        structured_reference = payload.get('structured_reference') or self.be_einvoice_structured_reference or ''
        amount_total = payload.get('amount_total') if payload.get('amount_total') else self.amount_total
        currency = payload.get('currency') or self.currency_id.name or self.company_currency_id.name
        hash_source = '||'.join([
            vendor_identity,
            invoice_date,
            decimal_to_string(amount_total),
            (currency or '').upper(),
            reference,
            normalize_text(structured_reference),
        ])
        return hashlib.sha256(hash_source.encode('utf-8')).hexdigest()

    def _find_be_duplicate_candidate(self):
        self.ensure_one()
        if not self.be_einvoice_duplicate_hash:
            return self.env['account.move']
        return self.search([
            ('id', '!=', self.id),
            ('company_id', '=', self.company_id.id),
            ('move_type', 'in', self.get_purchase_types(include_receipts=True)),
            ('state', '!=', 'cancel'),
            ('be_einvoice_duplicate_hash', '=', self.be_einvoice_duplicate_hash),
        ], order='id asc', limit=1)

    def _run_be_einvoice_intake(self, source='manual', attachment=False, preserve_rejected=False):
        managed_blocking = {
            'unknown_vendor',
            'ambiguous_vendor',
            'duplicate_candidate',
            'missing_vat_company_number',
            'journal_missing',
            'missing_taxes_fiscal_position',
            'attachment_parse_failure',
        }
        managed_warning = {'workspace_missing', 'document_link_failure'}
        for move in self:
            if not move._is_be_einvoice_applicable() or move.state == 'posted':
                continue
            payload = {}
            current_attachment = move._get_be_received_attachment(attachment)
            if current_attachment:
                try:
                    payload = move._get_be_payload(current_attachment)
                except UserError as err:
                    move._set_be_received_attachment(current_attachment)
                    move._mark_be_exception('attachment_parse_failure', note=str(err), attachment=current_attachment, source=source)
                    if move.be_einvoice_state != 'rejected' or not preserve_rejected:
                        move.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_state': 'draft_intake'})
                    continue
            else:
                payload = move._build_be_payload_from_move()

            move._apply_be_payload_to_move(payload, current_attachment)

            blocking_reasons = set()
            warning_reasons = set()
            journal = move.company_id._get_be_einvoice_purchase_journal()
            if journal and move.journal_id != journal and move.state == 'draft' and move.move_type in move.get_purchase_types(include_receipts=True):
                move.journal_id = journal.id
            if not move.journal_id:
                blocking_reasons.add('journal_missing')
                move._mark_be_exception('journal_missing', note=_('No Belgian default purchase journal is configured.'), attachment=current_attachment, source=source)
            else:
                move._close_be_exception_records(reasons=['journal_missing'], note=_('Purchase journal available.'))

            match = move._find_be_partner_match(payload)
            move.write({
                'be_einvoice_vendor_match_score': match.get('score') or 0,
                'be_einvoice_vendor_match_reason': match.get('reason') or False,
            })
            if match.get('partner') and (not move.partner_id or move.partner_id.commercial_partner_id != match['partner']):
                move._assign_be_partner(match['partner'], payload)
            if not move.partner_id:
                reason = 'ambiguous_vendor' if match.get('ambiguous') else 'unknown_vendor'
                blocking_reasons.add(reason)
                note = _('Vendor auto-match could not resolve a unique partner.')
                move._mark_be_exception(reason, note=note, attachment=current_attachment, source=source)
            else:
                move._close_be_exception_records(reasons=['unknown_vendor', 'ambiguous_vendor'], note=_('Vendor assigned.'))

            has_identifier = bool(payload.get('vat') or payload.get('company_number') or normalize_vat(move.partner_id.vat) or normalize_company_number(move.partner_id.be_company_number or move.partner_id.company_registry))
            if move.company_id.be_einvoice_require_vat and not has_identifier:
                blocking_reasons.add('missing_vat_company_number')
                move._mark_be_exception(
                    'missing_vat_company_number',
                    note=_('Incoming bill did not provide usable VAT or enterprise number information.'),
                    attachment=current_attachment,
                    source=source,
                )
            else:
                move._close_be_exception_records(reasons=['missing_vat_company_number'], note=_('VAT / company number requirement satisfied.'))

            duplicate_hash = move._compute_be_duplicate_hash(payload)
            move.write({'be_einvoice_duplicate_hash': duplicate_hash or False})
            duplicate_candidate = move._find_be_duplicate_candidate()
            move.write({'be_einvoice_duplicate_candidate_id': duplicate_candidate.id if duplicate_candidate else False})
            if duplicate_candidate and move.company_id.be_einvoice_strict_duplicate_check and not move.be_einvoice_duplicate_false_positive:
                blocking_reasons.add('duplicate_candidate')
                move._mark_be_exception(
                    'duplicate_candidate',
                    note=_('Possible duplicate detected on bill %(bill)s.', bill=duplicate_candidate.display_name),
                    attachment=current_attachment,
                    source=source,
                )
            else:
                move._close_be_exception_records(reasons=['duplicate_candidate'], note=_('Duplicate check completed.'))

            if payload.get('tax_total') and payload['tax_total'] > 0 and not move.fiscal_position_id and not any(line.tax_ids for line in move.invoice_line_ids):
                blocking_reasons.add('missing_taxes_fiscal_position')
                move._mark_be_exception(
                    'missing_taxes_fiscal_position',
                    note=_('The incoming document contains taxes but no vendor bill tax mapping is ready yet.'),
                    attachment=current_attachment,
                    source=source,
                )
            else:
                move._close_be_exception_records(reasons=['missing_taxes_fiscal_position'], note=_('Tax mapping readiness check completed.'))

            if move.company_id.be_einvoice_auto_create_document and move.be_einvoice_documents_installed:
                if move.company_id.be_einvoice_documents_folder_id:
                    document = move._create_or_link_be_document()
                    if document:
                        move._close_be_exception_records(reasons=['workspace_missing', 'document_link_failure'], note=_('Documents linkage available.'))
                    else:
                        warning_reasons.add('document_link_failure')
                else:
                    warning_reasons.add('workspace_missing')
                    move._mark_be_exception(
                        'workspace_missing',
                        note=_('Documents auto-creation is enabled but no Documents workspace/folder is configured.'),
                        attachment=current_attachment,
                        source=source,
                    )
            else:
                move._close_be_exception_records(reasons=['workspace_missing', 'document_link_failure'], note=_('Documents integration not blocking this bill.'))

            for reason in managed_blocking - blocking_reasons:
                move._close_be_exception_records(reasons=[reason], note=False)
            for reason in managed_warning - warning_reasons:
                move._close_be_exception_records(reasons=[reason], note=False)

            if move.be_einvoice_state == 'rejected' and preserve_rejected:
                continue
            if blocking_reasons:
                move.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_state': 'draft_intake'})
            else:
                move._close_be_exception_records(reasons=['approval_blocked'], note=False)
                move.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_state': move._get_be_target_state_after_intake()})
        return True

    def _get_be_open_exceptions(self, reasons=None):
        self.ensure_one()
        domain = [
            ('move_id', '=', self.id),
            ('state', '=', 'open'),
        ]
        if reasons:
            domain.append(('reason', 'in', list(set(reasons))))
        return self.env['be.einvoice.exception'].sudo().search(domain)

    def _apply_be_payload_to_move(self, payload, attachment=False):
        self.ensure_one()
        values = {}
        if attachment:
            values['be_einvoice_received_attachment_id'] = attachment.id
        if payload.get('structured_reference'):
            values['be_einvoice_structured_reference'] = payload['structured_reference']
            if not self.payment_reference:
                values['payment_reference'] = payload['structured_reference']
        if payload.get('company_number'):
            values['be_einvoice_company_number'] = payload['company_number']
        elif self.partner_id and self.partner_id.be_company_number:
            values['be_einvoice_company_number'] = self.partner_id.be_company_number
        if payload.get('bank_iban'):
            values['be_einvoice_supplier_iban'] = payload['bank_iban']
        if payload.get('peppol_identifier'):
            values['be_einvoice_peppol_identifier'] = payload['peppol_identifier']
        elif self.partner_id and self.partner_id.be_peppol_identifier:
            values['be_einvoice_peppol_identifier'] = self.partner_id.be_peppol_identifier
        if values:
            self.with_context(skip_be_einvoice_sync=True).write(values)

    def _assign_be_partner(self, partner, payload):
        self.ensure_one()
        self.partner_id = partner.id
        if hasattr(self, '_onchange_partner_id'):
            self._onchange_partner_id()
        if payload.get('bank_iban'):
            bank = partner.bank_ids.filtered(
                lambda b: normalize_iban(b.sanitized_acc_number or b.acc_number) == payload['bank_iban']
            )[:1]
            if bank:
                self.partner_bank_id = bank.id
        if not self.be_einvoice_company_number and partner.be_company_number:
            self.be_einvoice_company_number = partner.be_company_number
        if not self.be_einvoice_peppol_identifier and partner.be_peppol_identifier:
            self.be_einvoice_peppol_identifier = partner.be_peppol_identifier

    def _get_be_received_attachment(self, attachment=False):
        self.ensure_one()
        if attachment:
            return attachment
        if self.be_einvoice_received_attachment_id:
            return self.be_einvoice_received_attachment_id
        xml_attachment = self.attachment_ids.filtered(
            lambda att: att.mimetype in ('application/xml', 'text/xml') or (att.name or '').lower().endswith('.xml')
        )[:1]
        return xml_attachment or self.attachment_ids[:1]

    def _set_be_received_attachment(self, attachment):
        self.ensure_one()
        if attachment and self.be_einvoice_received_attachment_id != attachment:
            self.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_received_attachment_id': attachment.id})

    def _get_be_blocking_exception_reasons(self):
        return {
            'unknown_vendor',
            'ambiguous_vendor',
            'duplicate_candidate',
            'missing_vat_company_number',
            'journal_missing',
            'missing_taxes_fiscal_position',
            'attachment_parse_failure',
            'approval_blocked',
        }

    def _get_be_blocking_exceptions(self):
        self.ensure_one()
        return self._get_be_open_exceptions(self._get_be_blocking_exception_reasons())

    def _has_be_approvals_satisfied(self):
        self.ensure_one()
        if self.be_einvoice_approval_level_required <= 0:
            return True
        if self.be_einvoice_approval_level_required == 1:
            return bool(self.be_einvoice_approved_level_1_by)
        return bool(self.be_einvoice_approved_level_1_by and self.be_einvoice_approved_level_2_by)

    def _check_be_can_post(self):
        for move in self:
            if not move._is_be_einvoice_applicable():
                continue
            manager_override = bool(self.env.context.get('be_einvoice_manager_override'))
            blocking_exceptions = move._get_be_blocking_exceptions()
            if manager_override:
                blocking_exceptions = blocking_exceptions.filtered(lambda exc: exc.reason != 'approval_blocked')
            if blocking_exceptions:
                raise UserError(_(
                    'Posting is blocked by Belgian e-invoicing exceptions: %s',
                    ', '.join(exception._get_reason_label() for exception in blocking_exceptions),
                ))
            if move.be_einvoice_state == 'rejected' and not manager_override:
                raise UserError(_('Rejected bills cannot be posted until they are resubmitted and approved again.'))
            if not move._has_be_approvals_satisfied() and move.be_einvoice_approval_level_required > 0:
                if not manager_override:
                    move._mark_be_exception('approval_blocked', note=_('Posting attempted before required approvals were completed.'))
                    raise UserError(_('This bill cannot be posted before the required approvals are completed.'))
            if move.be_einvoice_state not in ('approved', 'posted') and not manager_override:
                move.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_state': move._get_be_target_state_after_intake()})
            move._close_be_exception_records(reasons=['approval_blocked'], note=False)
        return True

    def _create_or_link_be_document(self):
        self.ensure_one()
        if not (self.company_id.be_einvoice_auto_create_document and self.be_einvoice_documents_installed):
            return False
        attachment = self.be_einvoice_received_attachment_id or self._get_be_received_attachment()
        if not attachment:
            return False
        folder = self.company_id.be_einvoice_documents_folder_id
        if not folder:
            self._mark_be_exception('workspace_missing', note=_('No Documents workspace/folder is configured.'), attachment=attachment)
            return False
        try:
            document_model = self.env['documents.document'].sudo()
            document = document_model.search([('attachment_id', '=', attachment.id)], limit=1)
            vals = {
                'name': attachment.name or self.display_name,
                'attachment_id': attachment.id,
                'folder_id': folder.id,
                'res_model': self._name,
                'res_id': self.id,
            }
            if document:
                document.write(vals)
            else:
                document = document_model.create(vals)
            self.with_context(skip_be_einvoice_sync=True).write({'be_einvoice_document_id': document.id})
            for exception in self._get_be_open_exceptions():
                if not exception.document_id:
                    exception.document_id = document.id
            return document
        except Exception as err:  # noqa: BLE001
            _logger.exception('Failed to create or link Documents record for bill %s', self.id)
            self._mark_be_exception('document_link_failure', note=str(err), attachment=attachment)
            return False

    def _mark_be_exception(self, reason, note=None, attachment=False, source='manual'):
        self.ensure_one()
        exception_model = self.env['be.einvoice.exception'].sudo()
        existing = exception_model.search([
            ('move_id', '=', self.id),
            ('state', '=', 'open'),
            ('reason', '=', reason),
        ], limit=1)
        exception = exception_model.create_or_update_open_exception(
            reason=reason,
            company=self.company_id,
            move=self,
            attachment=attachment or self.be_einvoice_received_attachment_id,
            uuid=self.peppol_message_uuid,
            source=source,
            note=note,
            document=self.be_einvoice_document_id if self.be_einvoice_document_id else False,
        )
        if not existing or existing.note != note:
            self.message_post(body=self._build_be_audit_message(_('Belgian e-invoicing exception raised: %s', exception._get_reason_label())))
        return exception

    def _close_be_exception_records(self, reasons=None, note=None):
        reason_set = set(reasons or [])
        for move in self:
            to_close = move._get_be_open_exceptions(reason_set)
            if to_close:
                to_close.sudo().write({
                    'state': 'resolved',
                    'resolved_by': self.env.user.id,
                    'resolved_at': fields.Datetime.now(),
                    'resolution_note': note or False,
                })
        return True

    def _refresh_be_exception_summary(self):
        self.invalidate_recordset(['be_einvoice_exception_ids', 'be_einvoice_exception_reason', 'be_einvoice_exception_count'])
        return True

    def _reset_be_approval_fields(self):
        self.ensure_one()
        self.write({
            'be_einvoice_approved_level_1_by': False,
            'be_einvoice_approved_level_1_at': False,
            'be_einvoice_approved_level_2_by': False,
            'be_einvoice_approved_level_2_at': False,
        })

    def _build_be_audit_message(self, base_message):
        self.ensure_one()
        if self.be_einvoice_operation_note:
            return _('%(message)s<br/><b>Note:</b> %(note)s', message=base_message, note=self.be_einvoice_operation_note)
        return base_message

    def _ensure_be_level_1_approver(self):
        if not (
            self.env.user.has_group('peppol_automation.group_be_einvoice_approver_level_1')
            or self.env.user.has_group('peppol_automation.group_be_einvoice_manager')
        ):
            raise AccessError(_('You are not allowed to perform level 1 vendor bill approvals.'))

    def _ensure_be_user(self):
        if not (
            self.env.user.has_group('peppol_automation.group_be_einvoice_user')
            or self.env.user.has_group('peppol_automation.group_be_einvoice_manager')
        ):
            raise AccessError(_('You are not allowed to use the Belgian e-invoicing operations actions.'))

    def _ensure_be_level_2_approver(self):
        if not (
            self.env.user.has_group('peppol_automation.group_be_einvoice_approver_level_2')
            or self.env.user.has_group('peppol_automation.group_be_einvoice_manager')
        ):
            raise AccessError(_('You are not allowed to perform level 2 vendor bill approvals.'))

    def _ensure_be_manager(self):
        if not self.env.user.has_group('peppol_automation.group_be_einvoice_manager'):
            raise AccessError(_('You are not allowed to use the Belgian e-invoicing manager override actions.'))

    def _get_be_reconciliation_helper_values(self):
        self.ensure_one()
        return {
            'structured_reference': self.be_einvoice_structured_reference or self.payment_reference,
            'supplier_iban': self.be_einvoice_supplier_iban or normalize_iban(self.partner_bank_id.sanitized_acc_number or self.partner_bank_id.acc_number),
            'payment_reference': self.payment_reference,
            'vendor_reference': self.ref,
            'amount_total': self.amount_total,
            'currency': self.currency_id.name,
        }
