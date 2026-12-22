from src.utils.tool_annotations import tool_annotations

from mcp.types import Tool
from servers.peakflo.schemas.configuration import configuration_schemas
from servers.peakflo.schemas.vendor import create_vendor_schema, update_vendor_schema
from servers.peakflo.schemas.customer import (
    add_customer_attachment_schema,
    create_customer_schema,
    update_customer_schema,
)
from servers.peakflo.schemas.utility import (
    soa_email_input_schema,
    send_message_input_schema,
    create_task_input_schema,
    add_action_log_input_schema,
    run_bill_po_matching_input_schema,
    create_collection_workflow_action_input_schema,
    delete_collection_workflow_input_schema,
    delete_collection_workflow_action_input_schema,
    get_collection_workflow_action_input_schema,
    update_collection_workflow_input_schema,
    update_collection_workflow_action_input_schema,
    list_collection_workflows_input_schema,
    get_collection_workflow_input_schema,
    list_whatsapp_templates_input_schema,
    assign_customer_to_workflow_input_schema,
    create_collection_workflow_input_schema,
    list_unliquidated_cash_advances_input_schema,
    create_cash_advance_payment_input_schema,
    add_travel_request_timeline_note_input_schema,
)
from servers.peakflo.schemas.invoice import (
    create_invoice_schema,
    update_invoice_schema,
    raise_invoice_dispute_schema,
    add_invoice_attachment_schema,
)
from servers.peakflo.schemas.purchase_order import (
    update_purchase_order_schema,
    add_purchase_order_attachment_schema,
)
from servers.peakflo.schemas.bill import (
    add_bill_attachment_schema,
    add_expense_report_attachment_schema,
    add_bill_payment_attachment_schema,
    add_purchase_quote_attachment_schema,
    update_bill_attachment_validation_schema,
    update_ap_attachment_validation_schema,
)

configuration_descriptions = {
    "list_approval_policies": "List this tenant's AP approval policies before editing one.",
    "get_approval_policy": "Read one AP approval policy by ID.",
    "create_approval_policy": "Create an AP approval policy. Supply its complete API payload, including all ranges and levels.",
    "update_approval_policy": "Replace an AP approval policy by ID. Read it first and supply all ranges and levels to keep.",
    "delete_approval_policy": "Delete an AP approval policy by ID.",
    "list_rules": "List Rules Engine rules for this tenant. Optionally filter by objectType.",
    "get_rule": "Read one Rules Engine rule by ID.",
    "create_rule": "Create a Rules Engine rule. Supply displayName, objectType, rank, isActive, and conditions/actions in rule.",
    "update_rule": "Replace a Rules Engine rule by ID. Read it first and supply its full definition.",
    "delete_rule": "Delete a Rules Engine rule. Approval rules are archived and cannot be deleted while in use.",
    "list_custom_fields": "List this tenant's AP custom field definitions with optional page and limit.",
    "create_custom_field": "Create an AP custom field definition. Supply its full API payload.",
    "update_custom_field": "Update an AP custom field definition by ID. Supply its full API payload.",
    "delete_custom_field": "Delete an AP custom field definition by ID.",
    "invite_user": "Queue a Peakflo user invite for this tenant. Requires email and displayName. The tenant's skipUserInvite setting controls whether the invite email is sent.",
    "list_chart_of_accounts": "Search this tenant's chart of accounts with optional search, page, and limit.",
    "get_chart_of_account": "Read one chart of account entry by ID.",
    "create_chart_of_account": "Create a chart of account entry. Account needs name, code, type, and paymentAllowed.",
    "update_chart_of_account": "Update a Settings-created chart of account entry by ID. Supply all four account fields.",
    "delete_chart_of_account": "Delete a Settings-created chart of account entry by ID.",
    "list_role_permissions": "List permission keys that the role API accepts. Read this before changing permissions.",
    "list_roles": "List roles for the authenticated tenant.",
    "get_role": "Read one tenant role and its permission flags by ID.",
    "create_role": "Create a tenant role with name, description, and optional permission flags.",
    "update_role": "Patch a tenant role's name, description, or permission flags. True grants; false revokes.",
    "delete_role": "Delete an unassigned non-system tenant role that is not the default user role.",
}
configuration_annotations = {
    "list_approval_policies": tool_annotations("read_only"),
    "get_approval_policy": tool_annotations("read_only"),
    "create_approval_policy": tool_annotations("additive"),
    "update_approval_policy": tool_annotations("destructive"),
    "delete_approval_policy": tool_annotations("destructive"),
    "list_rules": tool_annotations("read_only"),
    "get_rule": tool_annotations("read_only"),
    "create_rule": tool_annotations("additive"),
    "update_rule": tool_annotations("destructive"),
    "delete_rule": tool_annotations("destructive"),
    "list_custom_fields": tool_annotations("read_only"),
    "create_custom_field": tool_annotations("additive"),
    "update_custom_field": tool_annotations("destructive"),
    "delete_custom_field": tool_annotations("destructive"),
    "invite_user": tool_annotations("additive"),
    "list_chart_of_accounts": tool_annotations("read_only"),
    "get_chart_of_account": tool_annotations("read_only"),
    "create_chart_of_account": tool_annotations("additive"),
    "update_chart_of_account": tool_annotations("destructive"),
    "delete_chart_of_account": tool_annotations("destructive"),
    "list_role_permissions": tool_annotations("read_only"),
    "list_roles": tool_annotations("read_only"),
    "get_role": tool_annotations("read_only"),
    "create_role": tool_annotations("additive"),
    "update_role": tool_annotations("destructive"),
    "delete_role": tool_annotations("destructive"),
}

