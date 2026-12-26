"""Contract and security tests for Console raster media staging and multimodal forwarding."""

import base64
import json
import stat
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.console.utils.runtime_settings_utils import sync_runtime_env_defaults
from app.shared.types.base_types import JsonObject, JsonValue
from tests.console.test_discussion_v2_contracts import (
    _legacy_session_payload,
    _sample_models,
    _v2_session_payload,
)
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
_VALID_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_VALID_WEBP_BYTES = b"RIFF\x14\x00\x00\x00WEBPVP8 \x08\x00\x00\x00\x00\x00\x00\x00"
_VALID_GIF_BYTES = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
_SVG_BYTES = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport,
) -> tuple[TestClient, Path]:
    client = (
        GatewayTestClientBuilder()
        .with_local_state(tmp_path, monkeypatch=monkeypatch, media_dir=True)
        .with_handler(handler.handle_request)
        .build_client()
    )
    return client, tmp_path / "media"


def test_media_stage_serve_headers_and_magic_byte_rejection_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify all 4 raster formats stage/serve safely and reject SVG, spoofing, oversize, and traversal."""
    client, media_dir = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(lambda _req: httpx.Response(404)),
    )
    with client:
        stage_res = client.post(
            "/diagnostics/console/media",
            json={
                "images": [
                    {
                        "name": "shot.png",
                        "mediaType": "image/png",
                        "dataBase64": f"data:image/png;base64,{_b64(_VALID_PNG_BYTES)}",
                    },
                    {
                        "name": "../nested/photo.jpg",
                        "mediaType": "image/jpeg",
                        "dataBase64": _b64(_VALID_JPEG_BYTES),
                    },
                    {
                        "name": "banner.webp",
                        "mediaType": "image/webp",
                        "dataBase64": _b64(_VALID_WEBP_BYTES),
                    },
                    {
                        "name": "anim.gif",
                        "mediaType": "image/gif",
                        "dataBase64": _b64(_VALID_GIF_BYTES),
                    },
                ]
            },
        )
        assert stage_res.status_code == status.HTTP_200_OK, stage_res.text
        items = stage_res.json()["items"]
        assert len(items) == 4
        assert stat.S_IMODE(media_dir.stat().st_mode) == 0o700
        expected_meta = [
            ("shot.png", "image/png", ".png", _VALID_PNG_BYTES),
            ("photo.jpg", "image/jpeg", ".jpg", _VALID_JPEG_BYTES),
            ("banner.webp", "image/webp", ".webp", _VALID_WEBP_BYTES),
            ("anim.gif", "image/gif", ".gif", _VALID_GIF_BYTES),
        ]
        for item, (name, mime, ext, raw_bytes) in zip(items, expected_meta, strict=True):
            assert item["name"] == name
            assert item["mediaType"] == mime
            assert item["byteLength"] == len(raw_bytes)
            assert item["url"] == f"/diagnostics/console/media/{item['mediaId']}"
            staged_path = Path(item["stagedPath"])
            assert staged_path.parent == media_dir.resolve()
            assert staged_path.suffix == ext
            assert stat.S_IMODE(staged_path.lstat().st_mode) == 0o600

            get_res = client.get(item["url"])
            assert get_res.status_code == status.HTTP_200_OK
            assert get_res.content == raw_bytes
            assert get_res.headers["content-type"] == mime
            assert get_res.headers["x-content-type-options"] == "nosniff"
            assert get_res.headers["content-security-policy"] == "default-src 'none'"
            assert get_res.headers["cache-control"] == "private, max-age=86400"

        # Reject SVG, spoofed SVG-as-PNG, mismatched MIME/magic, >4 images, >10 MiB, and >20 MiB total.
        rejection_payloads: list[JsonObject] = [
            {
                "images": [
                    {
                        "name": "xss.svg",
                        "mediaType": "image/svg+xml",
                        "dataBase64": _b64(_SVG_BYTES),
                    }
                ]
            },
            {
                "images": [
                    {"name": "spoof.png", "mediaType": "image/png", "dataBase64": _b64(_SVG_BYTES)}
                ]
            },
            {
                "images": [
                    {
                        "name": "spoof-prefix.png",
                        "mediaType": "image/png",
                        "dataBase64": f"data:image/svg+xml;base64,{_b64(_VALID_PNG_BYTES)}",
                    }
                ]
            },
            {
                "images": [
                    {
                        "name": "wrong-magic.png",
                        "mediaType": "image/png",
                        "dataBase64": _b64(_VALID_JPEG_BYTES),
                    }
                ]
            },
            {
                "images": [
                    {
                        "name": f"img-{i}.png",
                        "mediaType": "image/png",
                        "dataBase64": _b64(_VALID_PNG_BYTES),
                    }
                    for i in range(5)
                ]
            },
            {
                "images": [
                    {
                        "name": "too-big.png",
                        "mediaType": "image/png",
                        "dataBase64": _b64(_VALID_PNG_BYTES + (b"\x00" * 10_485_760)),
                    }
                ]
            },
        ]
        for payload in rejection_payloads:
            bad_res = client.post("/diagnostics/console/media", json=payload)
            assert bad_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, payload

        # Combined > 20 MiB across 3 valid ~8 MiB PNGs must reject without writing partial files.
        before_files = set(media_dir.iterdir())
        chunk_8mib = _b64(_VALID_PNG_BYTES + (b"\x00" * (8 * 1024 * 1024)))
        oversized_batch = client.post(
            "/diagnostics/console/media",
            json={
                "images": [
                    {"name": f"big-{i}.png", "mediaType": "image/png", "dataBase64": chunk_8mib}
                    for i in range(3)
                ]
            },
        )
        assert oversized_batch.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert set(media_dir.iterdir()) == before_files

        # Path traversal, malformed mediaId, symlink bypass, and missing mediaId.
        assert client.get("/diagnostics/console/media/not-valid-hex").status_code == 422
        assert client.get("/diagnostics/console/media/" + ("A" * 32)).status_code == 422
        assert client.get("/diagnostics/console/media/..%2Fetc%2Fpasswd").status_code in {404, 422}
        assert client.get("/diagnostics/console/media/" + ("0" * 32)).status_code == 404

        outside = tmp_path / "outside.png"
        outside.write_bytes(_VALID_PNG_BYTES)
        symlink_id = "f" * 32
        (media_dir / f"{symlink_id}.png").symlink_to(outside)
        assert client.get(f"/diagnostics/console/media/{symlink_id}").status_code == 404


def test_chat_and_discussion_forward_validated_image_paths_and_reject_unsafe_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forward validated imagePaths to Runner and Orchestration while rejecting escapes pre-call."""
    recorded: list[tuple[str, str, JsonValue]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/v1/runs":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": "run-img-1",
                    "execution_status": "completed",
                    "reply": "Reviewed screenshot.",
                    "reasoning_summary": None,
                    "events": [],
                    "latency_ms": 42,
                },
            )
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            final_payload: JsonObject = {
                "run_id": "run-img-stream-1",
                "execution_status": "completed",
                "reply": "Streamed screenshot review.",
                "reasoning_summary": None,
                "events": [],
                "latency_ms": 50,
            }
            sse = f"event: final\ndata: {json.dumps(final_payload)}\n\n"
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream"},
                content=sse.encode("utf-8"),
            )
        if request.method == "POST" and request.url.path in {
            "/v1/discussions",
            "/v1/discussions/disc-img-1/interventions",
        }:
            session = _v2_session_payload(session_id="disc-img-1")
            if isinstance(body, dict) and isinstance(body.get("imagePaths"), list):
                session["imagePaths"] = body["imagePaths"]
            code = (
                status.HTTP_201_CREATED
                if request.url.path == "/v1/discussions"
                else status.HTTP_200_OK
            )
            return httpx.Response(code, json=session)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-legacy-no-img":
            return httpx.Response(
                status.HTTP_200_OK,
                json=_legacy_session_payload(session_id="disc-legacy-no-img"),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client, media_dir = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    )
    with client:
        staged = client.post(
            "/diagnostics/console/media",
            json={
                "images": [
                    {
                        "name": "ui-bug.png",
                        "mediaType": "image/png",
                        "dataBase64": _b64(_VALID_PNG_BYTES),
                    }
                ]
            },
        )
        assert staged.status_code == status.HTTP_200_OK
        staged_path = staged.json()["items"][0]["stagedPath"]

        # Reject outside paths, SSD build paths, symlinks, spoofed non-raster files, and >4 paths.
        sync_runtime_env_defaults(
            public_origin=None,
            excluded_build_root="/Volumes/ExternalSSD/RustBuild",
            rust_build_root=None,
            console_media_dir=media_dir,
        )
        outside_png = tmp_path / "escape.png"
        outside_png.write_bytes(_VALID_PNG_BYTES)
        spoofed_in_media = media_dir / ("a" * 32 + ".png")
        spoofed_in_media.write_bytes(_SVG_BYTES)
        symlink_in_media = media_dir / ("b" * 32 + ".png")
        symlink_in_media.symlink_to(outside_png)

        bad_path_lists = [
            [str(outside_png)],
            ["/Volumes/ExternalSSD/RustBuild/leak.png"],
            [str(spoofed_in_media)],
            [str(symlink_in_media)],
            [staged_path] * 5,
        ]
        for bad_paths in bad_path_lists:
            chat_bad = client.post(
                "/diagnostics/console/chat",
                json={
                    "thread_id": "thread-bad-img",
                    "message": "Check image",
                    "imagePaths": bad_paths,
                    "workspace_id": None,
                },
            )
            assert chat_bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, bad_paths
            disc_bad = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": "Bad image discussion",
                    "models": _sample_models(),
                    "imagePaths": bad_paths,
                    "requestId": None,
                    "presetId": None,
                    "maxRounds": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert disc_bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, bad_paths
            int_bad = client.post(
                "/diagnostics/console/discussions/disc-img-1/interventions",
                json={"text": "Bad image intervention", "imagePaths": bad_paths},
            )
            assert int_bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, bad_paths
        assert recorded == []

        # Valid chat & chat/stream forward canonical image_paths to Runner.
        chat_ok = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "thread-img-1",
                "message": "Inspect screenshot",
                "imagePaths": [staged_path],
                "workspace_id": None,
            },
        )
        assert chat_ok.status_code == status.HTTP_200_OK
        run_body = recorded[-1][2]
        assert isinstance(run_body, dict)
        assert run_body["image_paths"] == [staged_path]

        stream_ok = client.post(
            "/diagnostics/console/chat/stream",
            json={
                "thread_id": "thread-img-2",
                "message": "Inspect screenshot stream",
                "image_paths": [staged_path],
                "workspace_id": None,
            },
        )
        assert stream_ok.status_code == status.HTTP_200_OK
        stream_body = recorded[-1][2]
        assert isinstance(stream_body, dict)
        assert stream_body["image_paths"] == [staged_path]

        # Valid Discussion create & intervention forward imagePaths; legacy read normalizes to [].
        disc_ok = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Review UI screenshot",
                "models": _sample_models(),
                "imagePaths": [staged_path],
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert disc_ok.status_code == status.HTTP_201_CREATED
        assert disc_ok.json()["imagePaths"] == [staged_path]
        disc_body = recorded[-1][2]
        assert isinstance(disc_body, dict)
        assert disc_body["imagePaths"] == [staged_path]

        int_ok = client.post(
            "/diagnostics/console/discussions/disc-img-1/interventions",
            json={"text": "Look at updated shot", "imagePaths": [staged_path]},
        )
        assert int_ok.status_code == status.HTTP_200_OK
        assert int_ok.json()["imagePaths"] == [staged_path]
        int_body = recorded[-1][2]
        assert isinstance(int_body, dict)
        assert int_body["imagePaths"] == [staged_path]

        legacy_read = client.get("/diagnostics/console/discussions/disc-legacy-no-img")
        assert legacy_read.status_code == status.HTTP_200_OK
        assert legacy_read.json()["imagePaths"] == []
