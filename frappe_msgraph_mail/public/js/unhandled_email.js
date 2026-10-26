frappe.ui.form.on("Unhandled Email", {
	refresh(frm) {
		if (!frm.is_new() && frm.doc.uid === "Microsoft Graph") {
			frm.add_custom_button(__("Retry Email"), async () => {
				const result = await frm.call({ method: "retry_msgraph_email", freeze: true });
				if (result.message) {
					frappe.show_alert({
						message: __("Email processed successfully."),
						indicator: "green",
					});
					frappe.set_route("List", "Unhandled Email");
				} else {
					await frm.reload_doc();
					frappe.msgprint(__("Retry failed. See Reason for details."));
				}
			});
		}
	},
});
