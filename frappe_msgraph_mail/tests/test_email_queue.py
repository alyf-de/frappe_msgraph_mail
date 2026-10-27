import frappe
from frappe.tests import IntegrationTestCase

from frappe_msgraph_mail.overrides.email_queue import retry_sending


class TestGraphRetrySending(IntegrationTestCase):
	def test_retry_sending_confirms_uncertain_delivery(self):
		uncertain = self.queue(msgraph_delivery_uncertain=1)
		other = self.queue(msgraph_delivery_uncertain=1)

		retry_sending([uncertain.name])

		uncertain.reload()
		self.assertEqual(uncertain.status, "Not Sent")
		self.assertFalse(uncertain.msgraph_delivery_uncertain)
		other.reload()
		self.assertEqual(other.status, "Error")
		self.assertTrue(other.msgraph_delivery_uncertain)

	def test_retry_sending_requires_permission(self):
		queue = self.queue(msgraph_delivery_uncertain=1)

		with self.set_user("Guest"), self.assertRaises(frappe.PermissionError):
			retry_sending([queue.name])

		self.assertTrue(queue.reload().msgraph_delivery_uncertain)

	def queue(self, **fields):
		return frappe.get_doc(
			{
				"doctype": "Email Queue",
				"sender": "sender@example.invalid",
				"message": "Subject: Test\r\n\r\nHello",
				"status": "Error",
				"recipients": [{"recipient": "recipient@example.invalid"}],
				**fields,
			}
		).insert(ignore_permissions=True)
