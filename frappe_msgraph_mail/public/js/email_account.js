frappe.ui.form.on("Email Account", {
	refresh(frm) {
		if (
			frm.is_new() ||
			frm.doc.auth_method !== "OAuth" ||
			!frm.doc.connected_app ||
			!frappe.user.has_role("System Manager")
		) {
			return;
		}

		frm.add_custom_button(__("Send Graph Test Email"), () => {
			if (frm.is_dirty()) {
				frappe.msgprint(__("Save the Email Account before sending a Graph test email."));
				return;
			}

			const dialog = new frappe.ui.Dialog({
				title: __("Send Graph Test Email"),
				fields: [
					{
						fieldname: "recipient",
						fieldtype: "Data",
						options: "Email",
						label: __("Recipient"),
						reqd: 1,
					},
					{
						fieldname: "subject",
						fieldtype: "Data",
						label: __("Subject"),
						default: "Microsoft Graph Test",
						reqd: 1,
					},
					{
						fieldname: "message",
						fieldtype: "Small Text",
						label: __("Message"),
						default: "Test email from Frappe via Microsoft Graph.",
						reqd: 1,
					},
				],
				primary_action_label: __("Send"),
				async primary_action(values) {
					dialog.get_primary_btn().prop("disabled", true);
					try {
						await frm.call({
							doc: frm.doc,
							method: "send_graph_test_email",
							args: values,
							freeze: true,
							freeze_message: __("Sending Graph test email..."),
						});
						dialog.hide();
						frappe.msgprint(
							__("Microsoft Graph accepted the email. Check the recipient mailbox.")
						);
					} finally {
						dialog.get_primary_btn().prop("disabled", false);
					}
				},
			});
			dialog.show();
		});
	},
});
