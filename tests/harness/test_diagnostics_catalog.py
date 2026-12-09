"""Keep the diagnostics contract catalog aligned with the harness declarations."""

from fastapi import status
from guardrails._common import load_harness_config

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def test_diagnostics_catalog_matches_registered_operations_and_compositions() -> None:
    config = load_harness_config()
    expected: set[str] = set()
    for section in ("bff_operations", "bff_compositions"):
        declarations = config[section]
        assert isinstance(declarations, list)
        for declaration in declarations:
            assert isinstance(declaration, dict)
            identity = declaration["id"]
            assert isinstance(identity, str)
            expected.add(identity)

    with GatewayTestClientBuilder().build_client() as client:
        response = client.get("/diagnostics/contracts")
        assert response.status_code == status.HTTP_200_OK
        payload = decode_json(response.content)
        assert isinstance(payload, dict)
        schemas = payload["schemas"]
        assert isinstance(schemas, dict)
        assert set(schemas) == expected
        forge = schemas["forge.location_list"]
        profiles = schemas["orchestration.profile_list"]
        assert isinstance(forge, dict) and isinstance(profiles, dict)
        required = forge["required"]
        assert isinstance(required, list)
        assert "request_id" in required
        assert profiles["type"] == "array"
