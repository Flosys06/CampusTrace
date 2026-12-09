import os
import smtplib
from email.message import EmailMessage


class DeliveryConfigError(RuntimeError):
    """Raised when the email OTP delivery channel is missing required configuration."""


class DeliveryError(RuntimeError):
    """Raised when an email OTP message fails to send."""


def send_email_otp(recipient_email: str, otp_code: str) -> None:
    """Send a registration verification OTP to the user's email via SMTP."""
    host = os.environ.get('SMTP_HOST', '').strip()
    port_raw = os.environ.get('SMTP_PORT', '587').strip()
    username = os.environ.get('SMTP_USERNAME', '').strip()
    password = os.environ.get('SMTP_PASSWORD', '').strip()
    if 'gmail' in host.lower():
        password = password.replace(' ', '')
    sender = os.environ.get('SMTP_FROM_EMAIL', '').strip() or username
    use_ssl = os.environ.get('SMTP_USE_SSL', 'false').strip().lower() in ('1', 'true', 'yes')
    use_tls = os.environ.get('SMTP_USE_TLS', 'true').strip().lower() in ('1', 'true', 'yes')

    if not host or not sender:
        raise DeliveryConfigError(
            'Email delivery is not configured. Please set SMTP_HOST and SMTP_FROM_EMAIL '
            '(or SMTP_USERNAME) in environment variables.'
        )

    try:
        port = int(port_raw)
    except ValueError as exc:
        raise DeliveryConfigError('Invalid SMTP_PORT configuration.') from exc

    msg = EmailMessage()
    msg['Subject'] = 'CampusTrace - Email Verification Code'
    msg['From'] = sender
    msg['To'] = recipient_email
    msg.set_content(
        f"Your CampusTrace email verification code is: {otp_code}\n\n"
        "This code expires in 5 minutes. If you did not request this, please ignore this email."
    )

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=10) as server:
                if username:
                    server.login(username, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=10) as server:
                if use_tls:
                    server.starttls()
                if username:
                    server.login(username, password)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise DeliveryError('Email authentication failed. Check SMTP_USERNAME and SMTP_PASSWORD.') from exc
    except smtplib.SMTPServerDisconnected as exc:
        raise DeliveryError(
            'SMTP connection closed during authentication. Verify SMTP_USERNAME and your 16-character App Password.'
        ) from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise DeliveryError('Unable to send email verification code. Please try again later.') from exc
