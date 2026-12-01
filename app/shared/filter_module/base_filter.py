"""Shared Pydantic bases for query, header, and body filters."""

from typing import ClassVar

from pydantic import ConfigDict

from app.shared.base_schema import StrictSchemaModel, _register_query_filter_base
from app.shared.filter_module.types.filter_types import (
    FilterHeaderParams,
    FilterQueryPairs,
    FilterQueryParams,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import validate_json_object


def _query_value(value: JsonValue) -> str:
    """Render a JSON scalar using the corresponding HTTP query/header spelling."""
    if isinstance(value, bool):
        result = "true" if value else "false"
    else:
        result = str(value)
    return result


class BaseFilter(StrictSchemaModel):
    """Serialize configured filter fields and omit values that are None."""

    _ALLOW_QUERY_OMISSION: ClassVar[bool] = True

    # HTTP query parameters always arrive as strings; coerce filter fields on validation.
    model_config = ConfigDict(strict=False)

    def to_query_params(self) -> FilterQueryParams:
        """Serialize configured criteria without unset values.

        Args:
            None.
        Return:
            Query parameters without values that are None.
        """
        raw_params = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        result: FilterQueryParams = {
            key: _query_value(value=value) for key, value in raw_params.items()
        }
        return result

    def to_query_pairs(self) -> FilterQueryPairs:
        """Serialize configured criteria as ordered HTTP query key-value pairs.

        Args:
            None.
        Return:
            Ordered tuple of wire parameter pairs omitting None values.
        """
        raw_params = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        pairs: list[tuple[str, str]] = []
        for key, value in raw_params.items():
            if isinstance(value, list):
                pairs.extend((key, _query_value(value=item)) for item in value)
            else:
                pairs.append((key, _query_value(value=value)))
        result = tuple(pairs)
        return result

    def to_headers(self) -> FilterHeaderParams:
        """Serialize configured filter fields as HTTP headers omitting None values.

        Args:
            None.
        Return:
            Dictionary mapping wire header names to string values.
        """
        raw_headers = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        result: FilterHeaderParams = {
            key: _query_value(value=value) for key, value in raw_headers.items()
        }
        return result

    def to_body(self) -> JsonObject:
        """Serialize configured filter fields as a validated JSON object omitting None.

        Args:
            None.
        Return:
            Validated JSON object mapping wire keys with unset keys omitted.
        """
        raw_body = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        result = validate_json_object(value=raw_body)
        return result


_register_query_filter_base(model=BaseFilter, allows_omission=BaseFilter._ALLOW_QUERY_OMISSION)
