from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, TypeAdapter, model_validator

CONSENT_VERSION = "browser-voice-v1"


class ClientEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Start(ClientEvent):
    type: Literal["start"]
    consent: StrictBool
    consent_version: str
    provider_profile: str = Field(max_length=80)
    conversation_id: UUID | None = None
    resume_token: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{43}$")
    paused: StrictBool = False

    @model_validator(mode="after")
    def resume_credentials(self) -> "Start":
        if bool(self.conversation_id) != bool(self.resume_token):
            raise ValueError("Both resume credentials are required")
        return self


class Control(ClientEvent):
    type: Literal["pause", "resume", "end", "reset_audio"]


class Confirm(ClientEvent):
    type: Literal["confirm_viewing"]
    request_id: UUID
    confirmation_id: UUID


class PlaybackDone(ClientEvent):
    type: Literal["playback_done"]
    request_id: UUID


CONTROLS = TypeAdapter(Annotated[Control | Confirm | PlaybackDone, Field(discriminator="type")])
