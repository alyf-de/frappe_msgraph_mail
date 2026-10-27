import base64
import json
from unittest.mock import Mock, patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from frappe_msgraph_mail.graph.client import GraphMailError
from frappe_msgraph_mail.graph.receive import UNHANDLED_GRAPH_UID, GraphMailReceiver


class TestUnhandledGraphEmail(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.account = frappe.get_doc(
			{
				"doctype": "Email Account",
				"email_account_name": "Graph Retry " + frappe.generate_hash(length=10),
				"email_id": "graph-retry@example.invalid",
				"enable_incoming": 0,
				"enable_outgoing": 0,
			}
		).insert()
		self.account.db_set({"enable_incoming": 1, "msgraph_transport": "Microsoft Graph"})
		frappe.db.commit()
		self.addCleanup(self.cleanup_records)
		self.receiver = GraphMailReceiver(self.account)
		self.receiver._client = self.client = Mock()
		self.message = {"id": "graph-id/" + "a" * 200, "seen_status": "UNSEEN"}

	def test_download_failure_is_durable_and_next_page_can_be_received(self):
		self.client.get_incoming_messages.return_value = (
			[self.message, {"id": "healthy", "seen_status": "UNSEEN"}],
			"next-page",
			False,
		)
		self.client.get_mime.side_effect = [GraphMailError("HTTP 404", status_code=404), self.mime("healthy")]
		with patch("frappe_msgraph_mail.graph.receive.GraphMailClient", return_value=self.client):
			self.account.receive()
		frappe.db.commit()
		frappe.db.rollback()

		failure = self.get_failure()
		self.assertEqual(failure.message_id, self.message["id"])
		self.assertIsNone(json.loads(failure.raw)["mime"])
		self.assertEqual(frappe.db.count("Communication", {"email_account": self.account.name}), 1)
		self.assertEqual(self.account.reload().msgraph_incoming_cursor, "next-page")

		self.client.get_incoming_messages.return_value = ([], "delta-page", False)
		self.receiver.receive()
		self.client.get_incoming_messages.assert_called_with("next-page")
		self.assertEqual(self.account.reload().msgraph_incoming_cursor, "delta-page")

	def test_processing_rollback_and_retry_from_saved_mime(self):
		raw = self.mime("processing")
		self.client.get_mime.return_value = raw
		with patch.object(self.receiver, "_process", side_effect=self.process_then_fail):
			self.assertFalse(self.receiver.receive_message(self.message))
		frappe.db.commit()

		self.assertEqual(frappe.db.count("Communication", {"email_account": self.account.name}), 0)
		failure = self.get_failure()
		self.assertEqual(base64.b64decode(json.loads(failure.raw)["mime"]), raw)
		with patch("frappe_msgraph_mail.graph.receive.GraphMailClient") as client:
			self.assertTrue(failure.retry_msgraph_email())
			client.assert_not_called()

		self.assertFalse(frappe.db.exists("Unhandled Email", failure.name))
		self.assertEqual(frappe.db.count("Communication", {"email_account": self.account.name}), 1)

	def test_receive_uses_cursor_committed_after_account_was_loaded(self):
		with self.primary_connection():
			self.account.reload()
		with self.secondary_connection():
			frappe.db.set_value("Email Account", self.account.name, "msgraph_incoming_cursor", "newer-cursor")
			frappe.db.commit()
		self.client.get_incoming_messages.return_value = ([], "delta-page", False)

		with self.primary_connection():
			self.receiver.receive()

		self.client.get_incoming_messages.assert_called_once_with("newer-cursor")

	def test_download_retry_keeps_failure_until_success(self):
		self.client.get_mime.side_effect = GraphMailError("HTTP 404", status_code=404)
		self.assertFalse(self.receiver.receive_message(self.message))
		frappe.db.commit()
		failure = self.get_failure()

		with patch("frappe_msgraph_mail.graph.receive.GraphMailClient", return_value=self.client):
			self.assertFalse(failure.retry_msgraph_email())
			frappe.db.commit()
			self.assertEqual(frappe.db.count("Unhandled Email", {"email_account": self.account.name}), 1)
			self.client.get_mime.side_effect = None
			self.client.get_mime.return_value = self.mime("retry")
			# Ignore browser-supplied changes when the document RPC is called.
			failure.message_id = "forged-id"
			self.assertTrue(failure.retry_msgraph_email())

		self.client.get_mime.assert_called_with(self.message["id"])
		self.assertFalse(frappe.db.exists("Unhandled Email", failure.name))

	def test_retry_requires_permissions(self):
		self.receiver._store_failure(self.message, self.mime("permission"), "failed")
		failure = self.get_failure()
		with self.set_user("Guest"), patch("frappe_msgraph_mail.graph.receive.GraphMailClient") as client:
			with self.assertRaises(frappe.PermissionError):
				failure.retry_msgraph_email()
			client.assert_not_called()

	def test_initial_sync_retry_does_not_create_append_to_or_send_email(self):
		self.account.db_set({"append_to": "Issue", "enable_auto_reply": 1})
		message = {**self.message, "initial_sync": True}
		self.receiver._store_failure(message, self.mime("initial-retry"), "failed")
		failure = self.get_failure()
		with (
			patch("frappe_msgraph_mail.graph.receive.GraphMailClient") as client,
			patch("frappe.email.doctype.email_account.email_account.EmailAccount.send_auto_reply") as reply,
			patch("frappe.core.doctype.communication.communication.Communication.send_email") as send,
			patch("frappe.email.receive.InboundMail._create_reference_document") as create_reference,
		):
			self.assertTrue(failure.retry_msgraph_email())
			client.assert_not_called()
			reply.assert_not_called()
			send.assert_not_called()
			create_reference.assert_not_called()
		communication = frappe.get_doc("Communication", {"email_account": self.account.name})
		self.assertFalse(communication.reference_doctype)
		self.assertFalse(communication.reference_name)
		self.assertTrue(communication.unread_notification_sent)

	def test_later_download_error_preserves_saved_mime(self):
		raw = b"MIME\xff\x00"
		self.receiver._store_failure(self.message, raw, "processing failed")
		frappe.db.commit()
		self.client.get_mime.side_effect = GraphMailError("HTTP 404", status_code=404)

		self.assertFalse(self.receiver.receive_message(self.message))

		failure = self.get_failure()
		self.assertEqual(base64.b64decode(json.loads(failure.raw)["mime"]), raw)
		self.assertEqual(frappe.db.count("Unhandled Email", {"email_account": self.account.name}), 1)

	def test_changed_message_is_not_downloaded_again(self):
		message = {**self.message, "internet_message_id": f"known-{self.account.name}@example.invalid"}
		self.client.get_mime.return_value = self.mime("known")
		self.client.get_incoming_messages.return_value = ([message], "first-page", False)
		self.receiver.receive()

		# Delta reports the unread message again after it was flagged in Outlook.
		self.client.get_incoming_messages.return_value = ([message], "second-page", False)
		self.receiver.receive()

		self.client.get_mime.assert_called_once_with(message["id"])
		self.assertEqual(frappe.db.count("Communication", {"email_account": self.account.name}), 1)
		self.assertEqual(self.account.reload().msgraph_incoming_cursor, "second-page")

	def test_graph_failures_survive_log_cleanup(self):
		self.receiver._store_failure(self.message, b"MIME\xff\x00", "failed")
		failure = self.get_failure()
		ordinary = frappe.get_doc({"doctype": "Unhandled Email", "uid": "123"}).insert()
		for record in (failure, ordinary):
			record.db_set("creation", add_days(nowdate(), -60))

		failure.clear_old_logs()

		self.assertTrue(frappe.db.exists("Unhandled Email", failure.name))
		self.assertFalse(frappe.db.exists("Unhandled Email", ordinary.name))

	def process_then_fail(self, raw, seen_status, initial_sync=False):
		GraphMailReceiver(self.account)._process(raw, seen_status, initial_sync=initial_sync)
		raise ValueError("Processing failed after insert")

	def mime(self, message_id):
		return (
			f"From: sender@example.invalid\r\nTo: {self.account.email_id}\r\n"
			f"Message-ID: <{message_id}-{self.account.name}@example.invalid>\r\n"
			"Subject: Graph retry regression\r\n\r\nHello\r\n"
		).encode()

	def get_failure(self):
		name = frappe.db.get_value("Unhandled Email", {"email_account": self.account.name})
		return frappe.get_doc("Unhandled Email", name)

	def cleanup_records(self):
		frappe.db.rollback()
		frappe.db.delete("Unhandled Email", {"email_account": self.account.name})
		frappe.db.delete("Communication", {"email_account": self.account.name})
		frappe.delete_doc("Email Account", self.account.name, force=True)
		frappe.db.commit()
