from odoo import _, models


class AccountEdiProxyClientUser(models.Model):
    _inherit = 'account_edi_proxy_client.user'

    def _peppol_import_invoice(self, attachment, peppol_state, uuid, journal=None):
        self.ensure_one()
        company = self.company_id
        if company.country_id.code == 'BE' and not journal:
            journal = company._get_be_einvoice_purchase_journal()
            if not journal:
                self.env['be.einvoice.exception'].sudo().create_or_update_open_exception(
                    reason='journal_missing',
                    company=company,
                    attachment=attachment,
                    uuid=uuid,
                    source='peppol',
                    note=_('Peppol intake is waiting for a Belgian default purchase journal configuration.'),
                )
                return {}

        result = super()._peppol_import_invoice(attachment, peppol_state, uuid, journal=journal)
        move = result.get('move')
        if move and move.company_id.country_id.code == 'BE' and move.is_purchase_document(include_receipts=True):
            self.env['be.einvoice.exception'].sudo().search([
                ('state', '=', 'open'),
                ('reason', '=', 'journal_missing'),
                ('company_id', '=', company.id),
                ('move_id', '=', False),
                ('peppol_message_uuid', '=', uuid),
            ]).write({
                'state': 'resolved',
                'resolved_by': self.env.user.id,
                'resolved_at': move.create_date,
                'resolution_note': _('Vendor bill created after journal configuration was fixed.'),
            })
            move.with_context(skip_be_einvoice_attachment_hook=True)._run_be_einvoice_intake(source='peppol', attachment=attachment)
        return result
