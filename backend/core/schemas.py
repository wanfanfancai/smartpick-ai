import uuid

from pydantic import BaseModel, Field

from backend.core.repository import catalog


class Needs(BaseModel):
    budget: int | None = Field(None, ge=0, le=1000000)
    capacity: int | None = Field(None, ge=0, le=2048)
    focus: str | None = Field(None, pattern="^(拍照|游戏|续航|轻薄|性价比|均衡)$")
    model: str | None = Field(None, max_length=30)


class Ask(BaseModel):
    text: str = Field(min_length=1, max_length=350)
    live: bool = False
    prior: Needs = Needs()


class Booking(BaseModel):
    i: int = Field(ge=0, lt=len(catalog))
    v: int
    slot: str
    nick: str = Field(min_length=1, max_length=16)
    summary: str = Field(max_length=160)
    key: uuid.UUID
    consent: bool


class Login(BaseModel):
    code: str


class Action(BaseModel):
    status: str


class Offer(BaseModel):
    base: int = Field(gt=0, lt=100000)
    discount: int = Field(ge=0)
    stock: int = Field(ge=0, le=9999)
    v: int
