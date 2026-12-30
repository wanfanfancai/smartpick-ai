"""Store-bound configuration and wire contracts. No network or database I/O."""

import hashlib
import os
from typing import Annotated, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from backend.core.repository import catalog

Code = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Scope(Contract):
    tenant: Code
    branch: Code


class Partner(Scope):
    url: str
    token: SecretStr
    secret: SecretStr
    skus: list[Code] = Field(min_length=len(catalog), max_length=len(catalog))
    ttl: int = Field(default=300, ge=30, le=3600)

    @model_validator(mode="after")
    def validate_settings(self):
        endpoint = urlsplit(self.url)
        local = endpoint.scheme == "http" and endpoint.hostname in {"127.0.0.1", "localhost", "::1"}
        if (
            (not local and endpoint.scheme != "https")
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError("expected trusted HTTPS base URL")
        if (
            len(set(self.skus)) != len(catalog)
            or len(self.secret.get_secret_value()) < 32
            or not self.token.get_secret_value().isascii()
            or not self.token.get_secret_value().isprintable()
            or not self.token.get_secret_value().strip()
        ):
            raise ValueError("invalid SKU map or credentials")
        return self

    @property
    def binding(self) -> str:
        values = [self.url.rstrip("/"), self.tenant, self.branch, *self.skus]
        return hashlib.sha256("\n".join(values).encode()).hexdigest()


def configured(sid: int) -> Partner | None:
    raw = os.getenv(f"SMARTPICK_PARTNER_{sid}")
    if not raw:
        return None
    try:
        return Partner.model_validate_json(raw)
    except ValueError:
        raise ValueError(f"Invalid partner settings for store {sid}") from None


def validate_bindings():
    seen = set()
    tenants = {}
    for sid in range(4):
        cfg = configured(sid)
        if cfg:
            key = (cfg.tenant, cfg.branch)
            if key in seen:
                raise ValueError("Partner branch assigned to multiple stores")
            seen.add(key)
            if tenants.setdefault(cfg.tenant, sid // 2) != sid // 2:
                raise ValueError("Remote tenant shared across merchants")
            if any(t != cfg.tenant and m == sid // 2 for t, m in tenants.items()):
                raise ValueError("Partner tenant mismatch within merchant")


class Product(Contract):
    sku: Code
    base_fen: int = Field(gt=0, lt=10000000, multiple_of=100)
    discount_fen: int = Field(ge=0, multiple_of=100)
    stock: int = Field(ge=0, le=9999)


class Snapshot(Scope):
    event_id: Code
    revision: int = Field(gt=0, lt=2**63)
    observed: int = Field(gt=0, lt=2**63)
    currency: Literal["CNY"]
    products: list[Product] = Field(min_length=len(catalog), max_length=len(catalog))

    def validate_for(self, cfg: Partner):
        if self.tenant != cfg.tenant or self.branch != cfg.branch:
            raise PermissionError("wrong partner scope")
        if {p.sku for p in self.products} != set(cfg.skus) or any(
            p.discount_fen >= p.base_fen for p in self.products
        ):
            raise ValueError("invalid product mapping or price")


class VisitEvent(Scope):
    event_id: Code
    visit: Code
    seq: int = Field(ge=1)
    sku: Code
    price_fen: int = Field(gt=0)
    slot: str
    status: Literal["pending", "confirmed", "cancelled", "arrived", "missed", "completed"]


class Receipt(Scope):
    event_id: Code
    visit: Code
    seq: int
    result: Literal["applied", "absent"]


class PartnerPort(Protocol):
    def pull(self) -> Snapshot: ...
    def send(self, event: VisitEvent) -> Receipt: ...
    def lookup(self, event: VisitEvent) -> Receipt: ...


class DeliveryError(Exception):
    def __init__(self, reason: str, *, permanent: bool = False, delay: int = 0):
        super().__init__(reason)
        self.reason = reason
        self.permanent = permanent
        self.delay = delay