configuration_tools = [
    Tool(
        annotations=configuration_annotations[name],
        name=name,
        description=configuration_descriptions[name],
        inputSchema=input_schema,
    )
    for name, input_schema in configuration_schemas.items()
]

vendor_tools = [
    Tool(
        annotations=tool_annotations("read_only"),
        name="read_vendor",
        description="Fetch vendor details by external ID from Peakflo API",
        inputSchema={
            "type": "object",
            "properties": {
                "externalId": {
                    "type": "string",
                    "description": "External ID of the vendor to fetch",
                },
                "tenantId": {
                    "type": "string",
                    "description": "Tenant ID",
                },
            },
            "required": ["externalId", "tenantId"],
        },
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="create_vendor",
        description="Create a new vendor in Peakflo with comprehensive details including company information, addresses, contacts, bank details, and custom fields",
        inputSchema=create_vendor_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_vendor",
        description="Update an existing vendor in Peakflo. Supports updating company information, addresses, contacts, bank details, custom fields, VAT settings, payment terms, and more. Only provided fields will be updated.",
        inputSchema=update_vendor_schema,
    ),
]


customer_tools = [
    Tool(
        annotations=tool_annotations("additive"),
        name="create_customer",
        description=(
            "Create a new customer in Peakflo with company information, status, "
            "currency, contacts, addresses, payment terms, and custom fields. "
            "Fails if a customer with the same externalId already exists."
        ),
        inputSchema=create_customer_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_customer",
        description=(
            "Update an existing customer in Peakflo by external ID. The API requires "
            "externalId, companyName, currency and status on every update; other fields "
            "that are omitted stay unchanged. A non-empty customField list replaces all "
            "stored custom fields, so send the full set to keep."
        ),
        inputSchema=update_customer_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_customer_attachment",
        description=(
            "Add a file to an existing customer's Files tab "
            "(PUT /v1/customers/:customerExternalId/attachments). "
            "customerExternalId is the same external id used by create_customer, "
            "and externalId identifies the file. A previous caller may still "
            "send customerId, the internal companies document id, and omit "
            "externalId. Accepts exactly one file source: a signed file URL "
            "(file_url), which the server downloads, or base64 (fileSize is "
            "required with base64) — not both. The API receives standard padded "
            "base64 in data. name may include parentheses and #, must contain "
            "a letter or digit, and must have an extension. contentType must "
            "match that extension, such as application/pdf for .pdf. "
            "dateCreated, when set, must be ISO 8601. Files over 10MB are "
            "rejected. fileType is optional and defaults to other."
        ),
        inputSchema=add_customer_attachment_schema,
    ),
]

