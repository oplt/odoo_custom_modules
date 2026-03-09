{
    'name': 'Belgian Peppol Accounting Automation',
    'summary': 'Belgian Peppol intake, approvals, exceptions, and accounting operations automation',
    'description': """
Belgian Peppol Accounting Automation
====================================

Adds Belgium-focused vendor bill intake automation, approval workflows,
exception handling, duplicate detection, and optional Documents integration
on top of Odoo Accounting and Peppol.
    """,
    'author': 'OpenAI',
    'license': 'LGPL-3',
    'website': 'https://openai.com',
    'category': 'Accounting/Localizations',
    'version': '19.0.1.0.0',
    'depends': [
        'account',
        'mail',
        'l10n_be',
        'purchase',
        'base_vat',
        'base_iban',
        'account_peppol',
    ],
    'data': [
        'security/peppol_automation_groups.xml',
        'security/ir.model.access.csv',
        'data/ir_server_actions.xml',
        'views/res_config_settings_views.xml',
        'views/account_move_views.xml',
        'views/be_einvoice_exception_views.xml',
        'views/menu_views.xml',
    ],
    'installable': True,
    'application': False,
}
