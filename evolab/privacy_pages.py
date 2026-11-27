"""Researcher-facing explanations of the same data policy enforced by the AI gateway."""

from html import escape
from pathlib import Path
from string import Template

from . import ai_gateway, data_policy


STORAGE = {
    "public": "Stored with your project",
    "private": "Your private workspace",
    "private encrypted disk": "Your private workspace on the encrypted pilot disk",
    "never": "No records sent or stored",
    "minimal private": "Private account record",
    "environment only": "Service environment only",
}
BROWSER = {
    "allowed": "May pass to hippo", "hippo only": "Sent only to hippo",
    "never": "Stays in this tab", "after suppression": "Only protected summaries leave this tab",
}
AI = {
    "allowed": "Allowed for AI features", "requested feature": "Only for the feature you request",
    "never": "Never sent to AI", "after suppression": "Only protected summaries",
}
NAMES = {
    "public": "Public research", "user_text": "Questions and writing", "lab_rows": "Lab measurements",
    "lab_aggregate": "Lab results", "patient_rows": "Patient records", "patient_aggregate": "Clinical results",
    "account": "Account information", "secret": "Service credentials",
}


def flows():
    rows = []
    for key, rule in data_policy.CLASSES.items():
        server_origin = rule.storage == "environment only"
        rows.append({
            "id": key, "name": NAMES.get(key, key.replace("_", " ").capitalize()), "description": rule.description,
            "server_origin": server_origin, "server": STORAGE[rule.storage],
            "browser": "Never sent to the browser" if server_origin else BROWSER[rule.browser_destination],
            "ai": "Never included in AI prompts" if server_origin and rule.ai == "never" else AI[rule.ai],
            "to_server": rule.browser_destination != "never", "to_ai": data_policy.may_send_to_ai(key),
        })
    return rows


def provider():
    try:
        configured = ai_gateway.configured_provider()
    except ai_gateway.GatewayRefused:
        return "AI assistance is currently off or unavailable."
    names = {"openai": "OpenAI", "azure_openai": "Azure OpenAI", "ollama": "Ollama on the developer machine"}
    return "This installation is configured to use " + names[configured] + " for AI features."


def installation(hosting):
    if not hosting.access:
        return "This is a local development workspace. Files are stored on this computer. Use synthetic data for demonstrations."
    if not hosting.lab_uploads:
        return "This hosted pilot currently accepts demonstration and public data. Private lab file uploads are closed."
    return ("The pilot owner has enabled lab uploads on an encrypted Linux server. "
            "Ask the pilot owner for its region before uploading data subject to location rules.")


def page(path, hosting):
    folder = Path(__file__).with_name("ui")
    if path == "/terms":
        return (folder / "terms.html").read_bytes()
    policy = "".join("<li><strong>" + escape(row["name"]) + "</strong> · " + escape(row["ai"]) + "</li>" for row in flows())
    return Template((folder / "privacy.html").read_text()).substitute(
        classes=policy, provider=escape(provider()), installation=escape(installation(hosting))).encode()