invoice_tools = [
    Tool(
        annotations=tool_annotations("additive"),
        name="create_invoice",
        description="Create an invoice with comprehensive details including line items, customer information, and financial breakdown",
        inputSchema=create_invoice_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_invoice",
        description="Update an invoice with comprehensive details including line items, customer information, and financial breakdown",
        inputSchema=update_invoice_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="raise_invoice_dispute",
        description="Raise a dispute for an invoice",
        inputSchema=raise_invoice_dispute_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_invoice_attachment",
        description="Add an attachment to an existing invoice. Accepts a signed file URL; the server downloads and base64-encodes it.",
        inputSchema=add_invoice_attachment_schema,
    ),
]


purchase_order_tools = [
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_purchase_order",
        description="Update an existing purchase order with comprehensive details including line items, amounts, dates, and custom fields. NOTE: this performs a full-object update - supply the complete field set. 'customField' REPLACES the entire existing custom-field array (it does not merge); send every custom field to preserve them. 'status' is carried for validation but does NOT transition the PO (use the dedicated PO status workflow).",
        inputSchema=update_purchase_order_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_purchase_order_attachment",
        description="Add an attachment to an existing purchase order by its external ID. Accepts exactly one file source: a signed file URL (file_url) which the server downloads and base64-encodes (fileSize is computed automatically), or a base64-encoded file supplied directly (in which case fileSize must also be provided) — not both. Files over 10MB are rejected. Supports AP attachment file types (transaction, statement, cabinet, invoice, other, paymentProof, incomingFile, fakturPajak, payerReceipt, whtFile, eStampFile, shippingList, dscSigned). customFieldFile is not supported for purchase orders.",
        inputSchema=add_purchase_order_attachment_schema,
    ),
]


bill_tools = [
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_ap_attachment_validation",
        description=(
            "Save validation warnings and errors on an AP attachment by object "
            "type and Mongo ID, including standalone My Expenses (expense). "
            "Use tr plus stable lineIndex for a request line voucher. "
            "Attachments on supported AP objects may receive suggested field changes. This tool "
            "never applies a field change."
        ),
        inputSchema=update_ap_attachment_validation_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_bill_attachment_validation",
        description=(
            "Save generic validation errors, warnings, and optional proposed "
            "bill field changes on an existing bill attachment. Line targets "
            "must use persistent 1-based lineIndex and include currentValue. "
            "This tool never changes bill fields; a user must approve proposals "
            "in a separate review action."
        ),
        inputSchema=update_bill_attachment_validation_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_bill_attachment",
        description=(
            "Add an attachment to an existing bill by its external ID "
            "(PUT /v1/bill/:billExternalId/attachments). Accepts exactly one file "
            "source: a signed file URL (file_url) which the server downloads, "
            "base64-encodes and computes fileSize automatically, or a base64-encoded "
            "file supplied directly (in which case fileSize must also be provided) — "
            "not both. Files over 10MB are rejected. Supports AP attachment file "
            "types. "
            "Optional customFieldDetails targets a Pixel multi-file custom field: "
            "customFieldNumber is REQUIRED inside it (the API finds the field by "
            "number); customFieldId, customFieldName, customFieldType and "
            "customFieldSourceId are optional — omit them if unknown, never send "
            "empty strings. When customFieldDetails is set, fileType is forced to "
            "customFieldFile; fileType customFieldFile requires customFieldDetails."
        ),
        inputSchema=add_bill_attachment_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_expense_report_attachment",
        description=(
            "Add an attachment to an existing expense report by its external ID "
            "(PUT /v1/expense-report/:externalId/attachments). Same file_url / "
            "base64 contract as add_bill_attachment. "
            "Optional customFieldDetails targets a Pixel multi-file custom field: "
            "customFieldNumber is REQUIRED inside it (the API finds the field by "
            "number); customFieldId, customFieldName, customFieldType and "
            "customFieldSourceId are optional — omit them if unknown, never send "
            "empty strings. When customFieldDetails is set, fileType is forced to "
            "customFieldFile; fileType customFieldFile requires customFieldDetails."
        ),
        inputSchema=add_expense_report_attachment_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_bill_payment_attachment",
        description=(
            "Add an attachment to an existing AP / TnE payment by its external ID "
            "(PUT /v1/bill-payment/:externalId/attachments). Same file_url / base64 "
            "contract as add_bill_attachment. "
            "Optional customFieldDetails targets a Pixel multi-file custom field: "
            "customFieldNumber is REQUIRED inside it (the API finds the field by "
            "number); customFieldId, customFieldName, customFieldType and "
            "customFieldSourceId are optional — omit them if unknown, never send "
            "empty strings. When customFieldDetails is set, fileType is forced to "
            "customFieldFile; fileType customFieldFile requires customFieldDetails."
        ),
        inputSchema=add_bill_payment_attachment_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_purchase_quote_attachment",
        description=(
            "Add an attachment to an existing purchase quote by its peakfloId "
            "(PUT /v1/purchase-quote/:externalId/attachments; path param is peakfloId). "
            "Same file_url / base64 contract as add_bill_attachment. "
            "Optional customFieldDetails targets a Pixel multi-file custom field: "
            "customFieldNumber is REQUIRED inside it (the API finds the field by "
            "number); customFieldId, customFieldName, customFieldType and "
            "customFieldSourceId are optional — omit them if unknown, never send "
            "empty strings. When customFieldDetails is set, fileType is forced to "
            "customFieldFile; fileType customFieldFile requires customFieldDetails."
        ),
        inputSchema=add_purchase_quote_attachment_schema,
    ),
]


