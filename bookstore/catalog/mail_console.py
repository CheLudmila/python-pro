"""Print e-mails as readable text; Django's console backend shows Cyrillic ones encoded in base64."""

import sys

from django.core.mail.backends.console import EmailBackend as ConsoleBackend


class EmailBackend(ConsoleBackend):
    def write_message(self, message):
        line = "-" * 79
        text = f"{line}\nTo: {', '.join(message.recipients())}\nSubject: {message.subject}\n\n{message.body}\n{line}\n"
        # A console that cannot show some character must not lose the whole e-mail.
        encoding = getattr(self.stream, "encoding", None) or sys.getdefaultencoding()
        self.stream.write(text.encode(encoding, "replace").decode(encoding))
