"""E-mails printed in the console."""

import io

from django.core.mail import EmailMessage

from catalog.mail_console import EmailBackend


def test_console_shows_readable_text():
    message = EmailMessage("Замовлення оплачено", "Сума: 250 ₴", to=["buyer@example.com"])
    for encoding, expected in (("utf-8", "Сума: 250 ₴"), ("cp1251", "Сума: 250 ?")):
        stream = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
        EmailBackend(stream=stream).send_messages([message])
        stream.seek(0)
        printed = stream.read()
        assert "To: buyer@example.com" in printed and "Subject: Замовлення оплачено" in printed
        assert expected in printed
