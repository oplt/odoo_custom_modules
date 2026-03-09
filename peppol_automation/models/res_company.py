from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .be_einvoice_common import BE_EINVOICE_VENDOR_MATCH_MODE_SELECTION


class ResCompany(models.Model):
    _inherit = 'res.company'

    be_einvoice_default_purchase_journal_id = fields.Many2one(
        'account.journal',
        string='Belgian Default Purchase Journal',
        domain="[('type', '=', 'purchase'), ('company_id', '=', id)]",
        check_company=True,
        help='Default purchase journal used by Belgian e-invoicing intake automation.',
    )
    be_einvoice_documents_folder_model = fields.Char(
        compute='_compute_be_einvoice_documents_folder_model',
        help='Technical model holder for optional Documents integration.',
    )
    be_einvoice_documents_folder_id = fields.Many2oneReference(
        string='Belgian Documents Workspace / Folder',
        model_field='be_einvoice_documents_folder_model',
        help='Optional Documents folder used for incoming Belgian e-invoicing records when the Documents app is installed.',
    )
    be_einvoice_threshold_1 = fields.Monetary(
        string='Approval Threshold 1',
        currency_field='currency_id',
        default=0.0,
        help='Bills below this amount do not require approval.',
    )
    be_einvoice_threshold_2 = fields.Monetary(
        string='Approval Threshold 2',
        currency_field='currency_id',
        default=0.0,
        help='Bills at or above this amount require level 1 and level 2 approval.',
    )
    be_einvoice_auto_create_document = fields.Boolean(
        string='Auto Create Documents Record',
        default=True,
        help='Create a linked document record automatically when Documents is installed and a workspace/folder is configured.',
    )
    be_einvoice_strict_duplicate_check = fields.Boolean(
        string='Strict Duplicate Check',
        default=True,
        help='Block intake automation when a duplicate hash already exists on another vendor bill.',
    )
    be_einvoice_vendor_auto_match_mode = fields.Selection(
        selection=BE_EINVOICE_VENDOR_MATCH_MODE_SELECTION,
        string='Vendor Auto-Match Mode',
        default='strict',
        required=True,
        help='Controls how aggressively vendor auto-matching should try to resolve incoming bills.',
    )
    be_einvoice_require_vat = fields.Boolean(
        string='Require VAT / Company Number',
        default=True,
        help='When enabled, missing VAT and enterprise number metadata is flagged as an intake exception.',
    )
    be_einvoice_documents_installed = fields.Boolean(compute='_compute_be_einvoice_documents_installed')

    @api.depends_context('uid')
    def _compute_be_einvoice_documents_installed(self):
        installed = 'documents.document' in self.env
        for company in self:
            company.be_einvoice_documents_installed = installed

    @api.depends_context('uid')
    def _compute_be_einvoice_documents_folder_model(self):
        model_name = 'documents.document' if 'documents.document' in self.env else False
        for company in self:
            company.be_einvoice_documents_folder_model = model_name

    @api.constrains('be_einvoice_threshold_1', 'be_einvoice_threshold_2')
    def _check_be_einvoice_thresholds(self):
        for company in self:
            if company.be_einvoice_threshold_1 < 0 or company.be_einvoice_threshold_2 < 0:
                raise ValidationError(_('Approval thresholds must be positive or zero.'))
            if company.be_einvoice_threshold_1 > company.be_einvoice_threshold_2:
                raise ValidationError(_('Approval threshold 1 cannot be greater than threshold 2.'))

    @api.constrains('be_einvoice_default_purchase_journal_id')
    def _check_be_einvoice_default_purchase_journal_id(self):
        for company in self:
            journal = company.be_einvoice_default_purchase_journal_id
            if journal and journal.type != 'purchase':
                raise ValidationError(_('The Belgian default purchase journal must be a purchase journal.'))

    @api.constrains('be_einvoice_documents_folder_id')
    def _check_be_einvoice_documents_folder_id(self):
        for company in self.filtered('be_einvoice_documents_installed'):
            folder = company.be_einvoice_documents_folder_id
            if folder and getattr(folder, 'type', False) != 'folder':
                raise ValidationError(_('The Belgian Documents workspace/folder must point to a folder record.'))

    def _get_be_einvoice_purchase_journal(self):
        self.ensure_one()
        return self.be_einvoice_default_purchase_journal_id or self.peppol_purchase_journal_id
