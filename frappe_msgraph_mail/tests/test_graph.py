import json
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import frappe
from frappe.tests import UnitTestCase

from frappe_msgraph_mail.graph.client import (
	INBOX_DELTA_URL_SUFFIX,
	PULL_BATCH_SIZE,
	GraphMailClient,
	GraphMailError,
)


class TestGraphMailClient(UnitTestCase):
	def setUp(self):
		self.account = Mock(email_id="sender@example.com", initial_sync_count="100", email_sync_option="ALL")
		self.account.get_access_token.return_value = "access-token"
		self.get = self.enterContext(patch("frappe_msgraph_mail.graph.client.requests.get"))

	def test_missing_token_is_an_auth_error(self):
		self.account.get_access_token.return_value = None

		with self.assertRaises(GraphMailError) as caught:
			GraphMailClient(self.account)

		self.assertEqual(caught.exception.status_code, 401)

	def test_too_large_email_fails_before_request(self):
		too_large = b"x" * (3 * 1024 * 1024 + 1)

		with patch("frappe_msgraph_mail.graph.client.requests.post") as post:
			with self.assertRaisesRegex(GraphMailError, "too large") as caught:
				GraphMailClient(self.account).send(too_large)

		post.assert_not_called()
		self.assertFalse(caught.exception.uncertain)

	def test_send_preserves_retry_after_for_queue_scheduling(self):
		for value, expected in (("120", 120), ("0", 1), ("-1", None), ("invalid", None), (None, None)):
			with self.subTest(value=value):
				response = Mock(status_code=429, headers={"Retry-After": value})
				with patch("frappe_msgraph_mail.graph.client.requests.post", return_value=response) as post:
					with self.assertRaises(GraphMailError) as caught:
						GraphMailClient(self.account).send(b"MIME")
				self.assertEqual(caught.exception.retry_after, expected)
				self.assertEqual(caught.exception.status_code, 429)
				self.assertFalse(caught.exception.uncertain)
				post.assert_called_once()

	def test_initial_limit_survives_pages_and_client_restarts(self):
		self.account.initial_sync_count = "2"
		base = "https://graph.microsoft.com/v1.0/users/test/messages/delta"
		pages = [
			{"@odata.nextLink": base + "?$skiptoken=1", "value": [{"id": "newest"}]},
			{"@odata.nextLink": base + "?$skiptoken=2", "value": [{"id": "second"}, {"id": "old"}]},
			{"@odata.deltaLink": base + "?$deltatoken=end", "value": [{"id": "oldest"}]},
			{
				"@odata.deltaLink": base + "?$deltatoken=new",
				"value": [
					{"id": "oldest"},
					{"id": "new", "receivedDateTime": "2099-01-01T00:00:00Z"},
				],
			},
		]
		self.get.side_effect = [self.response(page) for page in pages]
		cursor = None
		batches = []
		for _ in pages:
			messages, cursor, _ = GraphMailClient(self.account).get_incoming_messages(cursor)
			batches.append([message["id"] for message in messages])
		self.assertEqual(batches, [["newest"], ["second"], [], ["new"]])

	def test_initial_unseen_limit_ignores_read_deleted_and_duplicate_messages(self):
		self.account.initial_sync_count = "2"
		self.account.email_sync_option = "UNSEEN"
		base = "https://graph.microsoft.com/v1.0/users/test/messages/delta"
		pages = [
			{
				"@odata.nextLink": base + "?$skiptoken=1",
				"value": [
					{"id": "read", "isRead": True},
					{"id": "deleted", "@removed": {}},
					{"id": "one"},
				],
			},
			{
				"@odata.deltaLink": base + "?$deltatoken=end",
				"value": [
					{"id": "one"},
					{"id": "two"},
					{"id": "three"},
				],
			},
		]
		self.get.side_effect = [self.response(page) for page in pages]
		messages, cursor, _ = GraphMailClient(self.account).get_incoming_messages(None)
		more, _, _ = GraphMailClient(self.account).get_incoming_messages(cursor)
		self.assertEqual([message["id"] for message in messages + more], ["one", "two"])
		self.assertTrue(all(message["initial_sync"] for message in messages + more))

	def test_initial_incoming_sync_uses_inbox_delta(self):
		delta = Mock(ok=True)
		delta_link = (
			"https://graph.microsoft.com/v1.0/users/sender@example.com/"
			"mailFolders('inbox')/messages/delta?$deltatoken=cursor"
		)
		delta.json.return_value = {
			"@odata.deltaLink": delta_link,
			"value": [{"id": "message-id", "isRead": False, "receivedDateTime": "2020-01-01T00:00:00Z"}],
		}
		self.get.return_value = delta

		messages, cursor, has_more = GraphMailClient(self.account).get_incoming_messages(None)

		self.assertFalse(has_more)
		self.assertEqual(messages, [{"id": "message-id", "seen_status": "UNSEEN", "initial_sync": True}])
		state = json.loads(cursor)
		self.assertEqual(state["url"], delta_link)
		self.assertIn("received_after", state)
		self.assertNotIn("initial_sync", state)
		self.assertIn(INBOX_DELTA_URL_SUFFIX, self.get.call_args_list[0].args[0])
		query = parse_qs(urlparse(self.get.call_args_list[0].args[0]).query)
		self.assertEqual(query["$orderby"], ["receivedDateTime desc"])
		self.assertIn(
			f"odata.maxpagesize={PULL_BATCH_SIZE}", self.get.call_args_list[0].kwargs["headers"]["Prefer"]
		)

	def test_listing_includes_internet_message_id(self):
		delta = Mock(ok=True)
		delta.json.return_value = {
			"@odata.deltaLink": "https://graph.microsoft.com/v1.0/users/sender@example.com/messages/delta",
			"value": [
				{
					"id": "message-id",
					"isRead": True,
					"receivedDateTime": "2020-01-01T00:00:00Z",
					"internetMessageId": "<abc@example.com>",
				}
			],
		}
		self.get.return_value = delta
		cursor = json.dumps({"version": 1, "url": delta.json.return_value["@odata.deltaLink"]})

		messages, _cursor, _has_more = GraphMailClient(self.account).get_incoming_messages(cursor)

		self.assertEqual(messages[0]["internet_message_id"], "abc@example.com")
		messages, _cursor, _has_more = GraphMailClient(self.account).get_incoming_messages(None)
		query = parse_qs(urlparse(self.get.call_args.args[0]).query)
		self.assertIn("internetMessageId", query["$select"][0].split(","))

	def test_delta_item_without_received_date_is_kept(self):
		delta_link = "https://graph.microsoft.com/v1.0/users/sender@example.com/messages/delta"
		delta = Mock(ok=True)
		# Graph can leave out receivedDateTime, e.g. for an item that only changed
		delta.json.return_value = {"@odata.deltaLink": delta_link, "value": [{"id": "message-id"}]}
		self.get.return_value = delta
		cursor = json.dumps({"url": delta_link, "received_after": "2026-01-01T00:00:00+00:00"})

		messages, _cursor, _has_more = GraphMailClient(self.account).get_incoming_messages(cursor)

		self.assertEqual(messages, [{"id": "message-id", "seen_status": "UNSEEN"}])

	def test_next_link_means_more_pages(self):
		next_link = "https://graph.microsoft.com/v1.0/users/sender@example.com/messages/delta?$skiptoken=next"
		delta = Mock(ok=True)
		delta.json.return_value = {"@odata.nextLink": next_link, "value": []}
		self.get.return_value = delta

		messages, cursor, has_more = GraphMailClient(self.account).get_incoming_messages(None)

		self.assertEqual(messages, [])
		self.assertTrue(has_more)
		state = json.loads(cursor)
		self.assertEqual(state["url"], next_link)
		self.assertEqual(state["initial_sync"]["remaining"], 100)

	def test_empty_initial_limit_drains_metadata_without_importing_messages(self):
		self.account.initial_sync_count = "0"
		delta = Mock(ok=True)
		delta.json.return_value = {
			"@odata.deltaLink": "https://graph.microsoft.com/v1.0/users/test/messages/delta?$deltatoken=end",
			"value": [{"id": "historical", "receivedDateTime": "2020-01-01T00:00:00Z"}],
		}
		self.get.return_value = delta
		messages, cursor, has_more = GraphMailClient(self.account).get_incoming_messages(None)
		self.assertEqual(messages, [])
		self.assertFalse(has_more)
		self.assertNotIn("initial_sync", json.loads(cursor))

	def test_new_arrival_during_initial_sync_is_not_lost_after_limit(self):
		self.account.initial_sync_count = "1"
		base = "https://graph.microsoft.com/v1.0/users/test/messages/delta"
		self.get.side_effect = [
			self.response({"@odata.nextLink": base + "?$skiptoken=1", "value": [{"id": "historical"}]}),
			self.response(
				{
					"@odata.deltaLink": base + "?$deltatoken=end",
					"value": [
						{"id": "skipped"},
						{"id": "new", "receivedDateTime": "2099-01-01T00:00:00Z"},
					],
				}
			),
		]
		_, cursor, _ = GraphMailClient(self.account).get_incoming_messages(None)
		messages, _, has_more = GraphMailClient(self.account).get_incoming_messages(cursor)
		self.assertEqual(messages, [{"id": "new", "seen_status": "UNSEEN"}])
		self.assertFalse(has_more)

	def test_existing_cursor_keeps_incremental_behavior(self):
		url = "https://graph.microsoft.com/v1.0/users/test/messages/delta?$deltatoken=old"
		self.get.return_value = self.response({"@odata.deltaLink": url, "value": [{"id": "message"}]})
		messages, _, _ = GraphMailClient(self.account).get_incoming_messages(
			json.dumps({"version": 1, "url": url})
		)
		self.assertEqual(messages, [{"id": "message", "seen_status": "UNSEEN"}])

	def test_expired_cursor_restarts_delta_and_keeps_new_messages(self):
		expired = "https://graph.microsoft.com/v1.0/users/test/messages/delta?$deltatoken=expired"
		fresh = "https://graph.microsoft.com/v1.0/users/test/messages/delta?$deltatoken=fresh"
		self.get.side_effect = [
			Mock(ok=False, status_code=410, headers={}),
			self.response(
				{
					"@odata.deltaLink": fresh,
					"value": [
						{"id": "old", "receivedDateTime": "2020-01-01T00:00:00Z"},
						{"id": "missed", "receivedDateTime": "2026-06-01T00:00:00Z"},
					],
				}
			),
		]
		cursor = json.dumps({"version": 1, "url": expired, "received_after": "2026-01-01T00:00:00+00:00"})

		messages, cursor, has_more = GraphMailClient(self.account).get_incoming_messages(cursor)

		self.assertEqual(messages, [{"id": "missed", "seen_status": "UNSEEN"}])
		self.assertFalse(has_more)
		self.assertEqual(json.loads(cursor)["url"], fresh)
		self.assertIn(INBOX_DELTA_URL_SUFFIX, self.get.call_args_list[1].args[0])

	def test_expired_cursor_without_cutoff_does_not_import_the_inbox(self):
		url = "https://graph.microsoft.com/v1.0/users/test/messages/delta?$deltatoken=expired"
		self.get.side_effect = [
			Mock(ok=False, status_code=410, headers={}),
			self.response({"@odata.deltaLink": url, "value": [{"id": "old"}]}),
		]

		messages, cursor, _ = GraphMailClient(self.account).get_incoming_messages(
			json.dumps({"version": 1, "url": url})
		)

		self.assertEqual(messages, [])
		self.assertIn("received_after", json.loads(cursor))

	def test_rejects_a_cursor_outside_graph(self):
		with self.assertRaisesRegex(frappe.ValidationError, "unexpected"):
			GraphMailClient(self.account).get_incoming_messages(
				json.dumps({"version": 1, "url": "https://example.com/cursor"})
			)

		self.get.assert_not_called()

	def test_pending_page_resumes_without_requesting_next_page(self):
		state = {"version": 1, "url": "https://graph.microsoft.com/v1.0/users/test/messages/delta"}
		state["received_after"] = "2026-01-01T00:00:00+00:00"
		state["initial_sync"] = {"remaining": 0, "message_ids": ["remaining"], "unseen_only": False}
		pending = [{"id": "remaining", "seen_status": "UNSEEN", "initial_sync": True}]
		for has_more in (True, False):
			with self.subTest(has_more=has_more):
				cursor = json.dumps({**state, "pending": {"messages": pending, "has_more": has_more}})
				messages, next_cursor, more = GraphMailClient(self.account).get_incoming_messages(cursor)
				self.assertEqual(messages, pending)
				self.assertEqual(json.loads(next_cursor), state)
				self.assertEqual(more, has_more)
		self.get.assert_not_called()

	def test_listing_does_not_download_mime(self):
		delta = Mock(ok=True)
		delta.json.return_value = {
			"@odata.deltaLink": "https://graph.microsoft.com/v1.0/users/sender@example.com/messages/delta",
			"value": [
				{"id": "deleted", "receivedDateTime": "2020-01-01T00:00:00Z"},
				{"id": "healthy", "receivedDateTime": "2020-01-01T00:00:00Z"},
			],
		}
		self.get.side_effect = [delta, Mock(ok=False, status_code=404)]

		messages, cursor, has_more = GraphMailClient(self.account).get_incoming_messages(None)

		self.assertEqual([message["id"] for message in messages], ["deleted", "healthy"])
		self.assertTrue(cursor)
		self.assertFalse(has_more)
		self.get.assert_called_once()

	def response(self, page):
		for item in page["value"]:
			item.setdefault("receivedDateTime", "2020-01-01T00:00:00Z")
		return Mock(ok=True, json=Mock(return_value=page))
