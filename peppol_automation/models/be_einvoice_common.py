import re
from decimal import Decimal, ROUND_HALF_UP

BE_EINVOICE_STATE_SELECTION = [
    ('draft_intake', 'Draft Intake'),
    ('waiting_approval', 'Waiting Approval'),
    ('partially_approved', 'Partially Approved'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('posted', 'Posted'),
]

BE_EINVOICE_EXCEPTION_REASON_SELECTION = [
    ('unknown_vendor', 'Unknown Vendor'),
    ('ambiguous_vendor', 'Ambiguous Vendor'),
    ('duplicate_candidate', 'Duplicate Candidate'),
    ('missing_vat_company_number', 'Missing VAT / Company Number'),
    ('journal_missing', 'Journal Missing'),
    ('workspace_missing', 'Workspace Missing'),
    ('missing_taxes_fiscal_position', 'Missing Taxes / Fiscal Position'),
    ('attachment_parse_failure', 'Attachment Parse Failure'),
    ('document_link_failure', 'Document Link Failure'),
    ('approval_blocked', 'Approval Blocked'),
]

BE_EINVOICE_VENDOR_MATCH_MODE_SELECTION = [
    ('disabled', 'Disabled'),
    ('identifiers_only', 'Identifiers Only'),
    ('strict', 'Strict'),
]

BE_EINVOICE_EXCEPTION_PRIORITY = {
    'journal_missing': 10,
    'attachment_parse_failure': 20,
    'unknown_vendor': 30,
    'ambiguous_vendor': 40,
    'missing_vat_company_number': 50,
    'missing_taxes_fiscal_position': 60,
    'workspace_missing': 70,
    'document_link_failure': 80,
    'duplicate_candidate': 90,
    'approval_blocked': 100,
}


def normalize_text(value):
    if not value:
        return ''
    value = re.sub(r'\s+', ' ', value)
    return value.strip().casefold()


def normalize_digits(value):
    return ''.join(re.findall(r'\d+', value or ''))


def normalize_company_number(value):
    return normalize_digits(value)


def normalize_iban(value):
    return re.sub(r'[^A-Za-z0-9]+', '', value or '').upper()


def normalize_vat(value):
    if not value:
        return ''
    value = re.sub(r'[^A-Za-z0-9]+', '', value).upper()
    digits = normalize_digits(value)
    if value.startswith('BE'):
        return f'BE{digits}' if digits else ''
    if len(digits) == 10:
        return f'BE{digits}'
    return value


def decimal_to_string(value, precision='0.01'):
    decimal_value = Decimal(str(value or 0.0)).quantize(Decimal(precision), rounding=ROUND_HALF_UP)
    return format(decimal_value, 'f')
