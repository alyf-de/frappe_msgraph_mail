frappe.ui.form.on("Email Account", {
	refresh(frm) {
		set_sync_description(frm);
	},
	msgraph_transport(frm) {
		if (frm.doc.msgraph_transport === "Microsoft Graph") {
			frm.set_value("auth_method", "OAuth");
			frm.set_value("use_imap", 0);
		}
		set_sync_description(frm);
	},
});

function set_sync_description(frm) {
	frm.set_df_property(
		"initial_sync_count",
		"description",
		frm.doc.msgraph_transport === "Microsoft Graph"
			? __(
					"Import up to this many recent emails on first sync (unread only for UNSEEN). Historical emails do not trigger auto-replies, forwarding, or Append To. New arrivals use the normal account settings."
			  )
			: __("Total number of emails to sync in initial sync process")
	);
}
