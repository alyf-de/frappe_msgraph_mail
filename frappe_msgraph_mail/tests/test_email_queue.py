import base64
from email import message_from_bytes
from unittest.mock import Mock, patch

import frappe
from frappe.tests import IntegrationTestCase

from frappe_msgraph_mail.overrides.email_queue import retry_sending


class TestGraphSendEmailQueue(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.account = frappe.get_doc(
			{
				"doctype": "Email Account",
				"email_account_name": "Graph Send " + frappe.generate_hash(length=10),
				"email_id": "graph-send@example.invalid",
				"enable_incoming": 0,
				"enable_outgoing": 0,
			}
		).insert()
		self.account.db_set({"enable_outgoing": 1, "msgraph_transport": "Microsoft Graph"})
		# Email Queue.send() commits, so the records survive the test transaction.
		self.addCleanup(self.cleanup_records)
		frappe.flags.testing_email = True
		self.addCleanup(frappe.flags.pop, "testing_email", None)
		self.enterContext(
			patch(
				"frappe.email.doctype.email_account.email_account.EmailAccount.get_access_token",
				return_value="access-token",
			)
		)
		self.post = self.enterContext(
			patch("frappe_msgraph_mail.graph.client.requests.post", return_value=Mock(status_code=202))
		)

	def test_sends_one_graph_request_with_to_cc_and_bcc(self):
		queue = frappe.get_doc(
			{
				"doctype": "Email Queue",
				"email_account": self.account.name,
				"sender": self.account.email_id,
				"message": "Subject: Graph\r\nTo: to@example.invalid\r\n\r\nHello",
				"status": "Not Sent",
				"expose_recipients": "header",
				"show_as_cc": "cc@example.invalid",
				"show_as_bcc": "bcc@example.invalid",
				"recipients": [
					{"recipient": "to@example.invalid"},
					{"recipient": "cc@example.invalid"},
					{"recipient": "bcc@example.invalid"},
				],
			}
		).insert(ignore_permissions=True)

		# force_send like "Send Now", so muted emails on a developer bench do not skip the send.
		queue.send(force_send=True)

		queue.reload()
		self.assertEqual(queue.status, "Sent")
		self.assertFalse(queue.msgraph_delivery_uncertain)
		self.assertTrue(all(row.status == "Sent" for row in queue.recipients))
		self.post.assert_called_once()
		sent = message_from_bytes(base64.b64decode(self.post.call_args.kwargs["data"]))
		self.assertEqual(sent["To"], "to@example.invalid")
		self.assertEqual(sent["Cc"], "cc@example.invalid")
		self.assertEqual(sent["Bcc"], "bcc@example.invalid")

	def cleanup_records(self):
		frappe.db.rollback()
		for name in frappe.get_all("Email Queue", {"email_account": self.account.name}, pluck="name"):
			frappe.delete_doc("Email Queue", name, force=True)
		frappe.delete_doc("Email Account", self.account.name, force=True)
		frappe.db.commit()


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
