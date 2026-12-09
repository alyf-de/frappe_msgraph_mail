"""Graph mail through the entry points Frappe itself uses: form save, email queue scheduler, pull scheduler.

Only the HTTP calls to Microsoft are mocked. These tests should fail when a Frappe update changes
how core calls into the Email Account or Email Queue overrides.
"""

import base64
from email import message_from_bytes
from unittest.mock import Mock, patch

import frappe
from frappe.email.doctype.email_account.email_account import pull
from frappe.email.queue import flush, get_queue
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

GRAPH_MAILBOX_URL = "https://graph.microsoft.com/v1.0/users/graph-core%40example.invalid"


class TestFrappeEntryPoints(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		# Core caches outgoing accounts per process; deleting an account does not clear it.
		frappe.local.outgoing_email_account = {}
		self.addCleanup(self.cleanup_records)
		self.connected_app = frappe.get_doc(
			{"doctype": "Connected App", "provider_name": "Graph " + frappe.generate_hash(length=10)}
		).insert()
		# A valid cached token lets core's real OAuth lookup run without a refresh request.
		frappe.get_doc(
			{
				"doctype": "Token Cache",
				"connected_app": self.connected_app.name,
				"user": "Administrator",
				"access_token": "access-token",
				"token_type": "Bearer",
				"expires_in": 3600,
			}
		).insert()
		self.account = frappe.get_doc(
			{
				"doctype": "Email Account",
				"email_account_name": "Graph Core " + frappe.generate_hash(length=10),
				"email_id": "graph-core@example.invalid",
				"msgraph_transport": "Microsoft Graph",
				"auth_method": "OAuth",
				"connected_app": self.connected_app.name,
				"connected_user": "Administrator",
				"enable_incoming": 1,
				"enable_outgoing": 1,
			}
		)
		save_like_a_user(self.account)
		frappe.db.commit()

	def test_graph_account_saves_without_imap_or_smtp_connection(self):
		# setUp already inserted it; an update runs core's connection checks again.
		self.account.reload()
		save_like_a_user(self.account)

		self.assertEqual(self.account.use_imap, 0)
		self.assertEqual(self.account.auth_method, "OAuth")

	def test_sendmail_is_delivered_through_graph_by_the_scheduler(self):
		frappe.sendmail(
			recipients=["to@example.invalid"],
			cc=["cc@example.invalid"],
			sender=self.account.email_id,
			subject="Graph core send",
			message="Hello",
		)
		queue_name = frappe.db.get_value("Email Queue", {"email_account": self.account.name})
		# flush() skips emails younger than its undo window.
		frappe.db.set_value(
			"Email Queue",
			queue_name,
			"creation",
			add_to_date(now_datetime(), minutes=-1),
			update_modified=False,
		)
		frappe.db.commit()

		frappe.flags.testing_email = True
		self.addCleanup(frappe.flags.pop, "testing_email", None)

		def get_only_this_queue():
			# Keep core's selection, but ignore leftover emails of other accounts on a developer site.
			return [row for row in get_queue() if row.name == queue_name]

		with (
			patch("frappe.are_emails_muted", return_value=False),
			patch("frappe.email.queue.get_queue", side_effect=get_only_this_queue),
			patch(
				"frappe_msgraph_mail.graph.client.requests.post", return_value=Mock(status_code=202)
			) as post,
		):
			flush()

		self.assertEqual(frappe.db.get_value("Email Queue", queue_name, "status"), "Sent")
		# Like core's SMTP path without expose_recipients="header": one email per recipient.
		self.assertEqual(post.call_count, 2)
		for call in post.call_args_list:
			self.assertEqual(call.args[0], f"{GRAPH_MAILBOX_URL}/sendMail")
			# Proves core's OAuth lookup through Connected App and Token Cache still works.
			self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer access-token")

		first, second = (
			message_from_bytes(base64.b64decode(call.kwargs["data"])) for call in post.call_args_list
		)
		self.assertEqual(first["Subject"], "Graph core send")
		self.assertEqual({first["To"], second["To"]}, {"to@example.invalid", None})
		self.assertEqual({first["Cc"], second["Cc"]}, {None, "cc@example.invalid"})

	def test_scheduler_pull_creates_communication(self):
		with patch("frappe.email.doctype.email_account.email_account.enqueue") as enqueue:
			pull()

		jobs = [job for job in enqueue.call_args_list if job.kwargs["email_account"] == self.account.name]
		self.assertEqual(len(jobs), 1)

		with patch("frappe_msgraph_mail.graph.client.requests.get", side_effect=graph_inbox_response):
			# Run the enqueued job the way the worker would.
			jobs[0].args[0](email_account=self.account.name)

		communication = frappe.get_doc("Communication", {"email_account": self.account.name})
		self.assertEqual(communication.subject, "Hello Graph")
		self.assertEqual(communication.sent_or_received, "Received")
		self.assertEqual(communication.message_id, "graph-core-1@example.invalid")

	def cleanup_records(self):
		frappe.db.rollback()
		for doctype in ("Communication", "Email Queue", "Unhandled Email"):
			for name in frappe.get_all(doctype, {"email_account": self.account.name}, pluck="name"):
				frappe.delete_doc(doctype, name, force=True)
		if self.account.name:
			frappe.delete_doc("Email Account", self.account.name, force=True)
		for name in frappe.get_all("Token Cache", {"connected_app": self.connected_app.name}, pluck="name"):
			frappe.delete_doc("Token Cache", name, force=True)
		frappe.delete_doc("Connected App", self.connected_app.name, force=True)
		frappe.db.commit()
		frappe.local.outgoing_email_account = {}


def save_like_a_user(account):
	# Email Account.validate() skips its IMAP/SMTP connection checks in tests.
	with patch("frappe.in_test", False):
		account.save()


def graph_inbox_response(url, **_kwargs):
	if url.endswith("/$value"):
		return Mock(
			ok=True,
			content=(
				b"From: sender@example.invalid\r\n"
				b"To: graph-core@example.invalid\r\n"
				b"Subject: Hello Graph\r\n"
				b"Message-ID: <graph-core-1@example.invalid>\r\n"
				b"Date: Mon, 07 Dec 2026 10:00:00 +0000\r\n"
				b"\r\n"
				b"Body\r\n"
			),
		)

	page = {
		"value": [
			{
				"id": "graph-core-1",
				"isRead": False,
				"receivedDateTime": "2026-12-07T10:00:00Z",
				"internetMessageId": "<graph-core-1@example.invalid>",
			}
		],
		"@odata.deltaLink": f"{GRAPH_MAILBOX_URL}/mailFolders/inbox/messages/delta?$deltatoken=next",
	}
	return Mock(ok=True, json=Mock(return_value=page))
