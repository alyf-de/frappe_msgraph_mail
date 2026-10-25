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
		]
	}
