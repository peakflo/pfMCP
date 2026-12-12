import json
import os
import sys
from typing import Optional, Iterable
from base64 import urlsafe_b64encode, urlsafe_b64decode
import base64
import mimetypes

# Add both project root and src directory to Python path
# Get the project root directory and add to path
project_root = os.path.abspath(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
)
sys.path.insert(0, project_root)
sys.path.insert(0, os.path.join(project_root, "src"))

import logging
import re
from pathlib import Path

from src.utils.tool_annotations import tool_annotations

from mcp.types import (
    Resource,
    TextContent,
    Tool,
    ImageContent,
    EmbeddedResource,
    ResourceLink,
)
from mcp.server.lowlevel.helper_types import ReadResourceContents
from src.utils.mcp_compat import NotificationOptions, Server
from mcp.server.models import InitializationOptions

from src.utils.google.util import authenticate_and_save_credentials, get_credentials
from src.utils.storage.factory import get_storage_service

from googleapiclient.discovery import build
import html as html_lib
import email.utils
import email.mime.text
import email.mime.multipart
import email.mime.base
import email.encoders
import email.policy
from email.message import EmailMessage

SERVICE_NAME = Path(__file__).parent.name
SCOPES = [
    "https://www.googleapis.com/auth/gmail.labels",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",  # Required for update_email (modify labels)
]

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(SERVICE_NAME)


def parse_email_body(payload):
    """Extract email body from Gmail API payload"""
    body = {"text": "", "html": ""}

    if "parts" in payload:
        # Multipart message
        for part in payload["parts"]:
            mime_type = part.get("mimeType", "")

            if mime_type == "text/plain":
                if "data" in part.get("body", {}):
                    body["text"] = urlsafe_b64decode(part["body"]["data"]).decode(
                        "utf-8", errors="replace"
                    )
            elif mime_type == "text/html":
                if "data" in part.get("body", {}):
                    body["html"] = urlsafe_b64decode(part["body"]["data"]).decode(
                        "utf-8", errors="replace"
                    )
            elif mime_type.startswith("multipart/"):
                # Recursively parse nested multipart
                nested_body = parse_email_body(part)
                if nested_body["text"]:
                    body["text"] = nested_body["text"]
                if nested_body["html"]:
                    body["html"] = nested_body["html"]
    else:
        # Single part message
        if "body" in payload and "data" in payload["body"]:
            mime_type = payload.get("mimeType", "")
            data = urlsafe_b64decode(payload["body"]["data"]).decode(
                "utf-8", errors="replace"
            )
            if mime_type == "text/plain":
                body["text"] = data
            elif mime_type == "text/html":
                body["html"] = data

    return body


def get_attachments_info(payload):
    """Extract attachment information from Gmail API payload"""
    attachments = []

    if "parts" in payload:
        for part in payload["parts"]:
            if part.get("filename"):
                attachment_info = {
                    "filename": part["filename"],
                    "mimeType": part.get("mimeType", "application/octet-stream"),
                    "size": part["body"].get("size", 0),
                    "attachmentId": part["body"].get("attachmentId"),
                }
                attachments.append(attachment_info)
            # Check for nested parts
            elif "parts" in part:
                nested_attachments = get_attachments_info(part)
                attachments.extend(nested_attachments)

    return attachments


def download_attachment(gmail_service, user_id, message_id, attachment_id):
    """Download attachment data from Gmail"""
    try:
        attachment = (
            gmail_service.users()
            .messages()
            .attachments()
            .get(userId=user_id, messageId=message_id, id=attachment_id)
            .execute()
        )
        return urlsafe_b64decode(attachment["data"])
    except Exception as e:
        logger.error(f"Error downloading attachment: {str(e)}")
        return None


