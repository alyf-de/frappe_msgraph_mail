from unittest.mock import Mock, patch

import frappe
import requests
from frappe.tests import UnitTestCase

from frappe_msgraph_mail.email_account import GraphEmailAccountMixin


class TestGraphEmailAccount(UnitTestCase):
	def setUp(self):
		self.enterContext(patch.object(frappe.local, "lang", "en"))
		self.account = Mock(
			email_id="sender@example.com",
			auth_method="OAuth",
			connected_app="Microsoft Graph",
			connected_user="Administrator",
			backend_app_flow=0,
		)
		self.account.get_access_token.return_value = "test-access-token"
		self.document = GraphEmailAccountMixin()
		self.document.name = "Graph Test"
		self.get_doc = self.enterContext(patch("frappe.get_doc", return_value=self.account))
		self.post = self.enterContext(patch("frappe_msgraph_mail.email_account.requests.post"))
		self.post.return_value.status_code = 202

	def test_sends_text_using_saved_account_and_existing_oauth(self):
		self.document.email_id = "forged@example.com"
		self.document.connected_app = "Forged App"
		result = self.send_email()

		self.assertEqual(result, {"status": "accepted"})
		self.get_doc.assert_called_once_with("Email Account", "Graph Test")
		self.account.check_permission.assert_called_once_with("write")
		self.account.get_access_token.assert_called_once_with()
		self.post.assert_called_once_with(
			"https://graph.microsoft.com/v1.0/users/sender%40example.com/sendMail",
			headers={"Authorization": "Bearer test-access-token"},
			json={
				"message": {
					"subject": "Grüße",
					"body": {"contentType": "Text", "content": "Test message"},
					"toRecipients": [{"emailAddress": {"address": "recipient@example.com"}}],
				}
			},
			timeout=(10, 30),
			allow_redirects=False,
		)

	def test_backend_flow_does_not_require_connected_user(self):
		self.account.backend_app_flow = 1
		self.account.connected_user = None
		self.send_email()
		self.account.get_access_token.assert_called_once_with()

	def test_requires_system_manager(self):
		with (
			patch.dict(frappe.local.session, {"user": "user@example.com"}),
			patch("frappe.get_roles", return_value=[]),
		):
			with self.assertRaises(frappe.PermissionError):
				self.send_email()
		self.post.assert_not_called()
		self.account.get_access_token.assert_not_called()

	def test_requires_account_write_permission(self):
		self.account.check_permission.side_effect = frappe.PermissionError
		with self.assertRaises(frappe.PermissionError):
			self.send_email()
		self.post.assert_not_called()
		self.account.get_access_token.assert_not_called()

	def test_rejects_incomplete_oauth_configuration(self):
		for field, value in (("auth_method", "Basic"), ("connected_app", None), ("connected_user", None)):
			with self.subTest(field=field), patch.object(self.account, field, value):
				with self.assertRaises(frappe.ValidationError):
					self.send_email()
		self.account.get_access_token.assert_not_called()
		self.post.assert_not_called()

	def test_missing_token_does_not_send(self):
		self.account.get_access_token.return_value = None
		with self.assertRaisesRegex(frappe.ValidationError, "Authorize API access"):
			self.send_email()
		self.post.assert_not_called()

	def test_rejects_invalid_or_multiple_recipients_before_loading_token(self):
		for recipient in ("", "invalid", "a@example.com,b@example.com", "a@example.com\nb@example.com"):
			with self.subTest(recipient=recipient), self.assertRaises(frappe.ValidationError):
				self.send_email(recipient=recipient)
		self.account.get_access_token.assert_not_called()
		self.post.assert_not_called()

	def test_rejects_empty_subject_or_message(self):
		for values in ({"subject": " "}, {"message": " "}):
			with self.subTest(values=values), self.assertRaises(frappe.ValidationError):
				self.send_email(**values)
		self.post.assert_not_called()

	def test_timeout_is_not_retried_or_reported_as_success(self):
		self.post.side_effect = requests.Timeout("secret response detail")
		with self.assertRaisesRegex(frappe.ValidationError, "may already have been accepted") as error:
			self.send_email()
		self.assertNotIn("secret response detail", str(error.exception))
		self.post.assert_called_once()

	def test_http_errors_are_not_retried_or_reported_as_success(self):
		for status in (200, 302, 400, 401, 403, 404, 429, 500):
			with self.subTest(status=status):
				self.post.reset_mock()
				self.post.return_value.status_code = status
				with self.assertRaisesRegex(frappe.ValidationError, str(status)):
					self.send_email()
				self.post.assert_called_once()

	def send_email(self, **kwargs):
		return self.document.send_graph_test_email(
			**{"recipient": "recipient@example.com", "subject": "Grüße", "message": "Test message", **kwargs}
		)
