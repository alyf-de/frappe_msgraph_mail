import base64
import json
from unittest.mock import Mock, call, patch

import frappe
from frappe.email.receive import SentEmailInInboxError
from frappe.tests import UnitTestCase

from frappe_msgraph_mail.graph import GraphMailError
from frappe_msgraph_mail.receive import GraphMailReceiver


class TestGraphMailReceiver(UnitTestCase):
	def setUp(self):
		self.account = Mock(
			msgraph_incoming_cursor="old-cursor", email_sync_option="ALL", enable_auto_reply=0
		)
		self.account.name = "Graph Account"
		self.receiver = GraphMailReceiver(self.account)
		self.receiver._client = self.client = Mock()
		self.messages = [{"id": "bad", "seen_status": "UNSEEN"}, {"id": "good", "seen_status": "UNSEEN"}]
		self.client.get_incoming_messages.return_value = (self.messages, "next-cursor")
		self.client.get_mime.return_value = b"MIME\xff\x00"
		self.db = self.enterContext(patch("frappe_msgraph_mail.receive.frappe.db", new=Mock()))
		self.db.get_value.return_value = None
		self.get_doc = self.enterContext(patch("frappe_msgraph_mail.receive.frappe.get_doc"))
		self.failure = self.get_doc.return_value
		self.inbound = self.enterContext(patch("frappe_msgraph_mail.receive.InboundMail"))
		self.mail = self.inbound.return_value
		self.mail.flags.is_new_communication = True

	def test_mime_error_is_stored_and_next_message_is_received(self):
		self.client.get_mime.side_effect = [GraphMailError("HTTP 404"), b"healthy"]

		self.receiver.receive()

		self.assertEqual(self.client.get_mime.call_args_list, [call("bad"), call("good")])
		self.inbound.assert_called_once_with(b"healthy", self.account, uid=-1, seen_status="UNSEEN")
		self.assert_failure_saved(mime=None)
		self.assertIn("HTTP 404", self.failure.reason)
		self.assert_cursor_advanced()

	def test_parser_error_does_not_block_next_message(self):
		self.inbound.side_effect = [ValueError("Invalid MIME"), self.mail]

		self.receiver.receive()

		self.assert_failure_saved(mime=b"MIME\xff\x00")
		self.mail.process.assert_called_once()
		self.assert_cursor_advanced()

	def test_processing_error_does_not_block_next_message(self):
		self.mail.process.side_effect = [ValueError("Invalid document"), Mock()]

		self.receiver.receive()

		self.assert_failure_saved(mime=b"MIME\xff\x00")
		self.assert_cursor_advanced()

	def test_notification_error_is_retained(self):
		self.mail.process.return_value.send_email.side_effect = ValueError("Notification failed")

		self.assertFalse(self.receiver.receive_message(self.messages[0]))

		self.db.rollback.assert_called_once()
		self.assert_failure_saved(mime=b"MIME\xff\x00")
		self.db.delete.assert_not_called()

	def test_failed_storage_does_not_advance_cursor(self):
		self.client.get_mime.side_effect = GraphMailError("HTTP 404")
		self.failure.save.side_effect = RuntimeError("Database unavailable")

		with self.assertRaisesRegex(RuntimeError, "Database unavailable"):
			self.receiver.receive()

		self.account.db_set.assert_not_called()
		self.db.commit.assert_not_called()

	def test_page_failure_does_not_advance_cursor(self):
		self.client.get_incoming_messages.side_effect = GraphMailError("HTTP 429")

		with self.assertRaises(GraphMailError):
			self.receiver.receive()

		self.account.db_set.assert_not_called()
		self.failure.save.assert_not_called()

	def test_seen_messages_are_filtered_before_downloading(self):
		self.account.email_sync_option = "UNSEEN"
		self.messages[0]["seen_status"] = "SEEN"

		self.receiver.receive()

		self.client.get_mime.assert_called_once_with("good")
		self.assert_cursor_advanced()

	def test_sent_email_in_inbox_is_skipped(self):
		self.mail.process.side_effect = [SentEmailInInboxError, Mock()]

		self.receiver.receive()

		self.failure.save.assert_not_called()
		self.db.rollback.assert_called_once()
		self.assert_cursor_advanced()

	def test_saved_mime_retry_needs_no_graph_connection(self):
		self.receiver._client = None
		with patch("frappe_msgraph_mail.receive.GraphMailClient") as client:
			self.assertTrue(self.receiver.receive_message(self.messages[0], b"saved MIME"))
			client.assert_not_called()

		self.inbound.assert_called_once_with(b"saved MIME", self.account, uid=-1, seen_status="UNSEEN")
		self.db.delete.assert_called_once()

	def test_duplicate_does_not_send_notifications_again(self):
		self.mail.flags.is_new_communication = False

		self.receiver.receive()

		self.mail.process.return_value.send_email.assert_not_called()
		self.account.send_auto_reply.assert_not_called()

	def test_auto_reply_and_notification_are_preserved(self):
		self.account.enable_auto_reply = 1

		self.receiver.receive_message(self.messages[0])

		self.account.send_auto_reply.assert_called_once_with(self.mail.process.return_value, self.mail)
		self.mail.process.return_value.send_email.assert_called_once_with(is_inbound_mail_communcation=True)

	def assert_failure_saved(self, mime):
		self.failure.save.assert_called_once_with(ignore_permissions=True)
		payload = json.loads(self.failure.raw)
		self.assertEqual(payload["seen_status"], "UNSEEN")
		self.assertEqual(base64.b64decode(payload["mime"]) if payload["mime"] is not None else None, mime)
		self.get_doc.assert_any_call(
			{
				"doctype": "Unhandled Email",
				"email_account": "Graph Account",
				"uid": "Microsoft Graph",
				"message_id": "bad",
			}
		)

	def assert_cursor_advanced(self):
		self.account.db_set.assert_called_once_with(
			"msgraph_incoming_cursor", "next-cursor", update_modified=False
		)
