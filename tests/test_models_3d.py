from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from nailong_classifier.application.features.milk_plan import parse_milk_plan_request
from nailong_classifier.domain.milk_shop import (
    FIGURINES_3D,
    build_3d_showcase_card,
    format_3d_showcase_text,
    resolve_3d_figurine,
)
from nailong_classifier.web.app import create_app


def test_3d_showcase_web_routes_and_glb_headers(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    client = TestClient(app)

    resp = client.get("/3d/")
    assert resp.status_code == 200
    assert "3D 奶家手办展柜" in resp.text
    assert "../static/model-viewer.min.js" in resp.text
    csp = resp.headers["content-security-policy"]
    assert "connect-src 'self' blob: data:" in csp
    assert "style-src 'self' 'unsafe-inline'" in csp

    assert client.get("/3d").status_code == 200
    assert client.get("/static/models3d.css").status_code == 200
    assert client.get("/static/models3d.js").status_code == 200
    assert client.get("/static/model-viewer.min.js").status_code == 200

    for item in FIGURINES_3D:
        glb_resp = client.get(f"/models/{item['slug']}.glb")
        assert glb_resp.status_code == 200
        assert glb_resp.headers["content-type"] == "model/gltf-binary"
        assert glb_resp.content[:4] == b"glTF"

    assert client.get("/models/unknown.glb").status_code == 404
    assert client.get("/models/../app.py").status_code == 404


def test_parse_3d_showcase_command_and_card() -> None:
    req1 = parse_milk_plan_request("@我是奶龙 3D手办", mentioned_bot=True)
    assert req1 is not None and req1.action == "showcase_3d" and req1.reason == ""

    req2 = parse_milk_plan_request("看3D 西格玛奶蛙", mentioned_bot=True)
    assert req2 is not None and req2.action == "showcase_3d"
    assert resolve_3d_figurine(req2.reason)["slug"] == "sigma_naiwa"

    req3 = parse_milk_plan_request("3D展柜 奶程序员", mentioned_bot=True)
    assert req3 is not None and req3.action == "showcase_3d"
    assert resolve_3d_figurine(req3.reason)["slug"] == "nai_coder"

    card = build_3d_showcase_card(
        base_url="http://10.36.7.51:8765/",
        selected_slug="sigma_naiwa",
    )
    assert card["schema"] == "2.0"
    assert card["body"]["padding"] == "0px"
    text = format_3d_showcase_text(
        base_url="http://10.36.7.51:8765/",
        selected_slug="sigma_naiwa",
    )
    assert "http://10.36.7.51:8765/3d/?model=sigma_naiwa" in text
