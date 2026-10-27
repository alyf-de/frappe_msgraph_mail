from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.customize_form.customize_form import docfield_properties
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

from frappe_msgraph_mail.custom_fields import get_custom_fields
from frappe_msgraph_mail.property_setters import get_property_setters

# uninstall-app deletes customizations that belong to the app's module.
MODULE = "Frappe Msgraph Mail"


def after_install():
	make_custom_fields()
	make_property_setters()


def make_custom_fields():
	custom_fields = {
		doctype: [{**field, "module": MODULE} for field in fields]
		for doctype, fields in get_custom_fields().items()
	}
	create_custom_fields(custom_fields)


def make_property_setters():
	for doctype, property_setters in get_property_setters().items():
		for fieldname, property_name, value in property_setters:
			property_setter = make_property_setter(
				doctype=doctype,
				fieldname=fieldname,
				property=property_name,
				value=value,
				property_type=docfield_properties[property_name],
			)
			property_setter.db_set("module", MODULE)
