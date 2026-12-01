"""Strict request and response schemas for Console raster media staging."""

from typing import Annotated

from pydantic import AliasChoices, Field, Strict

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.shared.base_schema import StrictSchemaModel


class ConsoleMediaImageInput(ConsoleInputModel):
    """One base64-encoded raster image submitted for local Gateway media staging."""

    name: Annotated[
        str,
        Strict(),
        Field(description="Original client filename.", min_length=1, max_length=255),
    ]
    media_type: Annotated[
        str,
        Strict(),
        Field(
            validation_alias=AliasChoices("mediaType", "media_type"),
            serialization_alias="mediaType",
            description="Declared raster MIME type (image/png, image/jpeg, image/webp, image/gif).",
            min_length=1,
            max_length=64,
        ),
    ]
    data_base64: Annotated[
        str,
        Strict(),
        Field(
            validation_alias=AliasChoices("dataBase64", "data_base64"),
            serialization_alias="dataBase64",
            description="Strict base64-encoded image bytes with optional matching data URL prefix.",
            min_length=1,
        ),
    ]


class StageConsoleMediaRequest(ConsoleInputModel):
    """Upload 1..=4 raster images to Gateway local media staging."""

    images: Annotated[
        list[ConsoleMediaImageInput],
        Field(
            description="Ordered list of 1..=4 raster images to stage.", min_length=1, max_length=4
        ),
    ]


class StagedConsoleMediaItemSchema(StrictSchemaModel):
    """Metadata describing one verified raster image staged by Gateway."""

    media_id: Annotated[
        str,
        Field(
            alias="mediaId",
            description="32-character lowercase hexadecimal media identifier.",
            min_length=32,
            max_length=32,
        ),
    ]
    name: Annotated[
        str,
        Field(description="Sanitized image filename.", min_length=1, max_length=255),
    ]
    media_type: Annotated[
        str,
        Field(
            alias="mediaType", description="Verified raster MIME type.", min_length=1, max_length=64
        ),
    ]
    byte_length: Annotated[
        int,
        Field(alias="byteLength", description="Verified raw byte length.", ge=1),
    ]
    staged_path: Annotated[
        str,
        Field(alias="stagedPath", description="Canonical local staged file path.", min_length=1),
    ]
    url: Annotated[
        str,
        Field(description="Relative Gateway media serving endpoint URL.", min_length=1),
    ]


class StageConsoleMediaResponse(StrictSchemaModel):
    """Response returned by POST /diagnostics/console/media with staged asset metadata."""

    items: Annotated[
        list[StagedConsoleMediaItemSchema],
        Field(
            description="Ordered staged raster media metadata entries.", min_length=1, max_length=4
        ),
    ]
