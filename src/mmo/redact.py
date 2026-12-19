"""Privacy redaction (Safety-Policy.md, section "Конфиденциальность", assumption P1).

Every string that leaves the process (stdout, stderr) passes through Redactor.
The home directory becomes <HOME>; the current user name and other users'
home folders become [REDACTED]. No user name is hard-coded: it is read at
run time and never stored.

Known limits (F-12, not changed in this MVP): a user name shorter than 3 characters is not
replaced as a bare word (paths are still replaced); matching of the bare name is case-sensitive;
a full personal name (GECOS field) is not searched.
"""

from __future__ import annotations

import os
import pwd
import re
from typing import Any

REDACTED = "[REDACTED]"
HOME_TOKEN = "<HOME>"  # noqa: S105 - placeholder text, not a secret
_USERS_RE = re.compile(r"/Users/(?!Shared(?:/|\b))([^/\s\"'<>]+)")


class Redactor:
    def __init__(self, home: str | None, username: str | None) -> None:
        self._home = home.rstrip("/") if home and len(home.rstrip("/")) > 1 else None
        self._username = username if username and len(username) >= 3 else None
        self._name_re = (
            re.compile(rf"(?<![A-Za-z0-9]){re.escape(self._username)}(?![A-Za-z0-9])")
            if self._username
            else None
        )

    @classmethod
    def from_environment(cls) -> Redactor:
        home = os.path.expanduser("~")
        try:
            username = pwd.getpwuid(os.getuid()).pw_name
        except KeyError:
            username = None
        return cls(home, username)

    def text(self, value: str) -> str:
        if self._home:
            value = value.replace(self._home, HOME_TOKEN)

        def _users(match: re.Match[str]) -> str:
            if self._username and match.group(1) == self._username:
                return HOME_TOKEN
            return f"/Users/{REDACTED}"

        value = _USERS_RE.sub(_users, value)
        if self._name_re:
            value = self._name_re.sub(REDACTED, value)
        return value

    def tree(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {self.text(k) if isinstance(k, str) else k: self.tree(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.tree(v) for v in obj]
        return obj
