"""Email: rendered here, sent by the worker (send_email jobs) so API calls stay fast and
delivery is retried. Locally everything lands in Mailpit (http://localhost:8025).

Emails never contain data or attachments: only a link to the app, where the user must
be logged in to download. A forwarded email therefore leaks nothing."""
from __future__ import annotations

import html
import smtplib
import ssl
from email.message import EmailMessage

from ..core.config import Settings


def send(settings: Settings, to: list[str], subject: str, text: str, html_body: str) -> None:
    msg = EmailMessage()
    msg["From"] = settings.mail_from
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    if settings.smtp_use_ssl:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15,
                              context=ssl.create_default_context()) as smtp:
            _login(smtp, settings)
            smtp.send_message(msg)
        return

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
        smtp.ehlo()
        if settings.smtp_use_tls:
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
        _login(smtp, settings)
        smtp.send_message(msg)


def _login(smtp: smtplib.SMTP, settings: Settings) -> None:
    if settings.smtp_username:
        smtp.login(settings.smtp_username, settings.smtp_password)


def _layout(title: str, intro: str, rows: list[tuple[str, str]], button: tuple[str, str] | None, footer: str) -> str:
    esc = html.escape
    table = "".join(
        f'<tr><td style="padding:6px 12px 6px 0;color:#8A8F98">{esc(k)}</td>'
        f'<td style="padding:6px 0;color:#ffffff">{esc(v)}</td></tr>' for k, v in rows)
    btn = (f'<a href="{esc(button[1])}" style="display:inline-block;margin-top:20px;background:#FF7A1A;color:#0A0A12;'
           f'font-weight:600;text-decoration:none;padding:12px 20px;border-radius:10px">{esc(button[0])}</a>') if button else ""
    return f"""<!doctype html><html><body style="margin:0;background:#0A0A12;font-family:Inter,Segoe UI,Arial,sans-serif">
<div style="max-width:560px;margin:0 auto;padding:32px 24px">
  <div style="font-size:18px;font-weight:600;color:#fff">Data<span style="color:#3B6CF5">Port</span></div>
  <div style="margin-top:20px;background:#0E121B;border:1px solid #1C2230;border-radius:16px;padding:24px">
    <h1 style="margin:0;font-size:20px;color:#fff">{esc(title)}</h1>
    <p style="color:#c9ccd3;line-height:1.6">{esc(intro)}</p>
    <table style="font-size:14px;border-collapse:collapse">{table}</table>
    {btn}
  </div>
  <p style="color:#5B6170;font-size:12px;line-height:1.5;margin-top:16px">{esc(footer)}</p>
</div></body></html>"""


def render(kind: str, settings: Settings, req: dict) -> tuple[str, str, str]:
    """Returns (subject, text, html) for a request notification."""
    no = f"DP-{req['request_no']:06d}"
    link = f"{settings.app_base_url}/?request={req['request_id']}"
    footer = ("You received this because of activity on a DataPort request. The file is only available after "
              "signing in; this email contains no data.")
    rows = [("Request", no), ("Dataset", req.get("dataset_name") or "—"), ("Requested by", req.get("requester_name") or "—")]
    if kind == "completed":
        rows += [("Rows", f"{req.get('row_count') or 0:,}"), ("Link valid until", req.get("expires_text") or "")]
        title, intro, button = (f"Your extract {no} is ready",
                                "Your data extract finished successfully. Sign in to download it.",
                                ("Download extract", link))
    elif kind == "failed":
        rows += [("Error", req.get("error_message") or "unknown")]
        title, intro, button = (f"Extract {no} failed", "We couldn't produce your extract. You can adjust the request and try again.",
                                ("Open request", link))
    elif kind == "approval_needed":
        rows += [("Why", "; ".join(req.get("approval_reasons") or []))]
        title, intro, button = (f"Approval needed: {no}", "A data extract request is waiting for your review.",
                                ("Review request", f"{settings.app_base_url}/?view=approvals"))
    elif kind == "approved":
        title, intro, button = (f"{no} approved", "Your request was approved and is being prepared. You'll get another email when it's ready.",
                                ("Open request", link))
    elif kind == "rejected":
        rows += [("Note", req.get("rejection_note") or "—")]
        title, intro, button = (f"{no} was not approved", "An approver rejected your request.", ("Open request", link))
    else:
        raise ValueError(kind)
    text = f"{title}\n\n{intro}\n\n" + "\n".join(f"{k}: {v}" for k, v in rows) + (f"\n\n{button[1]}" if button else "")
    return title, text, _layout(title, intro, rows, button, footer)


def render_data_request(kind: str, settings: Settings, dr: dict) -> tuple[str, str, str]:
    """Emails about requests for NEW datasets (not extracts)."""
    link = f"{settings.app_base_url}/?view=data-requests"
    labels = {"open": "Open", "in_progress": "In progress", "done": "Done: the dataset is available",
              "declined": "Declined"}
    if kind == "created":
        title = f"New data request: {dr['title']}"
        intro = f"{dr['requester_name']} asked for a dataset that isn't in the catalog yet."
        rows = [("Request", f"#{dr['id']}"), ("Title", dr["title"])]
        button = ("Open admin console", link)
    else:
        title = f"Your data request '{dr['title']}' is now: {labels.get(dr['status'], dr['status'])}"
        intro = "The data team updated your request for new data."
        rows = [("Request", f"#{dr['id']}"), ("Status", labels.get(dr["status"], dr["status"])),
                ("Note", dr.get("admin_note") or "—")]
        button = ("View my requests", f"{settings.app_base_url}/?view=requests")
    footer = "You received this because of activity on a DataPort data request."
    text = f"{title}\n\n{intro}\n\n" + "\n".join(f"{k}: {v}" for k, v in rows) + f"\n\n{button[1]}"
    return title, text, _layout(title, intro, rows, button, footer)
