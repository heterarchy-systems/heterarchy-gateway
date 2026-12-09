"""Keep public route contracts aligned with the running application's OpenAPI."""

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def test_query_shape_rejections_match_the_documented_validation_response() -> None:
    cases: dict[str, str] = {
        "duplicate_optional_key": "limit=1&limit=2",
        "unknown_key": "limit=1&unknown=value",
    }
    with GatewayTestClientBuilder().build_client() as client:
        for query in cases.values():
            response = client.get(f"/orchestrations/profiles?{query}")
            assert response.status_code == 422
            body = decode_json(response.content)
            assert isinstance(body, dict)
            assert set(body) == {"detail"}
            details = body["detail"]
            assert isinstance(details, list) and details
            for detail in details:
                assert isinstance(detail, dict)
                assert {"loc", "msg", "type"}.issubset(detail)

        document = decode_json(client.get("/openapi.json").content)
    assert isinstance(document, dict)
    paths = document["paths"]
    assert isinstance(paths, dict)
    profile_path = paths["/orchestrations/profiles"]
    assert isinstance(profile_path, dict)
    operation = profile_path["get"]
    assert isinstance(operation, dict)
    responses = operation["responses"]
    assert isinstance(responses, dict)
    validation = responses["422"]
    assert isinstance(validation, dict)
    content = validation["content"]
    assert isinstance(content, dict)
    json_content = content["application/json"]
    assert isinstance(json_content, dict)
    schema = json_content["schema"]
    assert isinstance(schema, dict)
    assert schema["$ref"] == "#/components/schemas/HTTPValidationError"


def test_every_public_route_and_api_router_declares_explicit_tags() -> None:
    with GatewayTestClientBuilder().build_client() as client:
        document = decode_json(client.get("/openapi.json").content)
    assert isinstance(document, dict)
    paths = document["paths"]
    assert isinstance(paths, dict)
    for path, operations in paths.items():
        assert isinstance(operations, dict)
        for method, operation in operations.items():
            assert isinstance(operation, dict)
            tags = operation.get("tags")
            assert isinstance(tags, list) and tags, f"{method.upper()} {path} is missing tags"
            assert all(isinstance(tag, str) and tag.strip() for tag in tags)
