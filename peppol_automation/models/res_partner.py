from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .be_einvoice_common import normalize_company_number


class ResPartner(models.Model):
    _inherit = 'res.partner'

    be_company_number = fields.Char(
        string='Belgian Company Number',
        compute='_compute_be_company_number',
        inverse='_inverse_be_company_number',
        store=True,
        index=True,
        help='Normalized Belgian enterprise number used by the Belgian e-invoicing automation pipeline.',
    )
    be_peppol_identifier = fields.Char(
        string='Peppol Identifier',
        compute='_compute_be_peppol_identifier',
        store=True,
        index=True,
    )

    @api.depends('company_registry', 'vat', 'country_id')
    def _compute_be_company_number(self):
        for partner in self:
            company_number = normalize_company_number(partner.company_registry)
            if not company_number and partner._deduce_country_code() == 'BE':
                company_number = normalize_company_number(partner.vat)
            partner.be_company_number = company_number or False

    def _inverse_be_company_number(self):
        for partner in self:
            if partner.be_company_number:
                partner.company_registry = partner.be_company_number
            elif not partner.company_registry:
                partner.company_registry = False

    @api.depends('peppol_eas', 'peppol_endpoint')
    def _compute_be_peppol_identifier(self):
        for partner in self:
            if partner.peppol_eas and partner.peppol_endpoint:
                partner.be_peppol_identifier = f'{partner.peppol_eas}:{partner.peppol_endpoint}'.lower()
            else:
                partner.be_peppol_identifier = False

    @api.constrains('be_company_number')
    def _check_be_company_number(self):
        for partner in self:
            if partner.be_company_number and not partner.be_company_number.isdigit():
                raise ValidationError(_('Belgian company numbers must contain digits only.'))
