from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class AngelOneSettings:
    api_key: str
    client_code: str
    mpin: str
    totp_secret: str

    @classmethod
    def from_env(cls) -> "AngelOneSettings":
        load_dotenv()

        values = {
            "api_key": os.getenv("ANGEL_API_KEY", "").strip(),
            "client_code": os.getenv("ANGEL_CLIENT_CODE", "").strip(),
            "mpin": os.getenv("ANGEL_MPIN", "").strip(),
            "totp_secret": os.getenv("ANGEL_TOTP_SECRET", "").strip(),
        }

        missing = [name for name, value in values.items() if not value]

        if missing:
            raise ValueError(
                "Missing Angel One configuration: "
                + ", ".join(sorted(missing))
            )

        return cls(**values)