utility_tools = [
    Tool(
        annotations=tool_annotations("additive"),
        name="soa_email",
        description="Send an SOA email to the vendor. Kept for backwards compat — for new agents use send_message which supports all channels (email/WhatsApp/SMS/Zalo/Line/call_log).",
        inputSchema=soa_email_input_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="send_message",
        description=(
            "Send an ad-hoc message to a customer via email, WhatsApp, SMS, Zalo, "
            "Line, or log a call. Routes through /v2/messages/send. Use this when "
            "you need to communicate with a customer directly. For internal tasks "
            "(assigned to a teammate), use create_task instead."
        ),
        inputSchema=send_message_input_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="create_task",
        description=(
            "Create an internal task assigned to a user (account manager, "
            "collector, etc.). Optionally link the task to an invoice "
            "via objectType + objectExternalId. Routes through /v1/tasks."
        ),
        inputSchema=create_task_input_schema,
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="list_collection_workflows",
        description="List collection workflows for the authenticated tenant before choosing one to edit.",
        inputSchema=list_collection_workflows_input_schema,
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="get_collection_workflow",
        description="Read a collection workflow and its action steps before editing it.",
        inputSchema=get_collection_workflow_input_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_action_log",
        description="Add an action log to the vendor or customer, can be used for saving transcripts in action log",
        inputSchema=add_action_log_input_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="run_bill_po_matching",
        description="Run Purchase Order (PO) matching on an existing bill. Updates line-level PO links and matching details (3-way matching). Use when re-running PO matching after a bill was created without POs, or when POs/bill data changed. Tenant is taken from the auth token. Provide at least one of billId, externalId, or sourceId to identify the bill.",
        inputSchema=run_bill_po_matching_input_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_collection_workflow",
        description=(
            "Update top-level fields on a collection workflow (dunning cadence) — "
            "title, reply-to, sender name, contact-superior escalation, etc. Partial "
            "update: only the supplied fields are written. To edit individual "
            "steps in the cadence, use update_collection_workflow_action."
        ),
        inputSchema=update_collection_workflow_input_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="update_collection_workflow_action",
        description=(
            "Update a single step inside a collection workflow — channel, "
            "message body, subject, or trigger timing. Useful for "
            "swapping a step from email to WhatsApp, rewriting the dunning "
            "copy on a specific step."
        ),
        inputSchema=update_collection_workflow_action_input_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="create_collection_workflow_action",
        description=(
            "Append a new step (cadence action) to an existing collection "
            "workflow. Used to add reminders the template is missing — e.g. "
            "a −3-day pre-due nudge or a Day-3 overdue email — without "
            "rewriting the whole cadence. actionExternalId is caller-assigned "
            "and must be unique within the workflow."
        ),
        inputSchema=create_collection_workflow_action_input_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="delete_collection_workflow",
        description=(
            "Delete a collection workflow template and every action under "
            "it. Customers assigned to this workflow stop receiving its "
            "cadence."
        ),
        inputSchema=delete_collection_workflow_input_schema,
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="get_collection_workflow_action",
        description=(
            "Read one step (action) of a collection workflow. The parent "
            "get_collection_workflow already returns nested actions; use "
            "this when you already know the actionExternalId (e.g. to "
            "verify a PATCH landed)."
        ),
        inputSchema=get_collection_workflow_action_input_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="delete_collection_workflow_action",
        description=(
            "Delete one step (action) from a collection workflow. The rest "
            "of the cadence keeps firing — only this step is removed."
        ),
        inputSchema=delete_collection_workflow_action_input_schema,
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="get_tenant",
        description=(
            "Get the current tenant information for the authenticated API key. "
            "Returns tenantId, companyName, and other tenant profile data."
        ),
        inputSchema={
            "type": "object",
            "properties": {},
        },
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="create_collection_workflow",
        description=(
            "Create a new collection workflow (dunning cadence) from "
            "scratch. Creates the workflow SHELL only — title, sender "
            "identity, cadence settings; add steps afterwards with "
            "create_collection_workflow_action, one call per step. "
            "externalId is caller-assigned and must be unique within the "
            "tenant. Copy defaultEmailTemplateId from an existing workflow "
            "via list_collection_workflows if unsure. Used to seed the "
            "golden workflows the AR recommender assigns customers to."
        ),
        inputSchema=create_collection_workflow_input_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="assign_customer_to_workflow",
        description=(
            "Reassign a customer's default collection workflow (dunning "
            "cadence) to a specific template. Used to apply an AR Golden "
            "Workflow recommendation — e.g. 'shift this Large-Doubtful "
            "account onto the call-led golden workflow'. Discover valid "
            "workflowExternalIds via list_collection_workflows. "
            "Only affects NEW invoices for the customer; existing open "
            "invoices keep whatever workflow they were created with."
        ),
        inputSchema=assign_customer_to_workflow_input_schema,
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="list_whatsapp_templates",
        description=(
            "List Meta-approved WhatsApp templates registered for the "
            "authenticated tenant. Call this before dispatching a WhatsApp "
            "message via send_message — the WhatsApp Business API rejects "
            "free-form text outside a 24h reply window, so every cold "
            "outreach must reference an approved template. Pick a template "
            "from the response and pass its externalId as "
            "send_message.messageTemplateId. Returns an empty list if the "
            "tenant has no approved templates configured — in that case, "
            "route the send through email/SMS instead."
        ),
        inputSchema=list_whatsapp_templates_input_schema,
    ),
    Tool(
        annotations=tool_annotations("read_only"),
        name="list_unliquidated_cash_advances",
        description="List the employee's open cash advances. blocked is true when one would stop a new cash advance. Pass excludeTravelRequestId so payments already allocated only to this request are ignored.",
        inputSchema=list_unliquidated_cash_advances_input_schema,
    ),
    Tool(
        annotations=tool_annotations("destructive"),
        name="create_cash_advance_payment",
        description=(
            "Create one draft cash advance payment for a request currency group "
            "after the source system accepts the invoice. Pass sourceId as that "
            "external invoice id and externalId as the PeakfloRefId already sent "
            "to the source system. If reference already exists, returns that payment "
            "with created false. This call does not post to the source system."
        ),
        inputSchema=create_cash_advance_payment_input_schema,
    ),
    Tool(
        annotations=tool_annotations("additive"),
        name="add_travel_request_timeline_note",
        description="Add a note on the request timeline. Use when a cash advance payment could not be created.",
        inputSchema=add_travel_request_timeline_note_input_schema,
    ),
]
