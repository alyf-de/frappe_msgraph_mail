def get_custom_fields():
	return {
		"Email Account": [
			{
				"fieldname": "msgraph_transport",
				"label": "Mail Transport",
				"fieldtype": "Select",
				"options": "SMTP\nMicrosoft Graph",
				"default": "SMTP",
				"insert_after": "enable_outgoing",
				"depends_on": "eval:doc.enable_outgoing || doc.enable_incoming",
			},
			{
				"fieldname": "msgraph_incoming_cursor",
				"label": "Graph Incoming Sync Cursor",
				"fieldtype": "Long Text",
				"insert_after": "last_received_at",
				"hidden": 1,
				"read_only": 1,
				"no_copy": 1,
			},
		],
		"Email Queue": [
			{
				"fieldname": "show_as_bcc",
				"label": "Show as Bcc",
				"fieldtype": "Small Text",
				"insert_after": "show_as_cc",
				"hidden": 1,
				"read_only": 1,
			},
			{
				"fieldname": "msgraph_delivery_uncertain",
				"label": "Graph Delivery Uncertain",
				"fieldtype": "Check",
				"default": "0",
				"insert_after": "error",
				"depends_on": "msgraph_delivery_uncertain",
				"description": "Check Sent Items before using Retry Sending. Retry Sending clears this field.",
			},
		],
	}
