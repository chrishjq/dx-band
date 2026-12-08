# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""Timed 4-string bass TAB notes aligned to the song beat grid."""

from itertools import pairwise
from typing import Literal

from pydantic import Field, model_validator

from dxband.models.base import StrictModel


class BassNote(StrictModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    midi: int = Field(ge=24, le=72)
    string: int = Field(ge=1, le=4)
    fret: int = Field(ge=0, le=24)
    start_16th: int | None = Field(default=None, ge=0)
    duration_16ths: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_interval(self) -> "BassNote":
        if self.end_ms <= self.start_ms:
            raise ValueError("bass note end must follow start")
        if (self.start_16th is None) != (self.duration_16ths is None):
            raise ValueError("bass note score position requires a duration")
        return self


class BassScoreDocument(StrictModel):
    schema_version: Literal[1] = 1
    tuning: list[int] = Field(default_factory=lambda: [28, 33, 38, 43], min_length=4, max_length=4)
    notes: list[BassNote] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_order(self) -> "BassScoreDocument":
        if any(right.start_ms < left.start_ms for left, right in pairwise(self.notes)):
            raise ValueError("bass notes must be ordered by start time")
        return self
