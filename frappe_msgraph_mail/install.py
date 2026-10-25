from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.customize_form.customize_form import (
	docfield_properties,
	doctype_properties,
)
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

from frappe_msgraph_mail.custom_fields import get_custom_fields
from frappe_msgraph_mail.property_setters import get_property_setters


def after_install():
	make_custom_fields()
	make_property_setters()


def make_custom_fields():
	create_custom_fields(get_custom_fields())


def make_property_setters():
	for doctypes, property_setters in get_property_setters().items():
		if isinstance(doctypes, str):
			doctypes = (doctypes,)

		for doctype in doctypes:
			for fieldname, property_name, value in property_setters:
				for_doctype = not fieldname
				properties = doctype_properties if for_doctype else docfield_properties

				make_property_setter(
					doctype=doctype,
					fieldname=fieldname,
					property=property_name,
					value=value,
					property_type=properties[property_name],
					for_doctype=for_doctype,
				)
