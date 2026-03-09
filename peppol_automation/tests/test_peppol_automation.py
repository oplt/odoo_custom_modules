from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install')
class TestPeppolAutomation(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.change_company_country(cls.env.company, cls.env.ref('base.be'))
        cls.company = cls.env.company
        cls.company.write({
            'be_einvoice_default_purchase_journal_id': cls.company_data['default_journal_purchase'].id,
            'be_einvoice_threshold_1': 100.0,
            'be_einvoice_threshold_2': 500.0,
            'be_einvoice_vendor_auto_match_mode': 'strict',
            'be_einvoice_require_vat': True,
            'be_einvoice_auto_create_document': True,
            'be_einvoice_strict_duplicate_check': True,
        })
        cls.vendor = cls.env['res.partner'].create({
            'name': 'Belgian Supplier',
            'supplier_rank': 10,
            'vat': 'BE0123456789',
            'company_registry': '0123456789',
            'property_account_payable_id': cls.company_data['default_account_payable'].id,
            'property_supplier_payment_term_id': cls.pay_terms_a.id,
        })
        cls.vendor_by_company_number = cls.env['res.partner'].create({
            'name': 'Company Number Supplier',
            'supplier_rank': 10,
            'company_registry': '0987654321',
            'property_account_payable_id': cls.company_data['default_account_payable'].id,
            'property_supplier_payment_term_id': cls.pay_terms_a.id,
        })
        cls.approver_level_1 = new_test_user(
            cls.env,
            login='be_approver_l1',
            groups='peppol_automation.group_be_einvoice_approver_level_1',
            company_id=cls.company.id,
        )
        cls.approver_level_2 = new_test_user(
            cls.env,
            login='be_approver_l2',
            groups='peppol_automation.group_be_einvoice_approver_level_2',
            company_id=cls.company.id,
        )
        cls.ops_user = new_test_user(
            cls.env,
            login='be_ops_user',
            groups='peppol_automation.group_be_einvoice_user',
            company_id=cls.company.id,
        )
        cls.manager_user = new_test_user(
            cls.env,
            login='be_ops_manager',
            groups='peppol_automation.group_be_einvoice_manager',
            company_id=cls.company.id,
        )
        cls.documents_installed = 'documents.document' in cls.env
        if cls.documents_installed:
            cls.documents_folder = cls.env['documents.document'].create({
                'name': 'Belgian Ops',
                'type': 'folder',
            })
            cls.company.be_einvoice_documents_folder_id = cls.documents_folder.id

    def _create_bill(self, amount=100.0, partner=None, taxes=None, reference='SUP-001'):
        taxes = taxes if taxes is not None else self.tax_purchase_a
        return self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': partner.id if partner else False,
            'journal_id': self.company.be_einvoice_default_purchase_journal_id.id,
            'ref': reference,
            'invoice_date': '2026-01-15',
            'invoice_line_ids': [Command.create({
                'name': 'Consulting',
                'quantity': 1,
                'price_unit': amount,
                'tax_ids': [Command.set(taxes.ids)] if taxes else [],
            })],
        })

    def _make_xml(self, *, supplier_name='Belgian Supplier', vat='BE0123456789', company_number='0123456789',
                  endpoint='BE0123456789', invoice_id='INV-001', payment_id='+++123/4567/89012+++',
                  issue_date='2026-01-15', payable='121.00', tax='21.00', iban='BE68539007547034'):
        vat_xml = f'<cac:PartyTaxScheme><cbc:CompanyID>{vat}</cbc:CompanyID></cac:PartyTaxScheme>' if vat else ''
        company_xml = f'<cac:PartyLegalEntity><cbc:CompanyID>{company_number}</cbc:CompanyID><cbc:RegistrationName>{supplier_name}</cbc:RegistrationName></cac:PartyLegalEntity>' if company_number else f'<cac:PartyLegalEntity><cbc:RegistrationName>{supplier_name}</cbc:RegistrationName></cac:PartyLegalEntity>'
        endpoint_xml = f'<cbc:EndpointID schemeID="0208">{endpoint}</cbc:EndpointID>' if endpoint else ''
        return f'''<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
    <cbc:ID>{invoice_id}</cbc:ID>
    <cbc:IssueDate>{issue_date}</cbc:IssueDate>
    <cac:AccountingSupplierParty>
        <cac:Party>
            {endpoint_xml}
            <cac:PartyName><cbc:Name>{supplier_name}</cbc:Name></cac:PartyName>
            {vat_xml}
            {company_xml}
        </cac:Party>
    </cac:AccountingSupplierParty>
    <cac:PaymentMeans>
        <cbc:PaymentID>{payment_id}</cbc:PaymentID>
        <cac:PayeeFinancialAccount><cbc:ID>{iban}</cbc:ID></cac:PayeeFinancialAccount>
    </cac:PaymentMeans>
    <cac:TaxTotal><cbc:TaxAmount currencyID="EUR">{tax}</cbc:TaxAmount></cac:TaxTotal>
    <cac:LegalMonetaryTotal><cbc:PayableAmount currencyID="EUR">{payable}</cbc:PayableAmount></cac:LegalMonetaryTotal>
</Invoice>
'''.encode()

    def _attach_xml(self, bill, xml_content, name='incoming.xml'):
        return self.env['ir.attachment'].create({
            'name': name,
            'raw': xml_content,
            'type': 'binary',
            'mimetype': 'application/xml',
            'res_model': 'account.move',
            'res_id': bill.id,
        })

    def test_config_settings_persistence(self):
        settings = self.env['res.config.settings'].create({
            'company_id': self.company.id,
            'be_einvoice_threshold_1': 250.0,
            'be_einvoice_threshold_2': 750.0,
            'be_einvoice_strict_duplicate_check': False,
            'be_einvoice_vendor_auto_match_mode': 'identifiers_only',
            'be_einvoice_require_vat': False,
        })
        settings.execute()
        self.assertEqual(self.company.be_einvoice_threshold_1, 250.0)
        self.assertEqual(self.company.be_einvoice_threshold_2, 750.0)
        self.assertFalse(self.company.be_einvoice_strict_duplicate_check)
        self.assertEqual(self.company.be_einvoice_vendor_auto_match_mode, 'identifiers_only')
        self.assertFalse(self.company.be_einvoice_require_vat)

    def test_vendor_matching_by_vat(self):
        bill = self._create_bill(amount=100.0, partner=None, taxes=False, reference='VAT-001')
        attachment = self._attach_xml(bill, self._make_xml(invoice_id='VAT-001', payable='100.00', tax='0.00'))
        bill._run_be_einvoice_intake(source='attachment', attachment=attachment)
        self.assertEqual(bill.partner_id.commercial_partner_id, self.vendor)
        self.assertEqual(bill.be_einvoice_vendor_match_reason, 'vat')

    def test_vendor_matching_by_company_number(self):
        bill = self._create_bill(amount=100.0, partner=None, taxes=False, reference='COMP-001')
        xml = self._make_xml(
            supplier_name='Company Number Supplier',
            vat='',
            company_number='0987654321',
            endpoint='',
            invoice_id='COMP-001',
            payable='100.00',
            tax='0.00',
        )
        attachment = self._attach_xml(bill, xml, name='company_number.xml')
        bill._run_be_einvoice_intake(source='attachment', attachment=attachment)
        self.assertEqual(bill.partner_id.commercial_partner_id, self.vendor_by_company_number)
        self.assertEqual(bill.be_einvoice_vendor_match_reason, 'company_number')

    def test_vendor_auto_match_disabled_requires_manual_vendor(self):
        self.company.be_einvoice_vendor_auto_match_mode = 'disabled'
        bill = self._create_bill(amount=100.0, partner=None, taxes=False, reference='DISABLED-001')
        attachment = self._attach_xml(bill, self._make_xml(invoice_id='DISABLED-001', payable='100.00', tax='0.00'))
        bill._run_be_einvoice_intake(source='attachment', attachment=attachment)
        self.assertFalse(bill.partner_id)
        self.assertEqual(bill.be_einvoice_vendor_match_reason, 'disabled')
        self.assertEqual(bill.be_einvoice_exception_reason, 'unknown_vendor')

    def test_duplicate_detection(self):
        bill_1 = self._create_bill(amount=100.0, partner=self.vendor, reference='DUP-001')
        xml_1 = self._attach_xml(bill_1, self._make_xml(invoice_id='DUP-001', payable='100.00', tax='0.00'))
        bill_1._run_be_einvoice_intake(source='attachment', attachment=xml_1)

        bill_2 = self._create_bill(amount=100.0, partner=self.vendor, reference='DUP-001')
        xml_2 = self._attach_xml(bill_2, self._make_xml(invoice_id='DUP-001', payable='100.00', tax='0.00'), name='dup2.xml')
        bill_2._run_be_einvoice_intake(source='attachment', attachment=xml_2)

        self.assertEqual(bill_2.be_einvoice_duplicate_candidate_id, bill_1)
        self.assertEqual(bill_2.be_einvoice_exception_reason, 'duplicate_candidate')

    def test_approval_thresholds(self):
        bill_low = self._create_bill(amount=50.0, partner=self.vendor, reference='TH-LOW')
        bill_mid = self._create_bill(amount=150.0, partner=self.vendor, reference='TH-MID')
        bill_high = self._create_bill(amount=600.0, partner=self.vendor, reference='TH-HIGH')

        self.assertEqual(bill_low.be_einvoice_approval_level_required, 0)
        self.assertEqual(bill_mid.be_einvoice_approval_level_required, 1)
        self.assertEqual(bill_high.be_einvoice_approval_level_required, 2)

    def test_posting_blocked_before_approval(self):
        bill = self._create_bill(amount=150.0, partner=self.vendor, reference='APP-001')
        bill.with_user(self.ops_user).action_submit_for_approval()
        self.assertEqual(bill.be_einvoice_state, 'waiting_approval')
        with self.assertRaises(UserError):
            bill.action_post()

    def test_manager_override_behavior(self):
        bill = self._create_bill(amount=150.0, partner=self.vendor, reference='OVR-001')
        bill.with_user(self.ops_user).action_submit_for_approval()
        bill.with_user(self.manager_user).action_be_override_and_post()
        self.assertEqual(bill.state, 'posted')
        self.assertEqual(bill.be_einvoice_state, 'posted')
        self.assertEqual(bill.be_einvoice_override_by, self.manager_user)

    def test_exception_state_creation(self):
        bill = self._create_bill(amount=100.0, partner=None, taxes=False, reference='ERR-001')
        xml = self._make_xml(supplier_name='Unknown Supplier', vat='', company_number='', endpoint='', payable='100.00', tax='0.00', invoice_id='ERR-001')
        attachment = self._attach_xml(bill, xml, name='unknown_vendor.xml')
        bill._run_be_einvoice_intake(source='attachment', attachment=attachment)
        exception = self.env['be.einvoice.exception'].sudo().search([('move_id', '=', bill.id), ('state', '=', 'open')], limit=1)
        self.assertTrue(exception)
        self.assertIn(exception.reason, ('unknown_vendor', 'missing_vat_company_number'))
        self.assertEqual(bill.be_einvoice_state, 'draft_intake')

    def test_attachment_parse_failure_creates_exception(self):
        bill = self._create_bill(amount=100.0, partner=None, taxes=False, reference='PARSE-001')
        attachment = self._attach_xml(bill, b'<Invoice><broken>', name='broken.xml')
        bill._run_be_einvoice_intake(source='attachment', attachment=attachment)
        exception = self.env['be.einvoice.exception'].sudo().search([
            ('move_id', '=', bill.id),
            ('reason', '=', 'attachment_parse_failure'),
            ('state', '=', 'open'),
        ], limit=1)
        self.assertTrue(exception)
        self.assertEqual(bill.be_einvoice_state, 'draft_intake')

    def test_attachment_and_optional_document_linking(self):
        bill = self._create_bill(amount=100.0, partner=self.vendor, reference='DOC-001')
        attachment = self._attach_xml(bill, self._make_xml(invoice_id='DOC-001', payable='100.00', tax='0.00'), name='document.xml')
        bill._run_be_einvoice_intake(source='attachment', attachment=attachment)
        self.assertEqual(bill.be_einvoice_received_attachment_id, attachment)
        if self.documents_installed:
            self.assertTrue(bill.be_einvoice_document_id)
        else:
            self.assertFalse(bill.be_einvoice_document_id)

    def test_access_control_for_approval_actions(self):
        bill = self._create_bill(amount=150.0, partner=self.vendor, reference='ACL-001')
        bill.with_user(self.ops_user).action_submit_for_approval()
        with self.assertRaises(AccessError):
            bill.with_user(self.ops_user).action_be_approve_level_1()
        bill.with_user(self.approver_level_1).action_be_approve_level_1()
        self.assertEqual(bill.be_einvoice_approved_level_1_by, self.approver_level_1)

    def test_access_control_for_submit_action(self):
        bill = self._create_bill(amount=150.0, partner=self.vendor, reference='ACL-SUBMIT-001')
        with self.assertRaises(AccessError):
            bill.action_submit_for_approval()
        bill.with_user(self.ops_user).action_submit_for_approval()
        self.assertEqual(bill.be_einvoice_state, 'waiting_approval')

    def test_manager_override_does_not_bypass_non_approval_exceptions(self):
        bill = self._create_bill(amount=150.0, partner=None, taxes=False, reference='OVR-BLOCK-001')
        attachment = self._attach_xml(
            bill,
            self._make_xml(
                supplier_name='Unknown Supplier',
                vat='',
                company_number='',
                endpoint='',
                invoice_id='OVR-BLOCK-001',
                payable='150.00',
                tax='0.00',
            ),
        )
        bill._run_be_einvoice_intake(source='attachment', attachment=attachment)
        with self.assertRaises(UserError):
            bill.with_user(self.manager_user).action_be_override_and_post()
