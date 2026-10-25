def get_custom_fields():
	return {
		"Email Account": [
			{
				"fieldname": "msgraph_transport",
				"label": "Outgoing Transport",
				"fieldtype": "Select",
				"options": "SMTP\nMicrosoft Graph",
				"default": "SMTP",
				"insert_after": "enable_outgoing",
				"depends_on": "enable_outgoing",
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
				"description": "Check Sent Items before clearing this field and retrying the email.",
			},
		],
	}
