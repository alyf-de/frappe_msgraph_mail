import base64
import json
from unittest.mock import MagicMock, Mock, call, patch

import frappe
from frappe.tests import UnitTestCase
from rq.timeouts import JobTimeoutException

from frappe_msgraph_mail.graph.client import GraphMailError
from frappe_msgraph_mail.graph.receive import RECEIVE_TIME_BUDGET, GraphMailReceiver, continue_receive


class TestGraphMailReceiver(UnitTestCase):
	def setUp(self):
		self.account = Mock(
			msgraph_incoming_cursor="old-cursor", email_sync_option="ALL", enable_auto_reply=0
		)
		self.account.name = "Graph Account"
		self.receiver = GraphMailReceiver(self.account)
		self.receiver._client = self.client = Mock()
		self.messages = [{"id": "bad", "seen_status": "UNSEEN"}, {"id": "good", "seen_status": "UNSEEN"}]
		self.client.get_incoming_messages.return_value = (self.messages, "next-cursor", False)
		self.client.get_mime.return_value = b"MIME\xff\x00"
		self.db = self.enterContext(patch("frappe_msgraph_mail.graph.receive.frappe.db", new=Mock()))
		self.cache = self.enterContext(
			patch("frappe_msgraph_mail.graph.receive.frappe.cache", new=MagicMock())
		)
		self.enqueue = self.enterContext(patch("frappe_msgraph_mail.graph.receive.frappe.enqueue"))
		self.db.get_value.return_value = None
		self.get_doc = self.enterContext(patch("frappe_msgraph_mail.graph.receive.frappe.get_doc"))
		self.failure = self.get_doc.return_value
		self.inbound = self.enterContext(patch("frappe_msgraph_mail.graph.receive.InboundMail"))
		self.mail = self.inbound.return_value
		self.mail.flags.is_new_communication = True
		self.log_error = self.enterContext(patch("frappe_msgraph_mail.graph.receive.frappe.log_error"))

	def test_mime_error_is_stored_and_next_message_is_received(self):
		self.client.get_mime.side_effect = [GraphMailError("HTTP 404", status_code=404), b"healthy"]

		self.receiver.receive()

		self.assertEqual(self.client.get_mime.call_args_list, [call("bad"), call("good")])
		self.inbound.assert_called_once_with(b"healthy", self.account, uid=-1, seen_status="UNSEEN")
		self.assert_failure_saved(mime=None)
		self.assertIn("HTTP 404", self.failure.reason)
		self.assert_cursor_advanced()

	def test_mailbox_error_on_download_does_not_advance_cursor(self):
		for status_code in [None, 401, 403, 429, 503]:
			with self.subTest(status_code=status_code):
				self.client.get_mime.reset_mock()
				self.client.get_mime.side_effect = GraphMailError("Graph failed", status_code=status_code)

				with self.assertRaises(GraphMailError):
					self.receiver.receive()

				self.client.get_mime.assert_called_once_with("bad")
				self.failure.save.assert_not_called()
				self.account.db_set.assert_not_called()

	def test_processing_error_does_not_block_next_message(self):
		self.mail.process.side_effect = [ValueError("Invalid document"), Mock()]

		self.receiver.receive()

		self.assert_failure_saved(mime=b"MIME\xff\x00")
		self.assert_cursor_advanced()
		self.log_error.assert_called_once()
		self.assertEqual(self.log_error.call_args.kwargs["reference_doctype"], "Unhandled Email")
		self.assertEqual(self.log_error.call_args.kwargs["reference_name"], self.failure.name)

	def test_auth_error_counts_towards_disabling_account(self):
		for status_code, counted in [(401, True), (403, True), (503, False)]:
			with self.subTest(status_code=status_code):
				self.account.handle_incoming_connect_error.reset_mock()
				self.client.get_incoming_messages.side_effect = GraphMailError(
					"Graph failed", status_code=status_code
				)

				with self.assertRaises(GraphMailError):
					self.receiver.receive()

				self.assertEqual(self.account.handle_incoming_connect_error.called, counted)

	def test_successful_receive_resets_failed_attempts(self):
		self.receiver.receive()

		self.account.set_failed_attempts_count.assert_called_once_with(0)

	def test_initial_sync_suppresses_auto_reply_and_forwarding(self):
		self.account.enable_auto_reply = 1
		with patch("frappe_msgraph_mail.graph.receive.InitialSyncMail") as initial_mail:
			self.receiver._process(b"historical", "UNSEEN", initial_sync=True)
		initial_mail.return_value.process.assert_called_once()
		initial_mail.return_value.process.return_value.send_email.assert_not_called()
		self.account.send_auto_reply.assert_not_called()

	def test_incremental_sync_keeps_auto_reply_and_forwarding(self):
		self.account.enable_auto_reply = 1
		self.receiver._process(b"new", "UNSEEN")
		communication = self.mail.process.return_value
		self.account.send_auto_reply.assert_called_once_with(communication, self.mail)
		communication.send_email.assert_called_once_with(is_inbound_mail_communcation=True)

	def test_initial_sync_failure_preserves_import_mode(self):
		self.client.get_mime.side_effect = GraphMailError("HTTP 404", status_code=404)
		self.receiver.receive_message({**self.messages[0], "initial_sync": True})
		self.assertTrue(json.loads(self.failure.raw)["initial_sync"])

	def test_failed_storage_does_not_advance_cursor(self):
		self.client.get_mime.side_effect = GraphMailError("HTTP 404", status_code=404)
		self.failure.save.side_effect = RuntimeError("Database unavailable")

		with self.assertRaisesRegex(RuntimeError, "Database unavailable"):
			self.receiver.receive()

		self.account.db_set.assert_not_called()
		self.db.commit.assert_called_once()

	def test_page_failure_does_not_advance_cursor(self):
		self.client.get_incoming_messages.side_effect = GraphMailError("HTTP 429")

		with self.assertRaises(GraphMailError):
			self.receiver.receive()

		self.account.db_set.assert_not_called()
		self.failure.save.assert_not_called()

	def test_concurrent_receive_skips_when_lock_not_acquired(self):
		self.cache.lock.return_value.acquire.return_value = False

		self.receiver.receive()

		self.client.get_incoming_messages.assert_not_called()
		self.enqueue.assert_not_called()

	def test_fetches_multiple_graph_pages_in_one_run(self):
		self.client.get_incoming_messages.side_effect = [
			([], "cursor-1", True),
			([], "cursor-2", False),
		]

		self.receiver.receive()

		self.assertEqual(self.client.get_incoming_messages.call_count, 2)
		self.account.db_set.assert_called_with("msgraph_incoming_cursor", "cursor-2", update_modified=False)

	def test_budget_saves_pending_and_queues_continuation(self):
		url = "https://graph.microsoft.com/v1.0/users/test/messages/delta?$deltatoken=end"
		cursor = json.dumps({"version": 1, "url": url})
		self.client.get_incoming_messages.return_value = (self.messages, cursor, False)
		with patch(
			"frappe_msgraph_mail.graph.receive.monotonic",
			side_effect=[0, RECEIVE_TIME_BUDGET, RECEIVE_TIME_BUDGET],
		):
			self.receiver.receive()

		self.client.get_mime.assert_called_once_with("bad")
		state = json.loads(self.account.db_set.call_args.args[1])
		self.assertEqual(state["pending"]["messages"], [self.messages[1]])
		self.enqueue.assert_called_once_with(
			continue_receive,
			queue="short",
			enqueue_after_commit=True,
			job_name="pull_from_email_account|Graph Account",
			email_account="Graph Account",
		)

	def test_worker_timeout_does_not_advance_cursor(self):
		self.client.get_mime.side_effect = JobTimeoutException("Worker timeout")

		with self.assertRaises(JobTimeoutException):
			self.receiver.receive()

		self.account.db_set.assert_not_called()
		self.failure.save.assert_not_called()

	def test_continuation_skips_disabled_or_non_graph_account(self):
		self.get_doc.return_value = self.account
		for enabled, transport in [(0, "Microsoft Graph"), (1, "IMAP")]:
			with self.subTest(enabled=enabled, transport=transport):
				self.account.enable_incoming = enabled
				self.account.get.return_value = transport
				continue_receive(self.account.name)

		self.cache.lock.assert_not_called()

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
