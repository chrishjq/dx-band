# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Timed drum hits aligned to the song beat grid."""

from itertools import pairwise
from typing import Literal

from pydantic import Field, field_validator, model_validator

from dxband.models.base import StrictModel

CURRENT_DRUM_ANALYZER_VERSION = 2

DrumPiece = Literal[
    "kick",
    "snare",
    "hihat",
    "open_hihat",
    "crash",
    "ride",
    "tom_high",
    "tom_mid",
    "tom_low",
]


class DrumHit(StrictModel):
    at_ms: int = Field(ge=0)
    start_16th: int | None = Field(default=None, ge=0)
    pieces: list[DrumPiece] = Field(min_length=1)
    velocity: float = Field(default=0.8, ge=0.0, le=1.0)

    @field_validator("pieces")
    @classmethod
    def validate_unique_pieces(cls, value: list[DrumPiece]) -> list[DrumPiece]:
        if len(set(value)) != len(value):
            raise ValueError("drum pieces in a single hit must be unique")
        return value


class DrumScoreDocument(StrictModel):
    schema_version: Literal[1] = 1
    analyzer_version: int = Field(default=1, ge=1)
    hits: list[DrumHit] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_order(self) -> "DrumScoreDocument":
        if any(right.at_ms < left.at_ms for left, right in pairwise(self.hits)):
            raise ValueError("drum hits must be ordered by timestamp")
        return self
