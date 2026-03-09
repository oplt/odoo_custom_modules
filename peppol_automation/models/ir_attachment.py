from odoo import models


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    def _post_add_create(self, **kwargs):
        res = super()._post_add_create(**kwargs)
        if self.env.context.get('skip_be_einvoice_attachment_hook'):
            return res
        move_ids = {attachment.res_id for attachment in self if attachment.res_model == 'account.move' and attachment.res_id}
        if move_ids:
            moves = self.env['account.move'].browse(move_ids).exists().filtered(lambda move: move._is_be_einvoice_applicable() and move.state == 'draft')
            if moves:
                moves.with_context(skip_be_einvoice_attachment_hook=True)._run_be_einvoice_intake(source='attachment')
        return res