def plain_text_to_html(text):
    """Convert plain text to HTML, preserving line breaks and whitespace.

    Gmail's servers hard-wrap text/plain bodies at ~78 characters (per RFC 2822)
    by inserting permanent newline characters during the send process. Sending as
    text/html avoids this server-side mutation entirely.
    """
    # Escape HTML special characters so user content is safe
    escaped = html_lib.escape(text)
    # Convert newlines to <br> tags to preserve intended line breaks
    escaped = escaped.replace("\n", "<br>\n")
    return (
        "<html><body>"
        '<div style="font-family: Arial, sans-serif; font-size: 14px;">'
        f"{escaped}"
        "</div>"
        "</body></html>"
    )


_ADDRESS = re.compile(r"^[^@\s<>\[\]]+@[^@\s<>\[\]]+\.[^@\s<>\[\]]+$")


def validate_recipients(field: str, value) -> None:
    """Refuse an empty, placeholder or malformed recipient BEFORE any mail is built.

    Production showed forward_email called with to='' (the model had been shown a
    masked address such as [EMAIL] and had nothing to send to). A clear error lets
    the model ask the person for the address instead of guessing. Accepts
    "a@b.co", "Name <a@b.co>" and comma-separated lists.
    """
    if value is None:
        return
    text = str(value).strip()
    if not text:
        raise ValueError(
            f"The '{field}' address is empty. Ask the person for the exact "
            "address. Do not guess and do not send."
        )
    for part in text.split(","):
        part = part.strip()
        match = re.search(r"<([^<>]+)>\s*$", part)
        address = match.group(1).strip() if match else part
        if not _ADDRESS.match(address):
            raise ValueError(
                f"The '{field}' value is not a valid email address "
                "(for example a placeholder such as [EMAIL]). Ask the person "
                "for the exact address. Nothing was sent."
            )


def create_message_with_attachments(
    to, subject, body, cc=None, bcc=None, attachments=None
):
    """Create a MIME message with optional attachments.

    Sends the body as text/html to prevent Gmail's server-side hard-wrapping
    of text/plain content at ~78 characters.
    """
    _no_wrap_policy = email.policy.SMTPUTF8.clone(max_line_length=998)

    message = EmailMessage(policy=_no_wrap_policy)
    message["to"] = to
    message["subject"] = subject
    if cc:
        message["cc"] = cc
    if bcc:
        message["bcc"] = bcc

    # Convert plain text body to HTML to avoid Gmail's server-side
    # hard-wrapping of text/plain content at ~78 characters.
    html_body = plain_text_to_html(body)
    message.set_content(html_body, subtype="html")

    # Attach files
    if attachments:
        for attachment in attachments:
            filename = attachment.get("filename", "attachment")
            content = attachment.get("content")  # Base64 encoded content
            mime_type = attachment.get("mimeType", "application/octet-stream")

            if not content:
                continue

            # Decode base64 content
            try:
                file_data = base64.b64decode(content)
            except Exception as e:
                logger.error(f"Error decoding attachment {filename}: {str(e)}")
                continue

            # Determine main type and subtype
            main_type, sub_type = (
                mime_type.split("/", 1)
                if "/" in mime_type
                else ("application", "octet-stream")
            )

            message.add_attachment(
                file_data,
                maintype=main_type,
                subtype=sub_type,
                filename=filename,
            )

    return message


async def create_gmail_service(user_id, api_key=None):
    """Create a new Gmail service instance for this request"""
    credentials = await get_credentials(user_id, SERVICE_NAME, api_key=api_key)
    return build("gmail", "v1", credentials=credentials)


