import json
from unittest.mock import Mock, patch

import frappe
from frappe.tests import UnitTestCase

from frappe_msgraph_mail.graph import GraphMailClient, INBOX_DELTA_URL_SUFFIX, PULL_BATCH_SIZE


class TestGraphMailClient(UnitTestCase):
	def setUp(self):
		self.account = Mock(email_id="sender@example.com")
		self.account.get_access_token.return_value = "access-token"
		self.get = self.enterContext(patch("frappe_msgraph_mail.graph.requests.get"))

	def test_initial_incoming_sync_uses_inbox_delta(self):
		delta = Mock(ok=True)
		delta_link = (
			"https://graph.microsoft.com/v1.0/users/sender@example.com/"
			"mailFolders('inbox')/messages/delta?$deltatoken=cursor"
		)
		delta.json.return_value = {
			"@odata.deltaLink": delta_link,
			"value": [{"id": "message-id", "isRead": False}],
		}
		mime = Mock(ok=True, content=b"From: sender@example.com\n\nHello")
		self.get.side_effect = [delta, mime]

		messages, cursor = GraphMailClient(self.account).get_incoming_messages(None)

		self.assertEqual(messages, [{"raw_message": mime.content, "seen_status": "UNSEEN"}])
		self.assertEqual(json.loads(cursor), {"version": 1, "url": delta_link})
		self.assertIn(INBOX_DELTA_URL_SUFFIX, self.get.call_args_list[0].args[0])
		self.assertIn(f"odata.maxpagesize={PULL_BATCH_SIZE}", self.get.call_args_list[0].kwargs["headers"]["Prefer"])

	def test_rejects_a_cursor_outside_graph(self):
		with self.assertRaisesRegex(frappe.ValidationError, "unexpected"):
			GraphMailClient(self.account).get_incoming_messages(
				json.dumps({"version": 1, "url": "https://example.com/cursor"})
			)

		self.get.assert_not_called()
