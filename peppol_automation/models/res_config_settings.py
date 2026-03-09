from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    be_einvoice_default_purchase_journal_id = fields.Many2one(
        related='company_id.be_einvoice_default_purchase_journal_id',
        readonly=False,
    )
    be_einvoice_documents_folder_model = fields.Char(
        related='company_id.be_einvoice_documents_folder_model',
    )
    be_einvoice_documents_folder_id = fields.Many2oneReference(
        related='company_id.be_einvoice_documents_folder_id',
        readonly=False,
        model_field='be_einvoice_documents_folder_model',
    )
    be_einvoice_threshold_1 = fields.Monetary(
        related='company_id.be_einvoice_threshold_1',
        readonly=False,
        currency_field='currency_id',
    )
    be_einvoice_threshold_2 = fields.Monetary(
        related='company_id.be_einvoice_threshold_2',
        readonly=False,
        currency_field='currency_id',
    )
    be_einvoice_auto_create_document = fields.Boolean(
        related='company_id.be_einvoice_auto_create_document',
        readonly=False,
    )
    be_einvoice_strict_duplicate_check = fields.Boolean(
        related='company_id.be_einvoice_strict_duplicate_check',
        readonly=False,
    )
    be_einvoice_vendor_auto_match_mode = fields.Selection(
        related='company_id.be_einvoice_vendor_auto_match_mode',
        readonly=False,
    )
    be_einvoice_require_vat = fields.Boolean(
        related='company_id.be_einvoice_require_vat',
        readonly=False,
    )
    be_einvoice_documents_installed = fields.Boolean(
        related='company_id.be_einvoice_documents_installed',
    )
