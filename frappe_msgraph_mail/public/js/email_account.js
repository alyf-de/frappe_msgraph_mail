frappe.ui.form.on("Email Account", {
    msgraph_transport(frm) {
        if (frm.doc.msgraph_transport === "Microsoft Graph") {
            frm.set_value("auth_method", "OAuth");
            frm.set_value("use_imap", 0);
        }
    },
});
