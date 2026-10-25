frappe.ui.form.on("Email Account", {
    msgraph_transport(frm) {
        if (frm.doc.msgraph_transport === "Microsoft Graph") {
            frm.set_value("auth_method", "OAuth");
        }
    },

    refresh(frm) {
        frm.remove_custom_button(__("Send Graph Test Email"));

        if (
            frm.is_new() ||
            !frm.doc.enable_outgoing ||
            frm.doc.msgraph_transport !== "Microsoft Graph" ||
            !frm.doc.connected_app ||
            !frappe.user.has_role("System Manager")
        ) {
            return;
        }

        frm.add_custom_button(__("Send Graph Test Email"), () => {
            if (frm.is_dirty()) {
                frappe.msgprint(__("Save the Email Account before sending a test email."));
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
                    const button = dialog.get_primary_btn();
                    button.prop("disabled", true);

                    try {
                        await frm.call({
                            method: "send_graph_test_email",
                            args: values,
                            freeze: true,
                            freeze_message: __("Sending Graph test email..."),
                        });

                        dialog.hide();
                        frappe.msgprint(
                            __("Graph send request completed. Check the recipient mailbox.")
                        );
                    } finally {
                        button.prop("disabled", false);
                    }
                },
            });

            dialog.show();
        });
    },
});