def create_server(user_id, api_key=None):
    """Create a new server instance with optional user context"""
    server = Server("gmail-server")

    server.user_id = user_id
    server.api_key = api_key

    @server.list_resources()
    async def handle_list_resources(
        cursor: Optional[str] = None,
    ) -> list[Resource]:
        """List Gmail labels as resources"""
        logger.info(
            f"Listing label resources for user: {server.user_id} with cursor: {cursor}"
        )

        gmail_service = await create_gmail_service(
            server.user_id, api_key=server.api_key
        )

        try:
            # Get all labels
            results = gmail_service.users().labels().list(userId="me").execute()
            labels = results.get("labels", [])

            resources = []
            for label in labels:
                # Skip system labels that aren't useful to show
                if label.get("type") == "system" and label.get("id") in [
                    "CHAT",
                    "SENT",
                    "SPAM",
                    "TRASH",
                    "DRAFT",
                ]:
                    continue

                label_id = label.get("id")
                label_name = label.get("name", "Unknown Label")

                # Get message count for this label
                label_data = (
                    gmail_service.users()
                    .labels()
                    .get(userId="me", id=label_id)
                    .execute()
                )
                total_messages = label_data.get("messagesTotal", 0)
                unread_messages = label_data.get("messagesUnread", 0)

                description = (
                    f"{label_name} ({unread_messages} unread of {total_messages} total)"
                )

                resource = Resource(
                    uri=f"gmail://label/{label_id}",
                    mimeType="application/gmail.label",
                    name=label_name,
                    description=description,
                )
                resources.append(resource)

            return resources
        except Exception as e:
            logger.error(f"Error listing Gmail labels: {str(e)}")
            return []

    @server.read_resource()
    async def handle_read_resource(uri: str) -> Iterable[ReadResourceContents]:
        """Read emails from a Gmail label"""
        logger.info(f"Reading label resource: {uri} for user: {server.user_id}")

        gmail_service = await create_gmail_service(
            server.user_id, api_key=server.api_key
        )

        uri_str = str(uri)
        if not uri_str.startswith("gmail://label/"):
            raise ValueError(f"Invalid Gmail label URI: {uri_str}")

        label_id = uri_str.replace("gmail://label/", "")

        # Get messages in this label
        results = (
            gmail_service.users()
            .messages()
            .list(userId="me", labelIds=[label_id], maxResults=10)
            .execute()
        )

        messages = results.get("messages", [])

        if not messages:
            return [
                ReadResourceContents(
                    content="No messages in this label", mime_type="text/plain"
                )
            ]

        # Format messages
        formatted_messages = []

        for message in messages:
            # Get message data
            msg_data = (
                gmail_service.users()
                .messages()
                .get(
                    userId="me",
                    id=message["id"],
                    format="metadata",
                    metadataHeaders=["Subject", "From", "Date"],
                )
                .execute()
            )

            # Extract headers
            headers = {}
            for header in msg_data.get("payload", {}).get("headers", []):
                headers[header["name"]] = header["value"]

            subject = headers.get("Subject", "No Subject")
            sender = headers.get("From", "Unknown")
            date = headers.get("Date", "Unknown date")

            # Format message summary
            message_summary = (
                f"ID: gmail://message/{message['id']}\n"
                f"Subject: {subject}\n"
                f"From: {sender}\n"
                f"Date: {date}\n"
                f"---\n"
            )
            formatted_messages.append(message_summary)

        content = "\n".join(formatted_messages)
        return [ReadResourceContents(content=content, mime_type="text/plain")]

    @server.list_tools()
    async def handle_list_tools() -> list[Tool]:
        """List available email tools"""
        logger.info(f"Listing email tools for user: {server.user_id}")
        return [
            Tool(
                annotations=tool_annotations("read_only"),
                name="read_emails",
                description="Search and read emails in Gmail with full text body and attachment information. Supports structured JSON output for programmatic consumption.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query (e.g., 'from:someone@example.com' or 'subject:important')",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of emails to return (default: 10, max: 100)",
                        },
                        "page_token": {
                            "type": "string",
                            "description": "Token returned by a previous structured read_emails call",
                        },
                        "include_body": {
                            "type": "boolean",
                            "description": "Include email body text in results (default: true)",
                        },
                        "include_attachments_info": {
                            "type": "boolean",
                            "description": "Include attachment information in results (default: true)",
                        },
                        "output_format": {
                            "type": "string",
                            "enum": ["text", "structured"],
                            "description": "Output format: 'text' for human-readable (default), 'structured' for machine-readable JSON with typed fields (id, threadId, historyId, from, to, cc, bcc, subject, date, snippet, labels, isUnread, messageId, body, attachments)",
                        },
                        "label_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Filter by Gmail label IDs (e.g., ['INBOX', 'UNREAD']). Applied in addition to query. Only used with output_format 'structured'.",
                        },
                        "include_headers": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Additional headers to include in structured output (e.g., ['Reply-To', 'In-Reply-To']). From, To, Cc, Bcc, Subject, Date are always included. Only used with output_format 'structured'.",
                        },
                    },
                    "required": ["query"],
                },
            ),
            Tool(
                annotations=tool_annotations("destructive"),
                name="send_email",
                description="Send an email through Gmail with optional attachments",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "to": {
                            "type": "string",
                            "description": "Recipient email address",
                        },
                        "subject": {"type": "string", "description": "Email subject"},
                        "body": {
                            "type": "string",
                            "description": "Email body (plain text)",
                        },
                        "cc": {
                            "type": "string",
                            "description": "CC recipients (comma separated)",
                        },
                        "bcc": {
                            "type": "string",
                            "description": "BCC recipients (comma separated)",
                        },
                        "attachments": {
                            "type": "array",
                            "description": "Array of attachments to include",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "filename": {
                                        "type": "string",
                                        "description": "Name of the file",
                                    },
                                    "content": {
                                        "type": "string",
                                        "description": "Base64-encoded file content",
                                    },
                                    "mimeType": {
                                        "type": "string",
                                        "description": "MIME type of the file (e.g., 'application/pdf', 'image/png')",
                                    },
                                },
                                "required": ["filename", "content", "mimeType"],
                            },
                        },
                        "track_delivery": {
                            "type": "boolean",
                            "description": "When true, returns structured JSON with channelMessageId and conversationId for delivery tracking",
                        },
                    },
                    "required": ["to", "subject", "body"],
                },
            ),
            Tool(
                annotations=tool_annotations("additive"),
                name="forward_email",
                description="Forward an email to recipients, preserving original content and attachments",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "email_id": {
                            "type": "string",
                            "description": "ID of the email to forward",
                        },
                        "to": {
                            "type": "string",
                            "description": "Recipient email address(es) (comma separated)",
                        },
                        "cc": {
                            "type": "string",
                            "description": "CC recipients (comma separated)",
                        },
                        "bcc": {
                            "type": "string",
                            "description": "BCC recipients (comma separated)",
                        },
                        "additional_message": {
                            "type": "string",
                            "description": "Additional message to add before the forwarded content",
                        },
                        "include_attachments": {
                            "type": "boolean",
                            "description": "Whether to include original attachments (default: true)",
                        },
                    },
                    "required": ["email_id", "to"],
                },
            ),
            Tool(
                annotations=tool_annotations("destructive"),
                name="update_email",
                description="Update email labels (mark as read/unread, move to folders)",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "email_id": {
                            "type": "string",
                            "description": "Email ID to modify",
                        },
                        "add_labels": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Labels to add (e.g., 'INBOX', 'STARRED', 'IMPORTANT')",
                        },
                        "remove_labels": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Labels to remove (e.g., 'UNREAD')",
                        },
                    },
                    "required": ["email_id"],
                },
            ),
            Tool(
                annotations=tool_annotations("destructive"),
                name="get_attachment",
                description="Get a temporary download URL for an email attachment",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "email_id": {
                            "type": "string",
                            "description": "ID of the email containing the attachment",
                        },
                        "attachment_id": {
                            "type": "string",
                            "description": "ID of the attachment to download (from read_emails results)",
                        },
                        "filename": {
                            "type": "string",
                            "description": "Filename of the attachment (from read_emails results)",
                        },
                        "mime_type": {
                            "type": "string",
                            "description": "MIME type of the attachment (from read_emails results)",
                        },
                    },
                    "required": ["email_id", "attachment_id", "filename"],
                },
            ),
        ]

    @server.call_tool()
    async def handle_call_tool(
        name: str, arguments: dict | None
    ) -> list[TextContent | ImageContent | EmbeddedResource | ResourceLink]:
        """Handle email tool execution requests"""
        logger.info(
            f"User {server.user_id} calling tool: {name} with arguments: {arguments}"
        )

        gmail_service = await create_gmail_service(
            server.user_id, api_key=server.api_key
        )

        if name == "read_emails":
            if not arguments or "query" not in arguments:
                raise ValueError("Missing query parameter")

            query = arguments["query"]
            max_results = min(int(arguments.get("max_results", 10)), 100)
            include_body = arguments.get("include_body", True)
            include_attachments_info = arguments.get("include_attachments_info", True)
            output_format = arguments.get("output_format", "text")

            # Build the list request
            list_kwargs = {"userId": "me", "q": query, "maxResults": max_results}
            if arguments.get("page_token"):
                list_kwargs["pageToken"] = arguments["page_token"]
            label_ids = arguments.get("label_ids")
            if label_ids:
                list_kwargs["labelIds"] = label_ids

            results = gmail_service.users().messages().list(**list_kwargs).execute()

            messages = results.get("messages", [])

            # --- Structured JSON output ---
            if output_format == "structured":
                if not messages:
                    result_data = {
                        "emails": [],
                        "resultCount": 0,
                        "query": query,
                    }
                    if results.get("nextPageToken"):
                        result_data["nextPageToken"] = results["nextPageToken"]
                    return [TextContent(type="text", text=json.dumps(result_data))]

                extra_headers = arguments.get("include_headers", [])
                standard_headers = [
                    "From",
                    "To",
                    "Cc",
                    "Bcc",
                    "Subject",
                    "Date",
                    "Message-ID",
                ]
                all_headers = list(
                    dict.fromkeys(standard_headers + [h for h in extra_headers])
                )

                email_objects = []
                for message in messages:
                    msg = (
                        gmail_service.users()
                        .messages()
                        .get(userId="me", id=message["id"], format="full")
                        .execute()
                    )

                    headers = {}
                    for header in msg.get("payload", {}).get("headers", []):
                        if header["name"] in all_headers:
                            headers[header["name"]] = header["value"]

                    labels = msg.get("labelIds", [])

                    email_obj = {
                        "id": message["id"],
                        "threadId": msg.get("threadId", ""),
                        "historyId": msg.get("historyId", ""),
                        "from": headers.get("From", ""),
                        "to": headers.get("To", ""),
                        "cc": headers.get("Cc", ""),
                        "bcc": headers.get("Bcc", ""),
                        "subject": headers.get("Subject", ""),
                        "date": headers.get("Date", ""),
                        "snippet": msg.get("snippet", ""),
                        "labels": labels,
                        "isUnread": "UNREAD" in labels,
                        "messageId": headers.get("Message-ID", ""),
                    }

                    if extra_headers:
                        email_obj["extraHeaders"] = {
                            h: headers.get(h, "") for h in extra_headers
                        }

                    if include_body:
                        payload = msg.get("payload", {})
                        body = parse_email_body(payload)
                        email_obj["body"] = {
                            "text": body.get("text", ""),
                            "html": body.get("html", ""),
                        }

                    if include_attachments_info:
                        payload = msg.get("payload", {})
                        attachments = get_attachments_info(payload)
                        email_obj["attachments"] = [
                            {
                                "filename": att["filename"],
                                "mimeType": att["mimeType"],
                                "size": att.get("size", 0),
                                "attachmentId": att.get("attachmentId", ""),
                            }
                            for att in attachments
                        ]

                    email_objects.append(email_obj)

                result_data = {
                    "emails": email_objects,
                    "resultCount": len(email_objects),
                    "query": query,
                }
                if results.get("nextPageToken"):
                    result_data["nextPageToken"] = results["nextPageToken"]
                return [TextContent(type="text", text=json.dumps(result_data))]

            # --- Default text output (unchanged) ---
            if not messages:
                return [
                    TextContent(
                        type="text", text="No emails found matching your query."
                    )
                ]

            email_summaries = []
            for message in messages:
                # Fetch full message to get body and attachments
                msg = (
                    gmail_service.users()
                    .messages()
                    .get(userId="me", id=message["id"], format="full")
                    .execute()
                )

                # Extract headers
                subject = "No Subject"
                sender = "Unknown"
                date = "Unknown"
                for header in msg.get("payload", {}).get("headers", []):
                    if header["name"] == "Subject":
                        subject = header["value"]
                    elif header["name"] == "From":
                        sender = header["value"]
                    elif header["name"] == "Date":
                        date = header["value"]

                # Get labels
                labels = msg.get("labelIds", [])
                is_unread = "UNREAD" in labels

                # Build email summary
                email_summary = (
                    f"ID: {message['id']}\n"
                    f"From: {sender}\n"
                    f"Subject: {subject}\n"
                    f"Date: {date}\n"
                    f"Status: {'Unread' if is_unread else 'Read'}\n"
                    f"Labels: {', '.join(labels)}\n"
                )

                # Parse email body if requested
                if include_body:
                    payload = msg.get("payload", {})
                    body = parse_email_body(payload)

                    if body["text"]:
                        email_summary += f"\nBody (Text):\n{body['text'][:1000]}"
                        if len(body["text"]) > 1000:
                            email_summary += f"\n... (truncated, total length: {len(body['text'])} chars)"
                    elif body["html"]:
                        email_summary += f"\nBody (HTML):\n{body['html'][:1000]}"
                        if len(body["html"]) > 1000:
                            email_summary += f"\n... (truncated, total length: {len(body['html'])} chars)"
                    else:
                        email_summary += "\nBody: (No text content found)"

                # Get attachment info if requested
                if include_attachments_info:
                    payload = msg.get("payload", {})
                    attachments = get_attachments_info(payload)
                    if attachments:
                        email_summary += f"\n\nAttachments ({len(attachments)}):"
                        for att in attachments:
                            size_kb = att["size"] / 1024 if att["size"] else 0
                            email_summary += (
                                f"\n  - {att['filename']} "
                                f"({att['mimeType']}, {size_kb:.1f} KB, "
                                f"attachmentId: {att['attachmentId']})"
                            )

                email_summaries.append(email_summary)

            result = f"Found {len(messages)} emails:\n\n" + "\n\n---\n\n".join(
                email_summaries
            )
            return [TextContent(type="text", text=result)]

        elif name == "send_email":
            if not arguments or not all(
                k in arguments for k in ["to", "subject", "body"]
            ):
                raise ValueError("Missing required parameters: to, subject, body")
            for _field in ("to", "cc", "bcc"):
                validate_recipients(_field, arguments.get(_field))

            # Create email message with optional attachments
            message = create_message_with_attachments(
                to=arguments["to"],
                subject=arguments["subject"],
                body=arguments["body"],
                cc=arguments.get("cc"),
                bcc=arguments.get("bcc"),
                attachments=arguments.get("attachments"),
            )

            # Encode the message
            raw_message = urlsafe_b64encode(message.as_bytes()).decode()

            # Send the message
            try:
                sent_message = (
                    gmail_service.users()
                    .messages()
                    .send(userId="me", body={"raw": raw_message})
                    .execute()
                )

                track_delivery = arguments.get("track_delivery", False)

                attachment_info = ""
                if arguments.get("attachments"):
                    num_attachments = len(arguments["attachments"])
                    attachment_info = f" with {num_attachments} attachment(s)"

                if track_delivery:
                    # Ensure Gmail push notifications are active so delivery
                    # events (bounces, reads, etc.) are forwarded via Pub/Sub.
                    # users().watch() is idempotent — safe to call on every send.
                    pubsub_topic = os.environ.get("GMAIL_PUBSUB_TOPIC")
                    if pubsub_topic:
                        try:
                            watch_response = (
                                gmail_service.users()
                                .watch(
                                    userId="me",
                                    body={
                                        "topicName": pubsub_topic,
                                        "labelIds": ["SENT", "INBOX"],
                                        "labelFilterBehavior": "INCLUDE",
                                    },
                                )
                                .execute()
                            )
                            logger.info(
                                f"Gmail watch active — historyId={watch_response.get('historyId')}, "
                                f"expiration={watch_response.get('expiration')}"
                            )
                        except Exception as watch_err:
                            logger.warning(
                                f"Failed to set Gmail watch (non-blocking): {watch_err}"
                            )
                    else:
                        logger.debug("GMAIL_PUBSUB_TOPIC not set, skipping watch setup")

                # Always return structured JSON with tracking fields.
                # channelMessageId maps to workflo's messages.channel_message_id column
                # for matching delivery events back to the sent message.
                # conversationId maps to Gmail's threadId — used to group messages
                # in the same email thread.
                result_data = {
                    "status": "sent",
                    "channelMessageId": sent_message.get("id", ""),
                    "conversationId": sent_message.get("threadId", ""),
                }
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(result_data),
                    )
                ]
            except Exception as e:
                return [
                    TextContent(type="text", text=f"Failed to send email: {str(e)}")
                ]

        elif name == "forward_email":
            if not arguments or not all(k in arguments for k in ["email_id", "to"]):
                raise ValueError("Missing required parameters: email_id, to")
            for _field in ("to", "cc", "bcc"):
                validate_recipients(_field, arguments.get(_field))

            email_id = arguments["email_id"]
            include_attachments = arguments.get("include_attachments", True)

            # Fetch the original email
            try:
                original_msg = (
                    gmail_service.users()
                    .messages()
                    .get(userId="me", id=email_id, format="full")
                    .execute()
                )
            except Exception as e:
                return [
                    TextContent(
                        type="text", text=f"Failed to fetch original email: {str(e)}"
                    )
                ]

            # Extract original headers
            original_subject = "No Subject"
            original_from = "Unknown"
            original_date = "Unknown"
            for header in original_msg.get("payload", {}).get("headers", []):
                if header["name"] == "Subject":
                    original_subject = header["value"]
                elif header["name"] == "From":
                    original_from = header["value"]
                elif header["name"] == "Date":
                    original_date = header["value"]

            # Parse original body
            payload = original_msg.get("payload", {})
            body = parse_email_body(payload)
            original_body = body.get("text") or body.get("html") or "(No content)"

            # Build forwarded message body
            forward_body = ""
            if arguments.get("additional_message"):
                forward_body = f"{arguments['additional_message']}\n\n"

            forward_body += (
                f"---------- Forwarded message ---------\n"
                f"From: {original_from}\n"
                f"Date: {original_date}\n"
                f"Subject: {original_subject}\n\n"
                f"{original_body}"
            )

            # Prepare attachments if requested
            attachments_list = []
            if include_attachments:
                attachments_info = get_attachments_info(payload)
                for att_info in attachments_info:
                    if att_info.get("attachmentId"):
                        # Download the attachment
                        att_data = download_attachment(
                            gmail_service, "me", email_id, att_info["attachmentId"]
                        )
                        if att_data:
                            attachments_list.append(
                                {
                                    "filename": att_info["filename"],
                                    "content": base64.b64encode(att_data).decode(),
                                    "mimeType": att_info["mimeType"],
                                }
                            )

            # Create and send the forwarded message
            forward_subject = (
                f"Fwd: {original_subject}"
                if not original_subject.startswith("Fwd:")
                else original_subject
            )

            message = create_message_with_attachments(
                to=arguments["to"],
                subject=forward_subject,
                body=forward_body,
                cc=arguments.get("cc"),
                bcc=arguments.get("bcc"),
                attachments=attachments_list if attachments_list else None,
            )

            # Encode and send
            raw_message = urlsafe_b64encode(message.as_bytes()).decode()

            try:
                sent_message = (
                    gmail_service.users()
                    .messages()
                    .send(userId="me", body={"raw": raw_message})
                    .execute()
                )

                attachment_info = ""
                if attachments_list:
                    attachment_info = f" with {len(attachments_list)} attachment(s)"

                logger.info(
                    "forward_email sent (messageId=%s, attachments=%d)",
                    sent_message["id"],
                    len(attachments_list),
                )
                return [
                    TextContent(
                        type="text",
                        text=f"Email forwarded successfully to {arguments['to']}{attachment_info}. Message ID: {sent_message['id']}",
                    )
                ]
            except Exception as e:
                logger.error("forward_email failed: %s", e)
                return [
                    TextContent(type="text", text=f"Failed to forward email: {str(e)}")
                ]

        elif name == "update_email":
            if not arguments or "email_id" not in arguments:
                raise ValueError("Missing email_id parameter")

            email_id = arguments["email_id"]
            add_labels = arguments.get("add_labels", [])
            remove_labels = arguments.get("remove_labels", [])

            if not add_labels and not remove_labels:
                return [
                    TextContent(
                        type="text",
                        text="No label changes specified. Please provide labels to add or remove.",
                    )
                ]

            # Modify labels
            try:
                result = (
                    gmail_service.users()
                    .messages()
                    .modify(
                        userId="me",
                        id=email_id,
                        body={
                            "addLabelIds": add_labels,
                            "removeLabelIds": remove_labels,
                        },
                    )
                    .execute()
                )

                # Get updated labels
                updated_labels = result.get("labelIds", [])

                return [
                    TextContent(
                        type="text",
                        text=f"Successfully updated email {email_id}.\n"
                        f"Added labels: {', '.join(add_labels) if add_labels else 'None'}\n"
                        f"Removed labels: {', '.join(remove_labels) if remove_labels else 'None'}\n"
                        f"Current labels: {', '.join(updated_labels)}",
                    )
                ]
            except Exception as e:
                return [
                    TextContent(type="text", text=f"Failed to update email: {str(e)}")
                ]

        elif name == "get_attachment":
            if not arguments or not all(
                k in arguments for k in ["email_id", "attachment_id"]
            ):
                raise ValueError("Missing required parameters: email_id, attachment_id")

            email_id = arguments["email_id"]
            attachment_id = arguments["attachment_id"]
            filename = arguments["filename"]
            mime_type = arguments.get("mime_type", "application/octet-stream")

            # Download the attachment binary data directly
            att_data = download_attachment(gmail_service, "me", email_id, attachment_id)
            if not att_data:
                return [
                    TextContent(
                        type="text",
                        text=f"Failed to download attachment {filename} from email {email_id}.",
                    )
                ]

            # Upload to storage and get signed URL
            try:
                storage = get_storage_service()
                download_url = storage.upload_temporary(
                    data=att_data,
                    filename=filename,
                    mime_type=mime_type,
                )
            except Exception as e:
                return [
                    TextContent(
                        type="text",
                        text=f"Failed to upload attachment to storage: {str(e)}",
                    )
                ]

            size_kb = len(att_data) / 1024
            return [
                TextContent(
                    type="text",
                    text=(
                        f"Attachment: {filename}\n"
                        f"Type: {mime_type}\n"
                        f"Size: {size_kb:.1f} KB\n"
                        f"Download URL (expires in 1 hour): {download_url}"
                    ),
                ),
                ResourceLink(
                    type="resource_link",
                    name=filename,
                    uri=download_url,
                    mimeType=mime_type,
                    size=len(att_data),
                ),
            ]

        raise ValueError(f"Unknown tool: {name}")

    return server


server = create_server


def get_initialization_options(server_instance: Server) -> InitializationOptions:
    """Get the initialization options for the server"""
    return InitializationOptions(
        server_name="gmail-server",
        server_version="1.0.0",
        capabilities=server_instance.get_capabilities(
            notification_options=NotificationOptions(),
            experimental_capabilities={},
        ),
    )


# Main handler allows users to auth
if __name__ == "__main__":
    if sys.argv[1].lower() == "auth":
        user_id = "local"
        # Run authentication flow
        authenticate_and_save_credentials(user_id, SERVICE_NAME, SCOPES)
    else:
        print("Usage:")
        print("  python main.py auth - Run authentication flow for a user")
        print("Note: To run the server normally, use the guMCP server framework.")
